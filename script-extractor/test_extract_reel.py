import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from extract_reel import _load_model, extract_reel, validate_reel_url
from queue_runner import process_queue


class ReelUrlTests(unittest.TestCase):
    def test_accepts_reel_urls_and_share_parameters(self):
        validate_reel_url("https://www.instagram.com/reel/ABC123/?igsh=share")
        validate_reel_url("https://www.instagram.com/reels/ABC123/")
        for code in ("Dafbc4wzNU2", "DcZx8kjzRja", "Dei8_a_hF2P"):
            validate_reel_url(f"https://www.instagram.com/p/{code}/?q=다이어트")

    def test_rejects_non_instagram_and_non_reel_urls(self):
        for url in (
            "https://example.com/reel/ABC123/",
            "https://www.instagram.com/p/",
            "https://www.instagram.com/p/ABC123/extra/",
            "https://www.instagram.com/username/",
            "not a URL",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_reel_url(url)


class ExtractReelTests(unittest.TestCase):
    def setUp(self):
        _load_model.cache_clear()

    def tearDown(self):
        _load_model.cache_clear()

    def test_returns_caption_and_transcript_without_external_services(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            audio_path = Path(temp_dir) / "audio.m4a"
            audio_path.touch()

            class FakeDownloader:
                def __init__(self, options):
                    self.options = options

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def extract_info(self, url, download):
                    return {
                        "title": "Reel title",
                        "description": "Caption text",
                    }

                def prepare_filename(self, metadata):
                    return str(audio_path)

            class FakeWhisperModel:
                def __init__(self, model_name, device, compute_type):
                    self.settings = (model_name, device, compute_type)

                def transcribe(self, path, beam_size, vad_filter, language=None):
                    self.settings = (path, beam_size, vad_filter, language)
                    return iter(
                        [
                            types.SimpleNamespace(text=" 안녕하세요 "),
                            types.SimpleNamespace(text="릴스"),
                        ]
                    ), None

            fake_yt_dlp = types.SimpleNamespace(YoutubeDL=FakeDownloader)
            fake_whisper = types.SimpleNamespace(WhisperModel=FakeWhisperModel)
            with patch.dict(sys.modules, {"yt_dlp": fake_yt_dlp, "faster_whisper": fake_whisper}):
                result = extract_reel("https://www.instagram.com/p/ABC123/?q=다이어트",
                                      language="ko", allow_partial=True)

        self.assertEqual(result["caption"], "Caption text")
        self.assertEqual(result["caption_state"], "full_description")
        self.assertEqual(result["transcript"], "안녕하세요 릴스")
        self.assertEqual(result["title"], "Reel title")
        self.assertEqual(result["speech_quality"]["state"], "speech_extracted")
        self.assertEqual(result["speech_quality"]["language"], "ko")
        self.assertFalse(result["speech_quality"]["audio_verified"])
        self.assertEqual(len(result["segments"]), 2)

    def test_partial_asr_failure_keeps_caption_and_does_not_report_silence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            audio = Path(temp_dir) / "audio.m4a"
            audio.touch()
            downloader = unittest.mock.MagicMock()
            downloader.__enter__.return_value = downloader
            downloader.extract_info.return_value = {"description": "original caption"}
            downloader.prepare_filename.return_value = str(audio)
            model = unittest.mock.Mock()
            model.transcribe.side_effect = RuntimeError("ASR failed")
            with patch.dict(sys.modules, {"yt_dlp": types.SimpleNamespace(YoutubeDL=lambda _: downloader)}), patch("extract_reel._load_model", return_value=model):
                result = extract_reel("https://www.instagram.com/p/ABC123/", allow_partial=True)
                self.assertEqual(result["caption"], "original caption")
                self.assertEqual(result["caption_state"], "full_description")
                self.assertEqual(result["transcript"], "")
                self.assertEqual(result["speech_quality"]["state"], "speech_failed")
                with self.assertRaises(RuntimeError):
                    extract_reel("https://www.instagram.com/p/ABC123/")

    def test_download_access_failure_is_not_hidden_by_partial_mode(self):
        downloader = unittest.mock.MagicMock()
        downloader.__enter__.return_value = downloader
        downloader.extract_info.side_effect = RuntimeError("403 access blocked")
        with patch.dict(sys.modules, {"yt_dlp": types.SimpleNamespace(YoutubeDL=lambda _: downloader)}), patch("extract_reel._load_model") as loader:
            with self.assertRaises(RuntimeError):
                extract_reel("https://www.instagram.com/p/ABC123/", allow_partial=True)
            loader.assert_not_called()

    def test_missing_description_is_not_verified_empty_caption(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            audio = Path(temp_dir) / "audio.m4a"
            audio.touch()
            downloader = unittest.mock.MagicMock()
            downloader.__enter__.return_value = downloader
            downloader.prepare_filename.return_value = str(audio)
            model = unittest.mock.Mock()
            model.transcribe.return_value = (iter([]), None)
            with patch.dict(sys.modules, {"yt_dlp": types.SimpleNamespace(YoutubeDL=lambda _: downloader)}), patch("extract_reel._load_model", return_value=model):
                for metadata, state in [({}, "description_unavailable"),
                                        ({"description": None}, "description_unavailable"),
                                        ({"description": ""}, "description_empty")]:
                    with self.subTest(metadata=metadata):
                        downloader.extract_info.return_value = metadata
                        result = extract_reel("https://www.instagram.com/p/ABC123/")
                        self.assertEqual(result["caption"], "")
                        self.assertEqual(result["caption_state"], state)


class QueueRunnerTests(unittest.TestCase):
    def test_keeps_queue_skips_saved_results_and_retries_failed_urls(self):
        url_ok = "https://www.instagram.com/reel/OK123/"
        url_retry = "https://www.instagram.com/reel/RETRY123/"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            queue_path = root / "urls.txt"
            output_dir = root / "results"
            queue_path.write_text(
                f"{url_ok}\n{url_ok}\n{url_retry}\n", encoding="utf-8"
            )
            extracted: list[str] = []
            retry_succeeds = False

            def fake_extractor(url):
                nonlocal retry_succeeds
                extracted.append(url)
                if url == url_retry and not retry_succeeds:
                    raise RuntimeError("temporary download failure")
                return {"url": url, "title": "Title", "caption": "Caption", "transcript": "Words"}

            first = process_queue(queue_path, output_dir, fake_extractor)
            retry_succeeds = True
            second = process_queue(queue_path, output_dir, fake_extractor)

            self.assertEqual(first, {"processed": 1, "skipped": 1, "failed": 1})
            self.assertEqual(second, {"processed": 1, "skipped": 2, "failed": 0})
            self.assertEqual(extracted.count(url_ok), 1)
            self.assertEqual(extracted.count(url_retry), 2)
            self.assertEqual(queue_path.read_text(encoding="utf-8").count(url_ok), 2)
            self.assertEqual(len((output_dir / "failures.jsonl").read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
