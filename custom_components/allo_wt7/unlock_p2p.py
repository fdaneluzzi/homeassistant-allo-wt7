"""Unlock the wT7 social door over the P2P RB-UDP channel.

IDS9478W firmware rejects the LAN HTTPS ``set.device.opendoor`` command with
LAN error -1. The Allo Plus app unlocks over the P2P UDP (38475) RB-UDP
channel instead; this module replays that sequence:

    tunnel start (its setup probe seq 0 is ACKed by the device)
    -> play seq 1 on both lanes
    -> +150 ms lane B seq 2 type 0x0C envelope (device STREAM_READY)
    -> wait for media, lane A seq 2..4 three 0xFE 48-byte envelopes
    -> wait for the device's 0xFF780900 control ack of each 0xFE frame
    -> lane A seq 5 the 0xFE unlock envelope
    -> wait for the device's post-unlock control reply (0xFF380900)

Never send a second ``send_quii_setup`` after ``start()``: ``local_id`` is a
cumulative byte offset, a duplicate setup shifts lane A by +88 and desyncs it.

Blocking (UDP socket + sleeps): run it in an executor thread.
"""

from __future__ import annotations

import logging
import os
import random
import socket
import struct
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .client import StreamCredentials

_LOGGER = logging.getLogger(__name__)

P2P_UDP_PORT = 38475

CONNECT_TIMEOUT_S = 8.0
UDP_TIMEOUT_S = 2.0
SETUP_ACK_TIMEOUT_S = 3.0
STREAM_READY_TIMEOUT_S = 5.0
MEDIA_TIMEOUT_S = 15.0

# The device answers each 0xFE 48-byte frame with a control frame carrying
# CONTROL_PLAY_SYNC_STATUS; the unlock is sent once all three are seen.
PLAY_SYNC_ACK_STATUS = 0xFF780900
PLAY_SYNC_ACK_COUNT = 3
PLAY_SYNC_ACK_TIMEOUT_S = 3.5
PLAY_SYNC_FALLBACK_GRACE_S = 1.0
# Post-unlock control reply the device sends within ms of the unlock frame.
UNLOCK_REPLY_STATUS = 0xFF380900
UNLOCK_REPLY_TIMEOUT_S = 2.0
# Minimum hold after the unlock frame so the device processes the command.
UNLOCK_MIN_HOLD_S = 0.5
UNLOCK_REPLY_GRACE_S = 0.3

# The captured app sequence pulses the social-door relay: lock_number 1
# (DEFAULT_DOOR1_NAME = "Porta social"), not the garage gate.
SUPPORTED_LOCK_NUMBER = 1

# The 0xFE unlock body captured from the Allo Plus app is a fixed 16-byte
# prefix plus the device's 64-hex-char out-auth-code fetched from the cloud.
UNLOCK_BODY_PREFIX = bytes.fromhex("01000101000000000000000000000000")
PLAY_SUFFIX = b"\x00A0077G0077\x00clientid=0356c255c1186afc\x00"
RAMP_SIZES = (548, 648, 748, 848, 948, 1048, 1148, 1248, 1348, 1448)


class P2PUnlockError(RuntimeError):
    """The P2P RB-UDP unlock sequence could not be completed."""


class _ControlWatcher:
    """Count the device's control frames by status word.

    quii-helper keeps only the last control frame on the tunnel, so the
    tunnel's ``_handle_control`` hook is wrapped to keep per-status counts.
    """

    def __init__(self, tunnel) -> None:
        self._lock = threading.Lock()
        self._counts: dict[int, int] = {}
        self._orig_handle = tunnel._handle_control

        def _handle(control) -> None:
            with self._lock:
                status = int(control.status_word)
                self._counts[status] = self._counts.get(status, 0) + 1
            self._orig_handle(control)

        tunnel._handle_control = _handle

    def count(self, status: int) -> int:
        with self._lock:
            return self._counts.get(status, 0)

    def wait_for(
        self, status: int, baseline: int, count: int, timeout: float
    ) -> bool:
        """True once ``status`` was seen ``count`` more times than ``baseline``."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.count(status) - baseline >= count:
                return True
            time.sleep(0.05)
        return self.count(status) - baseline >= count


def _unlock_body(token: str) -> bytes:
    """Return the 0xFE unlock body: 16-byte prefix + the device's 64-hex token."""
    if len(token) != 64 or any(c not in "0123456789abcdefABCDEF" for c in token):
        raise P2PUnlockError("unlock token must be 64 hex characters")
    return UNLOCK_BODY_PREFIX + token.encode()


def _make_probe(w4: int, w8: int, local_id: int, remote_id: int, size: int) -> bytes:
    from quii_helper.protocols.rbudp.control.packets import native_checksum16  # noqa: PLC0415

    hdr = bytearray(28)
    struct.pack_into("<I", hdr, 0, 0xFFABEFC1)
    struct.pack_into("<I", hdr, 4, w4)
    struct.pack_into("<I", hdr, 8, w8)
    struct.pack_into("<I", hdr, 12, local_id)
    struct.pack_into("<I", hdr, 16, remote_id)
    struct.pack_into("<I", hdr, 20, 0x00000500)
    struct.pack_into("<H", hdr, 26, size)
    struct.pack_into("<H", hdr, 24, native_checksum16(bytes(hdr)))
    return bytes(hdr) + b"\xbb" * (size - 28)


def _build_custom_env(
    key: str,
    ptype: int,
    body: bytes,
    hdr_plen: int,
    hdr_raw: int,
    f13: int = 0,
    f14: int = 0,
    f15: int = 0,
    f16: int = 0,
) -> bytes:
    from quii_helper.protocols.quii.crypto import aes_cbc_crypt  # noqa: PLC0415

    hdr = bytearray(32)
    hdr[0] = ptype
    hdr[1:9] = struct.pack("<Q", int(time.time()))
    struct.pack_into("<H", hdr, 9, hdr_plen)
    struct.pack_into("<H", hdr, 11, hdr_raw)
    hdr[13] = f13
    hdr[14] = f14
    hdr[15] = f15
    hdr[16] = f16
    return aes_cbc_crypt(bytes(hdr), key, crypto_mode=2, decrypt=False) + aes_cbc_crypt(
        body, key, crypto_mode=2, decrypt=False
    )


def _send_rb(
    tunnel, lane, dest_id: int, seq: int, env: bytes, tag8: bytes | None = None
) -> None:
    from quii_helper.protocols.rbudp.kcp.link_packets import build_rb_data_packet  # noqa: PLC0415

    inner = build_rb_data_packet(
        payload=env, src_id=int(lane["src_id"]), dest_id=dest_id, seq=seq
    )
    tunnel._send_wrapped(
        inner,
        tag8=tag8 if tag8 is not None else tunnel.DATA_TAG,
        lane=lane,
    )
    _LOGGER.debug(
        "P2P unlock: sent seq=%d lid=%#x len=%d",
        seq,
        int(lane["local_id"]),
        len(env),
    )


def unlock_via_p2p(
    monitor_ip: str, umid: str, creds: StreamCredentials, lock_number: int, token: str
) -> None:
    """Pulse the gate relay through a fresh P2P tunnel.

    Blocking; run in an executor thread. Raises :class:`P2PUnlockError` when
    the device does not reach the state where the unlock frame is accepted.
    """
    from quii_helper.config import AutonomousConfig  # noqa: PLC0415
    from quii_helper.protocols.p2p.models import (  # noqa: PLC0415
        P2PConnectResponse,
        ParsedP2PTestResponse,
    )
    from quii_helper.protocols.quii.live_envelope import (  # noqa: PLC0415
        build_live_play_packet_from_body,
    )
    from quii_helper.protocols.rbudp.tunnel.session import (  # noqa: PLC0415
        RbUdpQuiiTunnel,
    )

    if lock_number != SUPPORTED_LOCK_NUMBER:
        raise P2PUnlockError(
            f"P2P unlock only implements lock_number {SUPPORTED_LOCK_NUMBER} "
            f"(social door), got {lock_number}"
        )
    if not creds.dynamic_password:
        raise P2PUnlockError("stream credentials carry no dynamic password")

    key = creds.stream_key
    flag = "homeassistant%08x" % random.getrandbits(32)
    cfg = AutonomousConfig(
        device_id=umid,
        device_host=monitor_ip,
        stream_key=key,
        auth_code=creds.auth_code,
        connection_mode="lan",
        channel=1,
        stream=1,
        logical_src_id_count=2,
        connect_timeout=CONNECT_TIMEOUT_S,
        udp_timeout=UDP_TIMEOUT_S,
    )
    resp = P2PConnectResponse(session_flag=flag)
    test_resp = ParsedP2PTestResponse(
        result_code=0,
        session_flag=flag,
        address=monitor_ip,
        port=P2P_UDP_PORT,
        status_code=0,
        test_id=0,
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 0))
    tunnel = RbUdpQuiiTunnel(
        cfg,
        resp,
        test_resp,
        0x11223344,
        udp_sock=sock,
        peer_addr=(monitor_ip, P2P_UDP_PORT),
        transport_peer_addr=(monitor_ip, P2P_UDP_PORT),
        p2p_session_flag=flag,
    )
    controls = _ControlWatcher(tunnel)
    try:
        tunnel.start()
        lanes = tunnel._connected_lane_destinations()

        # App-style ramp probes right after connect.
        for size in RAMP_SIZES:
            for lane, _dest_id in lanes:
                local_id = int(lane.get("local_id", 0)) or 0x4D
                remote_id = int(lane.get("remote_id", 0)) or 0x4D
                tunnel._send_udp(
                    _make_probe(
                        int(lane["word4"]),
                        int(lane["word8"]),
                        local_id,
                        remote_id,
                        size,
                    )
                )
            time.sleep(0.02)
        time.sleep(0.3)

        if not tunnel.wait_quii_setup_ack(timeout=SETUP_ACK_TIMEOUT_S):
            raise P2PUnlockError("P2P setup probe was not acknowledged")

        play_body = b"adminapp&&" + creds.dynamic_password.encode() + PLAY_SUFFIX
        tag_a = bytes.fromhex("61006e0064007200")
        tag_b = bytes.fromhex("0100000000000000")
        tunnel._quii_play_sent.set()
        tunnel._last_quii_keepalive_at = time.monotonic()
        env_play_a = build_live_play_packet_from_body(
            play_body,
            packet_type=0x01,
            ext_len_low=1,
            ext_len_high=0,
            play_param=1,
            stream_flag=1,
            inner=False,
            crypto_mode=2,
            key=key,
            encrypt=True,
        )[2]
        env_play_b = build_live_play_packet_from_body(
            play_body,
            packet_type=0x0B,
            ext_len_low=0xFF,
            ext_len_high=0xFF,
            play_param=0,
            stream_flag=0,
            inner=False,
            crypto_mode=2,
            key=key,
            encrypt=True,
        )[2]
        for i, (lane, dest_id) in enumerate(lanes):
            _send_rb(
                tunnel,
                lane,
                dest_id,
                1,
                env_play_a if i == 0 else env_play_b,
                tag8=tag_a if i == 0 else tag_b,
            )
            lane["quii_play_end_local_id"] = int(lane["local_id"])
            lane["quii_play_acked"] = False
            lane["quii_next_seq"] = 2

        # Lane B type 0x0C frame ~150 ms after play makes the device emit
        # STREAM_READY and start the inbound media stream.
        time.sleep(0.15)
        lane_b, dest_b = lanes[1]
        body_c = os.urandom(32) + os.urandom(16) + b"\x00" * 16 + os.urandom(32)
        env_c = _build_custom_env(
            key, 0x0C, body_c, hdr_plen=32, hdr_raw=0xFFFF, f13=1, f15=0x40, f16=0x1F
        )
        _send_rb(tunnel, lane_b, dest_b, 2, env_c)

        if not tunnel._quii_ready.wait(STREAM_READY_TIMEOUT_S):
            raise P2PUnlockError("device did not report STREAM_READY")
        deadline = time.monotonic() + MEDIA_TIMEOUT_S
        while time.monotonic() < deadline:
            if len(tunnel._data._packets) > 15:
                break
            time.sleep(0.25)
        else:
            raise P2PUnlockError("device media stream did not start")
        time.sleep(0.4)

        lane_a, dest_a = lanes[0]
        acks_before = controls.count(PLAY_SYNC_ACK_STATUS)
        for seq, subtype in ((2, 5), (3, 6), (4, 2)):
            body_f = b"\x00" + os.urandom(32) + b"\x00" * 15
            env_f = _build_custom_env(
                key, 0xFE, body_f, hdr_plen=48, hdr_raw=1, f13=subtype
            )
            _send_rb(tunnel, lane_a, dest_a, seq, env_f)
            time.sleep(0.22)

        if not controls.wait_for(
            PLAY_SYNC_ACK_STATUS,
            acks_before,
            PLAY_SYNC_ACK_COUNT,
            PLAY_SYNC_ACK_TIMEOUT_S,
        ):
            _LOGGER.warning(
                "P2P unlock: %d/%d control acks for the 0xFE frames, "
                "sending unlock after grace",
                controls.count(PLAY_SYNC_ACK_STATUS) - acks_before,
                PLAY_SYNC_ACK_COUNT,
            )
            time.sleep(PLAY_SYNC_FALLBACK_GRACE_S)
        env_unlock = build_live_play_packet_from_body(
            _unlock_body(token),
            packet_type=0xFE,
            ext_len_low=4,
            ext_len_high=0,
            play_param=0,
            stream_flag=0,
            inner=False,
            crypto_mode=2,
            key=key,
            encrypt=True,
        )[2]
        replies_before = controls.count(UNLOCK_REPLY_STATUS)
        sent_at = time.monotonic()
        _send_rb(tunnel, lane_a, dest_a, 5, env_unlock)
        _LOGGER.debug("P2P unlock frame sent (lock_number=%d)", lock_number)
        confirmed = controls.wait_for(
            UNLOCK_REPLY_STATUS, replies_before, 1, UNLOCK_REPLY_TIMEOUT_S
        )
        if not confirmed:
            _LOGGER.warning(
                "P2P unlock: no post-unlock control reply within %.1fs",
                UNLOCK_REPLY_TIMEOUT_S,
            )
        hold = sent_at + UNLOCK_MIN_HOLD_S - time.monotonic()
        if hold > 0:
            time.sleep(hold)
        if confirmed:
            time.sleep(UNLOCK_REPLY_GRACE_S)
    finally:
        try:
            tunnel.close()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("P2P unlock: tunnel close failed", exc_info=True)
        sock.close()
