#!/usr/bin/env python3
"""영상편집기능/AUDIO_RESTORATION_GUIDE.md 의 음량·효과음 항목을 출력 MP4에서 검사한다.

usage: guide_check.py <mp4> [--sfx-cues cues.json] [--json]
cues.json: [{"t": 1.23, "file": "whoosh_a.wav"}, ...] (시간순이 아니어도 된다)
exit 0 통과, 2 가이드 위반, 1 입력 오류.

음량 기준은 2026-12-14 사용자 확정값(통합 -13.5~-13.0 LUFS, True Peak -1.0 dBTP 이하)이다.
무음 -32dB/0.12초는 컷 판정 기준(-38~-42dB, CUT_EDITING_GUIDE.md)이 아니라
"발음 보호 구간인지 확인" 신호로만 쓴다.
"""
import argparse
import json
import math
import os
import shutil
import re
import subprocess
import sys

LUFS_RANGE = (-13.5, -13.0)   # AUDIO_RESTORATION_GUIDE.md 목표 음량 -13.0 LUFS (2026-12-14 확정)
TRUE_PEAK_MAX = -1.0
QUIET_GAP_DB = 10.0           # 가이드 5번: 말소리 구간 단기 음량이 통합 음량보다 이만큼 낮으면 작은 구간
QUIET_MIN_SECONDS = 1.0
SILENCE_DB = -32              # 가이드 2번: 기존 PACING 재측정 기준
SILENCE_MIN = 0.12
LEAD_SILENCE_MAX = 0.10


def run(cmd):
    # VS Code's non-login environment may omit Homebrew from PATH.
    if cmd[0] in ('ffprobe', 'ffmpeg') and not shutil.which(cmd[0]):
        installed = '/opt/homebrew/bin/' + cmd[0]
        if os.path.isfile(installed):
            cmd = [installed, *cmd[1:]]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired as e:
        raise ValueError('미디어 측정 시간 제한 120초 초과; 자동 재시도하지 않음') from e


def has_audio(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", path])
    if r.returncode != 0:
        raise ValueError("ffprobe 실패: 손상되었거나 읽을 수 없는 파일")
    return bool(r.stdout.strip())


def loudness(path):
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=peak=true:framelog=info", "-f", "null", "-"])
    if r.returncode != 0:
        raise ValueError("ffmpeg 음량 측정 실패")
    shorts = []
    for m in re.finditer(r"t:\s*([\d.]+).*?S:\s*(-?[\d.]+|-inf)", r.stderr):
        s = m.group(2)
        shorts.append((float(m.group(1)), float("-inf") if s == "-inf" else float(s)))
    summary = r.stderr[r.stderr.rfind("Summary:"):]
    measured = re.search(r"I:\s*(-?[\d.]+) LUFS", summary)
    if not measured:
        raise ValueError('통합 음량 측정값 없음')
    integrated = float(measured.group(1))
    peak = re.search(r"Peak:\s*(-?[\d.]+|-inf) dBFS", summary)
    if not peak or peak.group(1) == '-inf':
        raise ValueError('유효한 최대 음량 측정값 없음')
    true_peak = float(peak.group(1))
    if not all(math.isfinite(v) for v in [integrated, true_peak]):
        raise ValueError('유효하지 않은 음량 측정값')
    return integrated, true_peak, shorts


def quiet_spans(shorts, integrated):
    # 단기(3초) 음량이 무음이 아닌데 통합 음량보다 QUIET_GAP_DB 이상 낮은 연속 구간
    spans, start, last = [], None, None
    floor = integrated - QUIET_GAP_DB
    for t, s in shorts:
        low = s != float("-inf") and s > -70 and s < floor
        if low and start is None:
            start = t
        if not low and start is not None:
            if t - start >= QUIET_MIN_SECONDS:
                spans.append([round(start, 2), round(t, 2)])
            start = None
        last = t
    if start is not None and last is not None and last - start >= QUIET_MIN_SECONDS:
        spans.append([round(start, 2), round(last, 2)])
    return spans


def silences(path):
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", f"silencedetect=n={SILENCE_DB}dB:d={SILENCE_MIN}", "-f", "null", "-"])
    if r.returncode != 0:
        raise ValueError('ffmpeg 무음 측정 실패; 무음 0곳으로 처리하지 않음')
    out, start = [], None
    for line in r.stderr.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
        m = re.search(r"silence_end: ([\d.]+)", line)
        if m and start is not None:
            out.append([round(start, 3), round(float(m.group(1)), 3)])
            start = None
    return out


def validate_cues(cues):
    if not isinstance(cues, list):
        raise ValueError('효과음 큐는 배열이어야 함')
    for c in cues:
        if not isinstance(c, dict) or isinstance(c.get('t'), bool) or not isinstance(c.get('t'), (int, float)) or not math.isfinite(c['t']) or c['t'] < 0 or not isinstance(c.get('file'), str) or not c['file'].strip():
            raise ValueError('효과음 큐의 시간/파일 오류')
        context = c.get('repeat_context')
        if context is not None and (not isinstance(context, dict) or context.get('kind') not in ['same_material', 'numbering'] or not isinstance(context.get('id'), str) or not context['id'].strip()):
            raise ValueError('반복 예외에는 same_material/numbering 및 동일 자료 ID 필요')


def repeated_sfx(cues):
    validate_cues(cues)
    ordered = sorted(cues, key=lambda c: float(c["t"]))
    return [[ordered[i - 1]["t"], ordered[i]["t"], ordered[i]["file"]]
            for i in range(1, len(ordered)) if ordered[i]["file"] == ordered[i - 1]["file"]
            and not (ordered[i].get('repeat_context') and ordered[i].get('repeat_context') == ordered[i - 1].get('repeat_context'))]


def check(path, cues=None):
    if cues is not None:
        validate_cues(cues)
    if not has_audio(path):
        raise ValueError("오디오 트랙 없음")
    integrated, true_peak, shorts = loudness(path)
    sil = silences(path)
    lead = sil[0][1] if sil and sil[0][0] == 0.0 else 0.0
    issues = []
    if cues is None:
        issues.append('효과음 반복 검사 미실행: 큐 파일 필요 (효과음이 없으면 명시적 빈 배열)')
    if not LUFS_RANGE[0] <= integrated <= LUFS_RANGE[1]:
        issues.append(f"통합 음량 {integrated} LUFS (기준 {LUFS_RANGE[0]}~{LUFS_RANGE[1]})")
    if true_peak > TRUE_PEAK_MAX:
        issues.append(f"최대 {true_peak} dB (기준 {TRUE_PEAK_MAX} 이하)")
    quiet = quiet_spans(shorts, integrated)
    if quiet:
        issues.append(f"작은 음량 구간 {quiet}")
    if lead > LEAD_SILENCE_MAX:
        issues.append(f"시작 무음 {lead}초 (기준 {LEAD_SILENCE_MAX}초 이하)")
    inner = [s for s in sil if s[0] > 0.0]
    if inner:
        issues.append(f"{SILENCE_DB}dB {SILENCE_MIN}초 이상 무음 {len(inner)}곳 — 발음 보호 구간인지 확인")
    rep = repeated_sfx(cues) if cues else []
    ordered = sorted(cues or [], key=lambda c: c['t'])
    exceptions = [{'times': [a['t'], b['t']], 'file': b['file'], 'repeat_context': b['repeat_context']}
                  for a, b in zip(ordered, ordered[1:]) if a['file'] == b['file'] and b.get('repeat_context') and a.get('repeat_context') == b['repeat_context']]
    if rep:
        issues.append(f"같은 효과음 연속 {rep}")
    return {"mp4": path, "integrated_lufs": integrated, "true_peak_db": true_peak, "lead_silence": lead,
            "silences": inner, "quiet_spans": quiet, "repeated_sfx": rep,
            "sfx_checked": cues is not None, "sfx_repeat_exceptions": exceptions, "issues": issues, "pass": not issues}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mp4")
    ap.add_argument("--sfx-cues")
    a = ap.parse_args(argv)
    try:
        cues = json.load(open(a.sfx_cues, encoding="utf-8")) if a.sfx_cues else None
        result = check(a.mp4, cues)
    except (ValueError, OSError, KeyError, AttributeError) as e:
        print(json.dumps({"mp4": a.mp4, "error": str(e)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1, allow_nan=False))
    return 0 if result["pass"] else 2


if __name__ == "__main__":
    sys.exit(main())
