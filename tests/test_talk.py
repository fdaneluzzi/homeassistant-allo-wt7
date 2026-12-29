"""Offline PCM, cancellation and talk lifetime tests."""

import threading
import unittest
from unittest.mock import Mock, call, patch

import homeassistant  # noqa: F401 - initialize HA before importing its integrations
from quii_helper import CameraTalkSender

from custom_components.allo_wt7 import talk

PCM = b"\xe8\x03" * 320
SILENCE = bytes(640)


class TalkTests(unittest.TestCase):
    def setUp(self):
        self.sender = Mock(spec_set=CameraTalkSender, active=True, error=None)
        self.cancel = threading.Event()

    def decoder(self, *chunks):
        popen = self.enterContext(patch.object(talk.subprocess, "Popen"))
        self.enterContext(patch.object(talk.os, "set_blocking"))
        process = popen.return_value.__enter__.return_value
        process.stdout.read.side_effect = chunks
        process.poll.return_value = None
        return process

    def test_clip_assembles_partial_reads_and_pads_just_the_last_frame(self):
        process = self.decoder(PCM[:73], PCM[73:], PCM[:20], b"")
        talk.speak(self.sender, "clip.wav", self.cancel)
        self.assertEqual(
            self.sender.send_pcm.call_args_list,
            [call(PCM), call(PCM[:20] + bytes(620))] + [call(SILENCE)] * 6,
        )
        process.kill.assert_called_once()

    def test_stop_during_clip_does_not_send_more_pcm_or_silence(self):
        self.decoder(PCM, PCM)
        self.sender.send_pcm.side_effect = lambda _: self.cancel.set()
        talk.speak(self.sender, "clip.wav", self.cancel)
        self.sender.send_pcm.assert_called_once_with(PCM)

    def test_stalled_source_can_be_cancelled(self):
        process = self.decoder(None)
        with patch.object(self.cancel, "wait", side_effect=lambda _: self.cancel.set()):
            talk.speak(self.sender, "stalled.wav", self.cancel)
        self.sender.send_pcm.assert_not_called()
        process.kill.assert_called_once()

    def test_empty_decoder_output_is_an_error(self):
        self.decoder(b"")
        with self.assertRaisesRegex(RuntimeError, "no audio"):
            talk.speak(self.sender, "empty.wav", self.cancel)
        self.sender.send_pcm.assert_not_called()

    def test_clip_duration_limit_counts_audio_not_the_silence_tail(self):
        self.decoder(PCM, PCM, PCM)
        with (
            patch.object(talk, "MAX_TALK_SECONDS", 0.08),
            patch.object(talk, "time") as clock,
            self.assertLogs(talk.__name__, "WARNING"),
        ):
            clock.monotonic.return_value = 10.0
            talk.speak(self.sender, "clip.wav", self.cancel)
        self.assertEqual(
            self.sender.send_pcm.call_args_list, [call(PCM)] * 2 + [call(SILENCE)] * 6
        )

    def test_live_starts_fresh_and_waits_only_when_idle(self):
        feed = talk.LiveFeed()
        feed.put(SILENCE)  # discard audio captured during handshake

        def on_ready():
            self.assertIsNone(feed.take())
            feed.put(PCM)

        with (
            patch.object(talk, "time") as clock,
            patch.object(self.cancel, "wait", side_effect=lambda _: self.cancel.set()) as wait,
        ):
            clock.monotonic.side_effect = [10.0, 10.0, 10.04, 10.41]
            talk.speak_live(self.sender, feed, self.cancel, on_ready)
        self.assertEqual(self.sender.send_pcm.call_args_list, [call(PCM), call(SILENCE)])
        wait.assert_called_once_with(0.04)

    def test_disconnect_while_idle_is_reported_without_more_pcm(self):
        def disconnect(_):
            self.sender.error = OSError("disconnected")

        with (
            patch.object(self.cancel, "wait", side_effect=disconnect),
            self.assertRaisesRegex(RuntimeError, "connection stopped"),
        ):
            talk.speak_live(self.sender, talk.LiveFeed(), self.cancel)
        self.sender.send_pcm.assert_not_called()

    def test_live_cap_applies_even_in_silence(self):
        with patch.object(talk, "time") as clock, self.assertLogs(talk.__name__, "WARNING"):
            clock.monotonic.side_effect = [10.0, 610.0]
            talk.speak_live(self.sender, talk.LiveFeed(), self.cancel)
        self.sender.send_pcm.assert_not_called()

    def test_live_feed_retains_only_the_latest_eight_frames(self):
        feed = talk.LiveFeed()
        feed.put(SILENCE + PCM * 8)
        self.assertEqual([feed.take() for _ in range(8)], [PCM] * 8)
        self.assertIsNone(feed.take())
