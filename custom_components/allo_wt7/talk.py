"""Prepare clip and browser PCM for the shared LAN preview's talk sender.

Run both playback paths in an executor. quii-helper owns the talk connection,
G.711 negotiation, encoding, keepalives and real-time pacing.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from quii_helper import CameraTalkSender

_LOGGER = logging.getLogger(__name__)

_SAMPLE_RATE = 8000
_FRAME_S = 0.04
LIVE_PCM_FRAME_BYTES = 640  # 40 ms of signed 16-bit mono PCM at 8 kHz
_SILENCE = bytes(LIVE_PCM_FRAME_BYTES)
MAX_TALK_SECONDS = 60.0
_LIVE_MAX_BUFFER = LIVE_PCM_FRAME_BYTES * 8  # ~320 ms: bounds the talk delay
_LIVE_TAIL_S = 0.4
MAX_LIVE_SECONDS = 600.0


def _check_sender(sender: CameraTalkSender) -> None:
    """Notice lost connections even while no PCM is being sent."""
    if not sender.active or sender.error is not None:
        raise RuntimeError("wT7 talk connection stopped") from sender.error


def speak(
    sender: CameraTalkSender,
    source: str,
    cancel: threading.Event,
) -> None:
    """Decode a file, URL or TTS clip and send one paced PCM block at a time."""
    with subprocess.Popen(
        [
            "ffmpeg", "-nostdin", "-loglevel", "error", "-i", source,
            "-vn", "-ac", "1", "-ar", str(_SAMPLE_RATE), "-f", "s16le",
            "pipe:1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as ffmpeg:
        try:
            assert ffmpeg.stdout is not None
            # A stalled URL must not prevent Stop or hold the preview indefinitely.
            os.set_blocking(ffmpeg.stdout.fileno(), False)
            deadline = time.monotonic() + MAX_TALK_SECONDS
            block = bytearray()
            frames = 0
            while not cancel.is_set():
                if time.monotonic() >= deadline or frames >= MAX_TALK_SECONDS / _FRAME_S:
                    _LOGGER.warning("wT7 talk capped at %.0f s", MAX_TALK_SECONDS)
                    break
                chunk = ffmpeg.stdout.read(LIVE_PCM_FRAME_BYTES - len(block))
                if chunk is None:
                    _check_sender(sender)
                    cancel.wait(_FRAME_S)
                    continue
                if chunk:
                    block.extend(chunk)
                    if len(block) < LIVE_PCM_FRAME_BYTES:
                        continue
                elif not block:
                    break
                sender.send_pcm(bytes(block).ljust(LIVE_PCM_FRAME_BYTES, b"\x00"))
                frames += 1
                block.clear()
                if not chunk:
                    break
        finally:
            if ffmpeg.poll() is None:
                ffmpeg.kill()

    if not frames and not cancel.is_set():
        raise RuntimeError("ffmpeg produced no audio")
    for _ in range(6):  # drain the last phrase on silence
        if cancel.is_set():
            break
        sender.send_pcm(_SILENCE)


class LiveFeed:
    """Thread-safe buffer between a live audio producer and :func:`speak_live`.

    The producer (an asyncio WebSocket handler) appends 8 kHz 16-bit mono PCM;
    the talk thread takes it out one 40 ms frame at a time.  The buffer is
    capped so a slow link is heard as a short dropout instead of a growing
    delay.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self._lock = threading.Lock()

    def put(self, pcm: bytes) -> None:
        if len(pcm) % 2:
            pcm = pcm[:-1]
        with self._lock:
            self._buf += pcm
            extra = len(self._buf) - _LIVE_MAX_BUFFER
            if extra > 0:
                del self._buf[: extra + (extra % 2)]

    def take(self) -> bytes | None:
        with self._lock:
            if len(self._buf) < LIVE_PCM_FRAME_BYTES:
                return None
            frame = bytes(self._buf[:LIVE_PCM_FRAME_BYTES])
            del self._buf[:LIVE_PCM_FRAME_BYTES]
            return frame

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()


def speak_live(
    sender: CameraTalkSender,
    feed: LiveFeed,
    cancel: threading.Event,
    on_ready: Callable[[], None] | None = None,
) -> None:
    """Relay browser PCM, dropping anything queued before talk was ready."""
    _check_sender(sender)
    feed.clear()
    if on_ready is not None:
        on_ready()
    started = time.monotonic()
    tail_until = started
    while not cancel.is_set():
        now = time.monotonic()
        if now - started >= MAX_LIVE_SECONDS:
            _LOGGER.warning("wT7 live talk capped at %.0f s", MAX_LIVE_SECONDS)
            break
        _check_sender(sender)
        pcm = feed.take()
        if pcm is not None:
            sender.send_pcm(pcm)
            tail_until = now + _LIVE_TAIL_S
        elif now < tail_until:
            sender.send_pcm(_SILENCE)
        else:
            cancel.wait(_FRAME_S)
