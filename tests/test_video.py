"""Offline video tests. Run with Home Assistant and the manifest dependency installed."""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import ANY, MagicMock, Mock, call, patch

import homeassistant  # noqa: F401 - initialize HA before importing its integrations
from quii_helper import Camera, CameraAudioFrame, CameraTalkSender, QuiiConnectionError

from custom_components.allo_wt7 import talk, video
from custom_components.allo_wt7.client import StreamCredentials


def preview():
    """Only expose the public session API, not the underlying RTSP server."""
    stream = MagicMock(
        spec_set=[
            "__enter__",
            "__exit__",
            "wait_ready",
            "snapshot_bytes",
            "start_talk_sender",
            "ready",
            "stats",
            "url",
        ]
    )
    stream.__enter__.return_value = stream
    stream.ready = True
    stream.url = "rtsp://127.0.0.1:8554/live"
    stream.stats = {"rtsp_clients": 1}
    stream.snapshot_bytes.return_value = b"live"
    sender = MagicMock(spec_set=CameraTalkSender)
    sender.__enter__.return_value = sender
    sender.active = True
    sender.error = None
    stream.start_talk_sender.return_value = sender
    return stream


class CameraCompatibilityTests(unittest.TestCase):
    def test_installed_camera_supports_in_memory_capture(self):
        creds = StreamCredentials("K" * 32, "test-auth", "test-device")
        with patch.object(
            Camera, "snapshot_bytes", autospec=True, return_value=b"jpeg"
        ) as snap:
            camera = video.WT7Video("127.0.0.1", 8554)
            self.assertEqual(camera.snapshot_bytes(creds), b"jpeg")
        snap.assert_called_once_with(ANY, timeout_seconds=20, square_pixels=True)

    def test_building_camera_preserves_raw_audio_metadata(self):
        creds = StreamCredentials("K" * 32, "test-auth", "test-device")
        video._build_lan_camera("127.0.0.1", creds, 1, 2)
        packet = {
            "frame_tag": 0xE3,
            "frame_stamp": 0,
            "frame_ms": 0,
            "bitstream": b"x",
            "codec": 4,
            "sample_rate": 8000,
            "channels": 0,
        }
        frame = CameraAudioFrame.from_cpacket(packet)
        self.assertEqual(frame.channels, 0)
        self.assertEqual(frame.effective_channels, 1)
        with self.assertRaises(ValueError):
            CameraAudioFrame.from_cpacket({**packet, "codec": 9})  # not G.711


class VideoTests(unittest.TestCase):
    def setUp(self):
        self.creds = StreamCredentials("K" * 32, "test-auth", "test-device")
        self.video = video.WT7Video("127.0.0.1", 8554, channel=2, stream=1)
        self.build = self.enterContext(patch.object(video, "_build_lan_camera"))
        self.camera = self.build.return_value
        self.camera.snapshot_bytes.return_value = b"direct"
        self.stream = preview()
        self.sender = self.stream.start_talk_sender.return_value
        self.camera.serve_rtsp.return_value = self.stream
        self.addCleanup(self.video.stop)

    def test_idle_snapshot_uses_selected_channel_and_no_file(self):
        self.assertEqual(self.video.snapshot_bytes(self.creds), b"direct")
        self.build.assert_called_once_with("127.0.0.1", self.creds, 2, 1)
        self.camera.snapshot_bytes.assert_called_once_with(
            timeout_seconds=20, square_pixels=True
        )
        self.camera.snapshot.assert_not_called()
        self.camera.serve_rtsp.assert_not_called()

    def test_live_snapshot_and_talk_share_preview(self):
        released = Mock()
        self.video.set_release_callback(released)
        url = self.video.stream_url(self.creds)
        self.assertEqual(url, "rtsp://127.0.0.1:8554/live")
        self.stream.wait_ready.assert_called_once_with(timeout_seconds=15)
        self.assertEqual(self.video.snapshot_bytes(self.creds, 2), b"live")
        self.stream.snapshot_bytes.assert_called_once_with(
            timeout_seconds=20, square_pixels=True
        )
        self.camera.snapshot_bytes.assert_not_called()
        with patch.object(talk, "speak") as speak:
            self.video.send_audio(self.creds, "test.wav")
            speak.assert_called_once_with(self.sender, "test.wav", ANY)
        self.stream.start_talk_sender.assert_called_once_with()
        self.sender.__exit__.assert_called_once()
        self.assertEqual(self.video.stream_url(self.creds), url)
        self.camera.serve_rtsp.assert_called_once_with(port=8554, audio=True)
        self.build.assert_called_once()
        self.video.stop()
        self.stream.__exit__.assert_called_once()
        released.assert_called_once_with()
        self.assertFalse(self.video.is_streaming())

    def test_live_talk_and_snapshot_share_existing_preview(self):
        url = self.video.stream_url(self.creds)
        cancel = threading.Event()

        def on_ready():
            self.assertEqual(self.video._bridge._holds, 1)
            self.assertEqual(self.video.snapshot_bytes(self.creds), b"live")
            cancel.set()

        self.video.talk_live(self.creds, talk.LiveFeed(), cancel, on_ready)
        self.stream.start_talk_sender.assert_called_once_with()
        self.sender.__exit__.assert_called_once()
        self.sender.send_pcm.assert_not_called()
        self.stream.snapshot_bytes.assert_called_once_with(
            timeout_seconds=20, square_pixels=True
        )
        self.assertEqual(self.video.stream_url(self.creds), url)
        self.assertEqual(self.video._bridge._holds, 0)
        self.build.assert_called_once()
        self.camera.serve_rtsp.assert_called_once()

    def test_clip_can_start_on_video_only_fallback(self):
        first = preview()
        first.wait_ready.side_effect = TimeoutError
        self.camera.serve_rtsp.side_effect = [first, self.stream]
        with (
            patch.object(video, "_LIVE_SETTLE_S", 0),
            patch.object(talk, "speak") as speak,
            self.assertLogs(video.__name__, "WARNING"),
        ):
            self.video.send_audio(self.creds, "clip.wav")
        first.start_talk_sender.assert_not_called()
        self.stream.start_talk_sender.assert_called_once_with()
        speak.assert_called_once_with(self.sender, "clip.wav", ANY)
        self.assertEqual(self.video._bridge._holds, 0)
        self.assertTrue(self.video.is_streaming())

    def test_cancelled_request_does_not_open_preview_or_sender(self):
        cancel = threading.Event()
        cancel.set()
        self.video.send_audio(self.creds, "clip.wav", cancel)
        self.build.assert_not_called()
        self.stream.start_talk_sender.assert_not_called()

    def test_cancel_during_talk_open_closes_sender_before_ready(self):
        self.video.stream_url(self.creds)
        cancel = threading.Event()
        ready = Mock()

        def open_sender():
            cancel.set()
            return self.sender

        self.stream.start_talk_sender.side_effect = open_sender
        self.video.talk_live(self.creds, talk.LiveFeed(), cancel, ready)
        ready.assert_not_called()
        self.sender.send_pcm.assert_not_called()
        self.sender.__exit__.assert_called_once()
        self.assertEqual(self.video._bridge._holds, 0)

    def test_handshake_failure_does_not_signal_ready_or_stop_preview(self):
        url = self.video.stream_url(self.creds)
        ready = Mock()
        self.stream.start_talk_sender.side_effect = QuiiConnectionError("rejected")
        with self.assertRaisesRegex(RuntimeError, "talk-back"):
            self.video.talk_live(self.creds, talk.LiveFeed(), threading.Event(), ready)
        ready.assert_not_called()
        self.assertEqual(self.video._bridge._holds, 0)
        self.assertEqual(self.video.stream_url(self.creds), url)
        self.camera.serve_rtsp.assert_called_once()

    def test_failed_pcm_is_not_replayed_or_reconnected(self):
        self.video.stream_url(self.creds)
        feed = talk.LiveFeed()
        pcm = b"xy" * 320
        self.sender.send_pcm.side_effect = QuiiConnectionError("lost")
        with self.assertRaisesRegex(RuntimeError, "talk-back"):
            self.video.talk_live(
                self.creds, feed, threading.Event(), lambda: feed.put(pcm)
            )
        self.sender.send_pcm.assert_called_once_with(pcm)
        self.stream.start_talk_sender.assert_called_once_with()
        self.sender.__exit__.assert_called_once()
        self.assertEqual(self.video._bridge._holds, 0)
        self.assertTrue(self.video.is_streaming())

    def test_auxiliary_snapshot_never_returns_main_preview(self):
        self.video.stream_url(self.creds)
        self.assertEqual(self.video.snapshot_bytes(self.creds, 3), b"direct")
        self.build.assert_called_with("127.0.0.1", self.creds, 3, 1)
        self.camera.snapshot_bytes.assert_called_once_with(
            timeout_seconds=20, square_pixels=True
        )
        self.stream.snapshot_bytes.assert_not_called()
        self.assertTrue(self.video.is_streaming())

    def test_audio_timeout_releases_first_session_before_video_retry(self):
        silent = preview()
        silent.wait_ready.side_effect = TimeoutError

        def verify_release(**kwargs):
            silent.__exit__.assert_called_once()

        self.stream.wait_ready.side_effect = verify_release
        self.camera.serve_rtsp.side_effect = [silent, self.stream]
        with self.assertLogs(video.__name__, "WARNING"):
            self.video.stream_url(self.creds)
        self.assertEqual(
            self.camera.serve_rtsp.call_args_list,
            [call(port=8554, audio=True), call(port=8554, audio=False)],
        )
        self.assertEqual(self.video.snapshot_bytes(self.creds), b"live")
        silent.snapshot_bytes.assert_not_called()

    def test_missing_video_never_returns_a_dead_url(self):
        self.stream.wait_ready.side_effect = TimeoutError
        with (
            self.assertLogs(video.__name__, "WARNING"),
            self.assertRaises(RuntimeError),
        ):
            self.video.stream_url(self.creds)
        self.assertFalse(self.video.is_streaming())
        self.assertEqual(self.stream.__exit__.call_count, 2)

    def test_snapshot_failure_does_not_open_another_live_session(self):
        self.video.stream_url(self.creds)
        self.stream.snapshot_bytes.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.video.snapshot_bytes(self.creds)
        self.build.assert_called_once()
        self.camera.snapshot_bytes.assert_not_called()

    def test_dead_session_cannot_supply_a_stale_url(self):
        bridge = self.video._new_bridge()
        bridge._session = self.stream
        self.stream.ready = False
        with self.assertRaises(RuntimeError):
            _ = bridge.url

    def test_unavailable_source_releases_bridge_without_reopening_it(self):
        self.stream.wait_ready.side_effect = ConnectionError("disconnected")
        with self.assertLogs(video.__name__, "ERROR"), self.assertRaises(RuntimeError):
            self.video.stream_url(self.creds)
        self.stream.__exit__.assert_called_once()
        self.camera.serve_rtsp.assert_called_once()
        self.assertFalse(self.video.is_streaming())

    def test_simultaneous_stills_are_serialized(self):
        self.video.stream_url(self.creds)
        started = threading.Event()
        finish = threading.Event()

        def capture(**kwargs):
            self.assertFalse(started.is_set())
            started.set()
            self.assertTrue(finish.wait(3))
            started.clear()
            return b"live"

        self.stream.snapshot_bytes.side_effect = capture
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.video.snapshot_bytes, self.creds)
            self.assertTrue(started.wait(3))
            second = pool.submit(self.video.snapshot_bytes, self.creds)
            finish.set()
            self.assertEqual(first.result(3), b"live")
            self.assertEqual(second.result(3), b"live")
        self.build.assert_called_once()

    def test_release_during_snapshot_falls_back_to_direct_capture(self):
        self.video.stream_url(self.creds)

        def interrupted(**kwargs):
            self.video._bridge.stop()
            raise RuntimeError("stream closed")

        self.stream.snapshot_bytes.side_effect = interrupted
        self.assertEqual(self.video.snapshot_bytes(self.creds), b"direct")
        self.camera.snapshot_bytes.assert_called_once()

    def test_unload_during_snapshot_does_not_reopen_the_camera(self):
        self.video.stream_url(self.creds)

        def interrupted(**kwargs):
            self.video.stop()
            raise RuntimeError("stream closed")

        self.stream.snapshot_bytes.side_effect = interrupted
        with self.assertRaisesRegex(RuntimeError, "stream closed"):
            self.video.snapshot_bytes(self.creds)
        self.camera.snapshot_bytes.assert_not_called()

    def test_watchdog_releases_after_last_viewer(self):
        bridge = self.video._new_bridge()
        with (
            patch.object(video, "time") as clock,
            patch.object(bridge._stop, "wait") as wait,
        ):
            clock.monotonic.side_effect = [0, 1, 10, 14]
            wait.side_effect = lambda _: self.stream.stats.update(rtsp_clients=0)
            bridge._watch(self.stream)
        self.assertEqual(wait.call_count, 2)

    def test_snapshot_prevents_idle_release_but_not_the_hard_cap(self):
        bridge = self.video._new_bridge()
        self.stream.stats = {"rtsp_clients": 0}
        with (
            bridge._snapshot_lock,
            patch.object(video, "time") as clock,
            patch.object(bridge._stop, "wait") as wait,
        ):
            clock.monotonic.side_effect = [0, 31, 601]
            bridge._watch(self.stream)
        wait.assert_called_once()

    def test_talk_holds_preview_until_released(self):
        bridge = self.video._new_bridge()
        self.stream.stats = {"rtsp_clients": 0}
        bridge.hold(1)
        with (
            patch.object(video, "time") as clock,
            patch.object(bridge._stop, "wait") as wait,
        ):
            clock.monotonic.side_effect = [0, 31, 62]
            wait.side_effect = lambda _: bridge.hold(-1)
            bridge._watch(self.stream)
        wait.assert_called_once()
