"""Extract a public Instagram Reel's caption and speech transcript."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse


def validate_reel_url(url: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in {"instagram.com", "www.instagram.com", "m.instagram.com", "instagr.am"}:
        raise ValueError("URL must belong to instagram.com or instagr.am")
    if not re.fullmatch(r"/(?:reel|reels|p)/[A-Za-z0-9_-]+/?", parsed.path):
        raise ValueError("URL must point to an Instagram Reel or post")


@lru_cache(maxsize=1)
def _load_model(model_name):
    from faster_whisper import WhisperModel
    return WhisperModel(model_name, device="cpu", compute_type="int8")


def extract_reel(url: str, model_name: str = "base", *, language: str | None = None,
                 allow_partial: bool = False, local_media: dict | None = None) -> dict:
    validate_reel_url(url)

    # Explicit, already acquired browser media; never an automatic download fallback.
    local_path = None
    if local_media is not None:
        if local_media.get('url') != url:
            raise ValueError('Local media URL differs from the requested Reel')
        local_path = Path(local_media['path'])
        if not local_path.is_file() or not 0 < local_path.stat().st_size <= 60 * 1024**2:
            raise ValueError('Local media is missing, empty, or exceeds 60 MiB')
        if hashlib.sha256(local_path.read_bytes()).hexdigest() != local_media.get('sha256'):
            raise ValueError('Local media checksum differs from its receipt')
        if (not isinstance(local_media.get('caption'), str) or not local_media['caption']
                or not local_media.get('caption_source')):
            raise ValueError('A verified full browser caption and source are required')
        observed = datetime.fromisoformat(local_media['observed_at'])
        if observed.tzinfo is None:
            raise ValueError('Browser observation requires a timezone')

    try:
        import yt_dlp
    except ImportError as error:
        raise RuntimeError(
            "Missing dependency. Install packages with: pip install -r requirements.txt"
        ) from error

    with tempfile.TemporaryDirectory(prefix="script-extractor-") as temp_dir:
        output_template = str(Path(temp_dir) / "audio.%(ext)s")
        options = {
            "format": "bestaudio/best",
            "outtmpl": output_template,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "retries": 0,
            "extractor_retries": 0,
            "socket_timeout": 20,
        }
        if local_path is not None:
            metadata = {'description': local_media['caption']}
            audio_path = local_path
        else:
            with yt_dlp.YoutubeDL(options) as downloader:
                metadata = downloader.extract_info(url, download=True)
                audio_path = Path(downloader.prepare_filename(metadata))

        if not audio_path.is_file():
            downloads = metadata.get("requested_downloads") or []
            downloaded_path = downloads[0].get("filepath") if downloads else None
            if not downloaded_path or not Path(downloaded_path).is_file():
                raise RuntimeError("Could not locate the downloaded Reel audio")
            audio_path = Path(downloaded_path)

        quality = {"model": model_name, "language": language, "audio_verified": False,
                   "warnings": ["raw_asr_unverified"]}
        segment_rows = []
        try:
            model = _load_model(model_name)
            segments, info = model.transcribe(str(audio_path), language=language,
                                               beam_size=5, vad_filter=True)
            for segment in segments:
                segment_rows.append({key: getattr(segment, key, None) for key in
                                     ("start", "end", "text", "avg_logprob",
                                      "no_speech_prob", "compression_ratio")})
            transcript = " ".join(row["text"].strip() for row in segment_rows).strip()
            quality["language"] = getattr(info, "language", language)
            quality["state"] = "speech_extracted" if transcript else "no_speech_detected"
            if any((row["avg_logprob"] is not None and row["avg_logprob"] < -1)
                   or (row["no_speech_prob"] is not None and row["no_speech_prob"] > .6)
                   or (row["compression_ratio"] is not None and row["compression_ratio"] > 2.4)
                   for row in segment_rows):
                quality["warnings"].append("low_confidence_segments")
        except Exception as error:
            if not allow_partial:
                raise
            # Retain the downloaded caption, but never call interrupted ASR complete.
            transcript, segment_rows = "", []
            quality.update(state="speech_failed", error_type=type(error).__name__)
            quality["warnings"].append("speech_failed")

    return {
        "url": url,
        "title": str(metadata.get("title") or ""),
        "caption": str(metadata.get("description") or ""),
        "caption_state": ("full_browser_caption" if local_path is not None else
                          "full_description" if metadata.get("description") else
                          "description_empty" if metadata.get("description") == "" else
                          "description_unavailable"),
        "transcript": transcript,
        "segments": segment_rows,
        "speech_quality": quality,
        **({'caption_source': local_media['caption_source'],
            'observed_at': local_media['observed_at'],
            'media_sha256': local_media['sha256'],
            'media_source': 'Explicit browser-acquired local file; no URL download'}
           if local_path is not None else {}),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Public Instagram Reel URL")
    parser.add_argument("--model", default="base", help="Whisper model size (default: base)")
    args = parser.parse_args()

    try:
        result = extract_reel(args.url, args.model)
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
