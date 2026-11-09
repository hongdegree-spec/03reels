"""Sequential, checkpointed full-caption/ASR extraction; one reused speech model."""
import json
import signal
import sys
import time
from pathlib import Path
from extract_reel import extract_reel


def write(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    temp.replace(path)


def batch(manifest, output):
    output = Path(output)
    results = json.loads(output.read_text()) if output.exists() else {}
    items = manifest['items']
    codes = [r['code'] for r in items]
    if not 1 <= len(codes) <= 160 or len(codes) != len(set(codes)) or set(results) - set(codes):
        raise ValueError('Invalid bounded corpus or checkpoint')
    delay = manifest.get('delay', 30)
    if delay < 30:
        raise ValueError('Extraction requests require a 30-second interval')
    attempted = False
    for row in items:
        code = row['code']
        if code in results:
            continue
        if attempted:
            time.sleep(delay)
        attempted = True
        def timeout(*_):
            raise TimeoutError('Extraction deadline')
        signal.signal(signal.SIGALRM, timeout)
        signal.alarm(manifest.get('item_timeout', 300))
        stop = False
        try:
            value = extract_reel(row['url'], manifest.get('model', 'base'),
                                 language=manifest.get('language'), allow_partial=True)
            value['status'] = ('speech_extracted' if value['transcript'] else
                               value['speech_quality']['state'])
            value['source'] = 'yt-dlp full description / faster-whisper raw ASR'
        except Exception as error:
            # Never persist signed download URLs or private headers from stderr.
            stop = any(s in str(error).lower() for s in
                       ('429', '403', '401', 'rate-limit', 'login required', 'too many requests', 'rate limit', 'challenge',
                        "this content isn't available to everyone", "can't be seen by certain audiences"))
            value = {'url': row['url'], 'caption': '', 'transcript': '',
                     'status': 'access_blocked' if stop else 'extraction_failed',
                     'source': 'yt-dlp / faster-whisper; text unavailable',
                     'error': '접근 제한' if stop else '원문 추출 실패; 추정으로 채우지 않음',
                     'error_type': type(error).__name__}
        finally:
            signal.alarm(0)
        results[code] = value
        write(output, results)
        print(json.dumps({'code': code, 'completed': len(results), 'total': len(items),
                          'status': value['status'], 'caption_chars': len(value['caption']),
                          'speech_chars': len(value['transcript'])}), flush=True)
        if stop:
            raise RuntimeError('Instagram 접근 제한. 자동 재시도하지 않습니다.')
    return results


if __name__ == '__main__':
    try:
        batch(json.loads(Path(sys.argv[1]).read_text()), sys.argv[2])
    except Exception:
        print('Batch extraction stopped; inspect checkpoint statuses.', file=sys.stderr)
        raise SystemExit(2)
