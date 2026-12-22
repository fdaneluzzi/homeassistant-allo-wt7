"""Live talk: speak through the door with a browser microphone.

A WebSocket endpoint that takes raw audio from the client and relays it to the
door speaker as it arrives (see :func:`.talk.speak_live`).

    GET /api/allo_wt7/talk/{entity_id}      (WebSocket upgrade)

``entity_id`` is any entity of the target wT7 (e.g. its speaker).  A browser
cannot add an ``Authorization`` header to a WebSocket, so the frontend signs
the path first (``auth/sign_path``) and connects to the signed URL.

Protocol:

* client -> server, binary: 16-bit little-endian mono PCM at 8 kHz, any size.
* server -> client, text: ``{"type": "ready"}`` once the door accepts audio
  (audio sent before that is discarded), ``{"type": "error", "message": ...}``
  right before the server closes the socket.

The connection may stay open between phrases; closing it ends the talk session.
"""

from __future__ import annotations

import asyncio
import logging
import threading

from aiohttp import WSMsgType, web
from homeassistant.components.http import KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_LIVE_TALK_ALLOW_USERS,
    DEFAULT_LIVE_TALK_ALLOW_USERS,
    DOMAIN,
)
from .talk import LiveFeed

_LOGGER = logging.getLogger(__name__)

_DATA_REGISTERED = f"{DOMAIN}_live_talk_view"


@callback
def async_register_live_talk(hass: HomeAssistant) -> None:
    """Register the endpoint (once per Home Assistant run)."""
    if hass.data.get(_DATA_REGISTERED):
        return
    hass.data[_DATA_REGISTERED] = True
    hass.http.register_view(AlloWT7TalkView())


class AlloWT7TalkView(HomeAssistantView):
    """WebSocket that relays microphone audio to the door speaker."""

    url = "/api/allo_wt7/talk/{entity_id}"
    name = "api:allo_wt7:talk"
    requires_auth = True

    async def get(self, request: web.Request, entity_id: str) -> web.StreamResponse:
        hass: HomeAssistant = request.app[KEY_HASS]
        entry = er.async_get(hass).async_get(entity_id)
        coordinator = hass.data.get(DOMAIN, {}).get(
            entry.config_entry_id if entry else None
        )
        if coordinator is None:
            return web.Response(status=404, text="not an Allo wT7 entity")

        # Speaking at the door is for administrators, unless the owner turned
        # on "allow non-admin users" in the integration options.
        config_entry = hass.config_entries.async_get_entry(entry.config_entry_id)
        allow_users = bool(
            config_entry
            and config_entry.options.get(
                CONF_LIVE_TALK_ALLOW_USERS, DEFAULT_LIVE_TALK_ALLOW_USERS
            )
        )
        user = request.get(KEY_HASS_USER)
        if not allow_users and not (user is not None and user.is_admin):
            return web.Response(
                status=403, text="live talk is limited to administrators"
            )

        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=256 * 1024)
        await ws.prepare(request)

        feed = LiveFeed()
        cancel = threading.Event()

        async def _send(payload: dict) -> None:
            if not ws.closed:
                try:
                    await ws.send_json(payload)
                except (ConnectionError, RuntimeError):
                    pass

        def _on_ready() -> None:  # talk thread
            hass.loop.call_soon_threadsafe(
                lambda: hass.async_create_task(_send({"type": "ready"}))
            )

        async def _run() -> None:
            try:
                await coordinator.async_talk_live(feed, cancel, _on_ready)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("wT7 live talk stopped: %s", err)
                await _send({"type": "error", "message": str(err)})
            finally:
                if not ws.closed:
                    await ws.close()

        task = hass.async_create_background_task(_run(), "allo_wt7 live talk")
        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    feed.put(msg.data)
                elif msg.type == WSMsgType.TEXT and msg.data == "flush":
                    feed.clear()
                elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
        finally:
            cancel.set()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=10)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        return ws
