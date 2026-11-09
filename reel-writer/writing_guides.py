"""Shared stage guides for drafting, planning and semantic review; no network."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUIDE_FILES = {
    'material': 'MATERIAL_GUIDE.md',
    'structure': 'STRUCTURE_GUIDE.md',
    'hook': 'HOOK_EXAMPLES.md',
    'sentence': 'SENTENCE_GUIDE.md',
}


def read_guides():
    guides = {}
    for stage, filename in GUIDE_FILES.items():
        try:
            text = (HERE / filename).read_text(encoding='utf-8')
        except (OSError, UnicodeError) as exc:
            raise ValueError(f'작성 가이드를 읽을 수 없습니다: {filename}') from exc
        if not text.strip():
            raise ValueError(f'작성 가이드가 비어 있습니다: {filename}')
        guides[stage] = text
    return guides
