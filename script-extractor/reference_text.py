"""Lossless reference text contract shared by Notion exporters and workflows."""
import html
import re

SPEECH_FIELDS = ('대제목', '후킹', '본문', 'CTA')


def extraction_complete(item):
    """A caption is never evidence that ASR ran; retain explicit no-speech results."""
    if not isinstance(item, dict):
        return False
    caption, transcript = item.get('caption'), item.get('transcript')
    if not isinstance(caption, str) or not isinstance(transcript, str):
        return False
    caption_state = item.get('caption_state')
    browser_caption = (caption_state == 'full_browser_caption' and bool(caption)
                       and bool(item.get('caption_source')) and bool(item.get('observed_at')))
    if not (browser_caption or (caption_state == 'full_description' and bool(caption)) or
            (caption_state == 'description_empty' and caption == '')):
        return False
    quality = item.get('speech_quality', {})
    if (not isinstance(quality, dict) or not isinstance(quality.get('warnings', []), list)
            or 'speech_failed' in quality.get('warnings', [])):
        return False
    if item.get('status') == 'speech_extracted':
        # Older successful checkpoints predate speech_quality; preserve their raw ASR.
        return bool(transcript.strip()) and quality.get('state') in (None, 'speech_extracted')
    return (item.get('status') == 'no_speech_detected' and transcript == ''
            and quality.get('state') == 'no_speech_detected' and bool(quality.get('model'))
            and item.get('segments') == [])


def display_original(text):
    """Map line/paragraph separators to stable, visible Notion line breaks.

    The caller retains the exact source. Notion normalizes CRLF and discards
    U+2028 and zero-width spaces in native text; affected originals need an
    ASCII JSON backup. Keep joiners used by emoji and other writing systems.
    """
    return text.replace('\r\n', '\n').replace('\r', '\n').replace('\u2028', '\n').replace('\u2029', '\n\n').replace('\u200b', '')


def encode_original(text):
    """Protect Markdown/XML syntax while retaining literal words and newlines."""
    encoded = re.sub(r'([\\*_~`$\[\]{}|^])', r'\\\1', html.escape(display_original(text), quote=False))
    # Keep literal markers explicit; native readback also checks normalization.
    encoded = re.sub(r'(?m)^([ \t]*)([-+])(?=\s)', r'\1\\\2', encoded)
    return encoded.replace('\n', '<br>')


def original_text(item, field):
    value = item.get(field)
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError(field + ' 원문은 문자열이어야 합니다.')
    return value


def speech_sections(item):
    """Only exact, ordered slices may enter the speech table; never summaries."""
    transcript = original_text(item, 'transcript')
    sections = item.get('speech_sections')
    if sections is None:
        # Without reviewed boundaries, retain the entire transcript in one cell.
        return {field: transcript if field == '본문' else '' for field in SPEECH_FIELDS}
    if not isinstance(sections, dict) or set(sections) != set(SPEECH_FIELDS):
        raise ValueError('음성 원문 구간은 대제목·후킹·본문·CTA 네 칸이어야 합니다.')
    if any(not isinstance(sections[field], str) for field in SPEECH_FIELDS):
        raise ValueError('음성 원문 구간은 문자열이어야 합니다.')
    if ''.join(sections[field] for field in SPEECH_FIELDS) != transcript:
        raise ValueError('음성 원문 구간에 수정·요약·누락·중복·순서 변경이 있습니다.')
    return {field: sections[field] for field in SPEECH_FIELDS}
