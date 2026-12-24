"""Check the video export contract without opening a billable runtime."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import exports


class VideoExportTests(unittest.TestCase):
    def test_speech_uses_the_deployment_local_irodori_host(self):
        configurations = (
            ({}, "127.0.0.1"),
            ({"TITAN_CONTAINER": "1"}, "irodori"),
            ({"TITAN_CONTAINER": "1", "TITAN_TTS_HOST": "host.docker.internal"}, "host.docker.internal"),
        )
        for env, host in configurations:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as folder, \
                    patch.dict(os.environ, env, clear=True), patch("exports.http.client.HTTPConnection") as connect:
                connection = connect.return_value
                connection.getresponse.return_value.status = 200
                wav = b"RIFF\x00\x00\x00\x00WAVE"
                connection.getresponse.return_value.read.return_value = wav
                path = Path(folder) / "sample.wav"
                exports.speak("テスト", path)
                connect.assert_called_once_with(host, 8088, timeout=90)
                self.assertEqual(connection.request.call_args.args[:2], ("POST", "/v1/audio/speech"))
                self.assertEqual(path.read_bytes(), wav)
                connection.close.assert_called_once()

    def test_send_only_rendered_frames_and_narration_and_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "report.mp4"
            for name in ("1.png", "1.wav", "private.svs"):
                (root / name).write_bytes(b"fixture")
            actions = []

            def fake_cli(args, **kwargs):
                action = args[1]
                actions.append(action)
                self.assertEqual(args[-2], "-s")
                self.assertTrue(args[-1].startswith("titan-video-"))
                if action == "upload":
                    with ZipFile(args[2]) as archive:
                        self.assertEqual(archive.namelist(), ["1.png", "1.wav"])
                if action == "exec":
                    compile(Path(args[3]).read_text(), args[3], "exec")
                if action == "download":
                    Path(args[3]).write_bytes(b"\x00\x00\x00\x18ftyp")

            with patch("exports.shutil.which", return_value="/fake/colab"), patch(
                "exports.subprocess.run", side_effect=fake_cli
            ):
                exports.colab_video(output, 1)
            self.assertEqual(actions, ["new", "upload", "exec", "download", "stop"])

    def test_colab_stops_after_encoding_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "1.png").touch()
            (root / "1.wav").touch()
            actions = []

            def fake_cli(args, **kwargs):
                actions.append(args[1])
                if args[1] == "exec":
                    raise subprocess.CalledProcessError(1, args)

            with patch("exports.shutil.which", return_value="/fake/colab"), patch(
                "exports.subprocess.run", side_effect=fake_cli
            ):
                with self.assertRaisesRegex(ValueError, "動画作成に失敗"):
                    exports.colab_video(root / "report.mp4", 1)
            self.assertEqual(actions, ["new", "upload", "exec", "stop"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is optional")
    def test_mp4_contains_video_and_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            exports.Image.new("RGB", (320, 180)).save(root / "1.png")
            exports.run("ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=1", root / "1.wav")
            exports.encode_video(root / "report.mp4", 1)
            streams = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                               "stream=codec_type", "-of", "csv=p=0",
                                               root / "report.mp4"], text=True)
            self.assertEqual(set(streams.splitlines()), {"video", "audio"})
