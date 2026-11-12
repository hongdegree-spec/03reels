#!/usr/bin/env python3
"""Read-only reuse of script-extractor's runtime, never its application modules.
No model download: existing HF snapshot only. Output times refer to source audio.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import subprocess

SETTINGS = dict(language='ko', word_timestamps=True, beam_size=5, temperature=0,
                condition_on_previous_text=False, vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=150))
VERSION = 5

def digest(filename):
    with open(filename, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def local_model(name='small'):
    root = Path.home() / '.cache/huggingface/hub' / ('models--Systran--faster-whisper-' + name)
    ref = root / 'refs/main'
    candidates = [root / 'snapshots' / ref.read_text().strip()] if ref.exists() else sorted((root/'snapshots').glob('*'))
    for p in candidates:
        if all((p/f).is_file() for f in ('model.bin','config.json','tokenizer.json','vocabulary.txt')):
            return p
    raise ValueError('MODEL_CACHE_MISSING: existing faster-whisper model required; no automatic download')

def infer(filename, model_path, audio_track=0):
    from faster_whisper import WhisperModel
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    import numpy as np
    # Explicit mapping also excludes DJI safety/backup tracks from ASR.
    raw = subprocess.run(['/opt/homebrew/bin/ffmpeg', '-v', 'error', '-xerror',
                          '-i', str(filename), '-map', f'0:a:{audio_track}',
                          '-vn', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'],
                         check=True, capture_output=True, timeout=600)
    audio = np.frombuffer(raw.stdout, dtype=np.float32)
    speech = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=500, speech_pad_ms=0))
    if not speech:
        raise ValueError('NO_SPEECH: no speech detected')
    model = WhisperModel(str(model_path), device='cpu', compute_type='int8', cpu_threads=4, local_files_only=True)
    recognized = recognize_regions(audio, speech, model)
    words, texts = recognized['words'], recognized['segments']
    if not words:
        raise ValueError('NO_SPEECH: no words recognized')
    edit_speech = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=100, speech_pad_ms=0))
    return dict(words=words, segments=texts,
                speech=[dict(start=s['start']/16000, end=s['end']/16000) for s in edit_speech],
                recognition_speech=[dict(start=s['start']/16000, end=s['end']/16000) for s in speech],
                untranscribed_speech=recognized['untranscribed_speech'])

def recognize_regions(audio, speech, model):
    words, texts, untranscribed = [], [], []
    # Whisper may suppress repeated sentences across a long pause. Recognize each
    # VAD region independently, then restore original-source coordinates.
    for region in speech:
        a = max(0, region['start'] - 2400)
        b = min(len(audio), region['end'] + 2400)
        settings = dict(SETTINGS, vad_filter=False)
        segments, _ = model.transcribe(audio[a:b], **settings)
        count = len(words)
        for s in segments:
            texts.append(dict(start=s.start+a/16000, end=s.end+a/16000, text=s.text.strip()))
            for w in s.words or []:
                if w.word.strip():
                    raw_start, raw_end = w.start+a/16000, w.end+a/16000
                    start = max(region['start']/16000, raw_start)
                    end = min(region['end']/16000, max(start, raw_end))
                    start = min(start, end)
                    words.append(dict(start=start, end=end, text=w.word.strip(),
                                      probability=w.probability, raw_start=raw_start, raw_end=raw_end))
        if len(words) == count:
            untranscribed.append(dict(start=region['start']/16000, end=region['end']/16000,
                                      reason='VAD speech region returned no words; review possible nonverbal sound'))
    return dict(words=words, segments=texts, untranscribed_speech=untranscribed)

def transcribe(filename, cache_dir, model_path=None, infer_fn=infer, audio_track=0):
    if not isinstance(audio_track, int) or isinstance(audio_track, bool) or audio_track < 0:
        raise ValueError("AUDIO_TRACK: expected zero-based nonnegative audio track")
    filename = Path(filename).resolve(strict=True)
    model_path = Path(model_path or local_model())
    import importlib.metadata
    identity = dict(adapter=VERSION, faster_whisper=importlib.metadata.version('faster-whisper'),
                    model='Systran/faster-whisper-' + model_path.parent.parent.name.split('faster-whisper-')[-1], revision=model_path.name, audio_track=audio_track,
                    settings=SETTINGS, chunk_strategy='independent_vad500_regions_pad150ms_clamp_words_edit_vad100_untranscribed_diagnostics', source_sha256=digest(filename))
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    cache = Path(cache_dir); cache.mkdir(parents=True, exist_ok=True)
    target = cache/(key+'.json')
    if target.exists():
        data = json.loads(target.read_text())
        if data.get('identity') != identity:
            raise ValueError('CACHE_INVALID: identity mismatch')
        return dict(data, cache_hit=True)
    # Fail concurrent same-source requests rather than running inference twice.
    lock = cache/(key+'.lock')
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    temp = None
    try:
        os.write(fd, str(os.getpid()).encode())
        result = infer_fn(filename, model_path, audio_track)
        if digest(filename) != identity['source_sha256']:
            raise ValueError('SOURCE_CHANGED: input changed during transcription')
        data = dict(identity=identity, cache_key=key, **result)
        with tempfile.NamedTemporaryFile(mode='w', dir=cache, delete=False) as f:
            temp = f.name
            json.dump(data, f, ensure_ascii=False); f.flush(); os.fsync(f.fileno())
        os.replace(temp, target); temp = None
        return dict(data, cache_hit=False)
    finally:
        os.close(fd); lock.unlink()
        if temp: Path(temp).unlink(missing_ok=True)

def main():
    p = argparse.ArgumentParser(); p.add_argument('file'); p.add_argument('--cache', required=True)
    p.add_argument('--audio-track', type=int, default=0)
    p.add_argument('--model', choices=['small', 'medium'], default='small')
    a = p.parse_args()
    try:
        print(json.dumps(transcribe(a.file, a.cache, local_model(a.model), audio_track=a.audio_track), ensure_ascii=False))
        return 0
    except Exception as e:
        print(json.dumps(dict(status='blocked', error=str(e)), ensure_ascii=False), file=sys.stderr)
        return 1
if __name__ == '__main__':
    sys.exit(main())
