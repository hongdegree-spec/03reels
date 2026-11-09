import copy
import hashlib
import json
import tempfile
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from hook_library import (analyze_openings, canonical_url, catalog, collect_openings,
                          context, read_collected, validate_selection, research_references)
from reel_writer import prepare, plan, snapshot, DEFAULT_HEADING
from test_reel_writer import fetched


def sample(code='one'):
    corpus = {code: {'url': 'https://www.instagram.com/reel/' + code + '/',
                     'caption': '게시글 도입입니다. 상세 조건', 'transcript': '왜 안 될까요? 이 방법을 확인하세요.',
                     'segments': [{'start': 0.5, 'text': '왜 안 될까요?'}]}}
    metrics = [{'code': code, 'url': corpus[code]['url'], 'views': 500000,
                'observed_at': '2026-10-28T10:00:00+09:00'}]
    analysis = {'references': [{'code': code, 'relevant': True, 'kind': 'knowhow',
                               'hook_analysis': {'field': 'transcript', 'quote': '왜 안 될까요?',
                                                 'pattern_id': 'problem', 'mechanism': '문제의 원인에 대한 궁금증',
                                                 'promise': '원인을 설명하고 행동 제시'}}]}
    return corpus, metrics, analysis


def draft_for(ctx):
    return {'script': {'후킹': '왜 반복되는지 확인하세요.', '본문': '원인부터 확인하고 이렇게 행동하세요.'},
            'analysis': {'hook_context': ctx, 'hook_selection': {
                'pattern_id': 'problem', 'reference_id': ctx['preferred_ids'][0],
                'reason': '같은 분야의 문제 질문 구조', 'adaptation': '질문을 이번 대상의 문제로 구체화',
                'opening_text': '왜 반복되는지 확인하세요.', 'resolution': '원인부터 확인하고'}}}


class HookLibraryTests(unittest.TestCase):
    def test_final_selected_reference_precedes_other_current_hooks(self):
        rows = []
        for code in ('other', 'final'):
            corpus, metrics, analysis = sample(code)
            rows.extend(analyze_openings(corpus, metrics, ['교육'], analysis))
        with tempfile.TemporaryDirectory() as tmp:
            ctx = context(['교육'], rows, Path(tmp) / 'bank.json', selected_codes=['final'])
        self.assertEqual(ctx['selection_basis'], 'final_selected_references')
        self.assertEqual(ctx['preferred_ids'], [rows[1]['id']])
        self.assertEqual(ctx['references'][0]['code'], 'final')
        draft = draft_for(ctx)
        validate_selection(draft, ctx)
        draft['analysis']['hook_selection']['reference_id'] = rows[0]['id']
        with self.assertRaisesRegex(ValueError, '우선 선택'):
            validate_selection(draft, ctx)

    def test_unusable_final_caption_keeps_existing_spoken_fallback(self):
        rows = []
        for code in ('other', 'final'):
            corpus, metrics, analysis = sample(code)
            rows.extend(analyze_openings(corpus, metrics, ['교육'], analysis))
        rows[1]['source_kind'] = 'caption_opening'
        with tempfile.TemporaryDirectory() as tmp:
            ctx = context(['교육'], rows, Path(tmp) / 'bank.json', selected_codes=['final'])
        self.assertEqual(ctx['selection_basis'], 'current_topic')
        self.assertEqual(ctx['preferred_ids'], [rows[0]['id']])
        self.assertNotIn(rows[1]['id'], [r['id'] for r in ctx['references']])
        validate_selection(draft_for(ctx), ctx)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'collected.json'
        c, m, a = sample()
        self.records = analyze_openings(c, m, ['정리'], a)

    def tearDown(self):
        self.tmp.cleanup()

    def test_seed_examples_have_separate_metrics_and_opening_sources(self):
        data = catalog()
        self.assertEqual(len(data['patterns']), 12)
        self.assertEqual(len(data['examples']), 7)
        self.assertEqual(len({e['id'] for e in data['examples']}), 7)
        for e in data['examples']:
            self.assertGreaterEqual(e['views'], 300000)
            self.assertTrue(e['opening_source'].startswith('https://'))
            self.assertTrue(e['metric_source'].startswith('https://'))
            self.assertEqual(e['metric_kind'], 'source_snapshot')
            self.assertFalse(e['audio_verified'])
            self.assertLessEqual(len(e['opening'].split()), 25)

    def test_permalink_variants_normalize(self):
        self.assertEqual(canonical_url('https://www.instagram.com/reels/abc/?igsh=x'),
                         'https://www.instagram.com/reel/abc/')
        self.assertEqual(canonical_url('https://youtu.be/abc?si=x'),
                         canonical_url('https://www.youtube.com/shorts/abc'))
        with self.assertRaises(ValueError): canonical_url('https://example.org/reel/abc')

    def test_mid_speech_quote_and_made_up_classification_rejected(self):
        c, m, a = sample()
        for changes in [{'quote': '이 방법을 확인하세요.'}, {'quote': '없는 첫 멘트'}, {'pattern_id': 'invented'}]:
            bad = copy.deepcopy(a)
            bad['references'][0]['hook_analysis'].update(changes)
            with self.assertRaises(ValueError): analyze_openings(c, m, ['정리'], bad)

    def test_caption_and_warning_speech_do_not_become_spoken_hook(self):
        c, m, a = sample()
        c['one']['speech_quality'] = {'warnings': ['오인식 의심']}
        with self.assertRaises(ValueError): analyze_openings(c, m, ['정리'], a)
        a['references'][0]['hook_analysis'].update(field='caption', quote='게시글 도입입니다.')
        records = analyze_openings(c, m, ['정리'], a)
        self.assertEqual(records[0]['source_kind'], 'caption_opening')
        collect_openings(records, self.path)
        ctx = context(['정리'], records, self.path)
        self.assertEqual(ctx['priority'], 'cross_field_library')
        self.assertNotIn(records[0]['id'], ctx['preferred_ids'])

    def test_no_timestamps_are_not_audio_verification(self):
        c, m, a = sample()
        c['one'].pop('segments')
        record = analyze_openings(c, m, ['정리'], a)[0]
        self.assertEqual(record['source_kind'], 'transcript_prefix')
        self.assertIsNone(record['start_seconds'])
        self.assertFalse(record['audio_verified'])

    def test_missing_legacy_analysis_remains_pending(self):
        c, m, _ = sample()
        records = analyze_openings(c, m, ['정리'])
        self.assertEqual(records[0]['status'], 'pending_analysis')
        collect_openings(records, self.path)
        self.assertEqual(context(['정리'], path=self.path)['priority'], 'cross_field_library')

    def test_retry_deduplicates_and_keeps_metric_observations(self):
        collect_openings(self.records, self.path)
        before = self.path.read_bytes()
        collect_openings(self.records, self.path)
        self.assertEqual(before, self.path.read_bytes())
        older = copy.deepcopy(self.records)
        older[0].update(views=700000, observed_at='2026-10-27T10:00:00+09:00')
        collect_openings(older, self.path)
        result = read_collected(self.path)[0]
        self.assertEqual(len(result['observations']), 2)
        self.assertEqual(result['views'], 500000)  # Latest observation, not largest number.

    def test_invalid_metrics_stay_out_of_high_view_library(self):
        for changes in [{'views': None}, {'views': True}, {'views': 299999},
                        {'observed_at': None}, {'observed_at': '2026-10-28T10:00:00'}]:
            row = copy.deepcopy(self.records[0]); row.update(changes)
            receipt = collect_openings([row], self.path)
            self.assertEqual(receipt['accepted'], 0)
            self.assertFalse(self.path.exists())

    def test_current_same_field_precedes_saved_and_cross_field(self):
        collect_openings(self.records, self.path)
        saved = context(['정리'], path=self.path)
        self.assertEqual(saved['priority'], 'same_field_library')
        c, m, a = sample('new')
        current = analyze_openings(c, m, ['정리'], a)
        ctx = context(['정리'], current, self.path)
        self.assertEqual(ctx['priority'], 'current_topic')
        self.assertEqual(ctx['preferred_ids'], [current[0]['id']])
        d = draft_for(ctx)
        validate_selection(d, ctx)
        d['analysis']['hook_selection']['reference_id'] = self.records[0]['id']
        with self.assertRaisesRegex(ValueError, '우선'): validate_selection(d, ctx)

    def test_corrupt_bank_and_conflict_are_preserved(self):
        self.path.write_text('{broken')
        with self.assertRaises(ValueError): collect_openings(self.records, self.path)
        self.assertEqual(self.path.read_text(), '{broken')
        self.path.unlink()
        collect_openings(self.records, self.path)
        before = self.path.read_bytes()
        changed = copy.deepcopy(self.records); changed[0]['opening'] = '다른 원문'
        with self.assertRaisesRegex(ValueError, '충돌'): collect_openings(changed, self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_capacity_and_concurrent_updates_do_not_lose_existing_records(self):
        collect_openings(self.records, self.path)
        c, m, a = sample('two'); other = analyze_openings(c, m, ['정리'], a)
        before = self.path.read_bytes()
        with patch('hook_library.MAX_RECORDS', 1), self.assertRaisesRegex(ValueError, '상한'):
            collect_openings(other, self.path)
        self.assertEqual(self.path.read_bytes(), before)
        c, m, a = sample('three'); third = analyze_openings(c, m, ['정리'], a)
        with ThreadPoolExecutor(2) as executor:
            results = list(executor.map(lambda rows: collect_openings(rows, self.path), [other, third]))
        self.assertEqual(len(results), 2)
        self.assertEqual(len(read_collected(self.path)), 3)

    def test_missing_selection_wrong_hook_and_unfulfilled_promise_rejected(self):
        ctx = context(['정리'], self.records, self.path)
        for change in [{'pattern_id': 'unknown'}, {'opening_text': '다른 멘트'},
                       {'resolution': '본문에 없는 회수 문장'}, {'reason': ''}]:
            d = draft_for(ctx); d['analysis']['hook_selection'].update(change)
            with self.assertRaises(ValueError): validate_selection(d, ctx)

    def test_direct_writer_injects_current_reference_and_requires_choice(self):
        raw = fetched()
        raw['text'] = raw['text'].replace('참고 원문 유지', '참고 원문 유지</td></tr><tr><td>후킹</td><td>실제 질문인가요?')
        page = snapshot(raw)
        prompt, d = prepare(page, [], DEFAULT_HEADING, '새 원고')
        self.assertIn('같은 분야', prompt)
        self.assertEqual(d['analysis']['hook_context']['priority'], 'current_topic')
        d['script'] = dict(대제목='제목', 후킹='새 질문입니다.', 본문='질문의 답을 설명합니다.', CTA='실행하세요')
        with self.assertRaisesRegex(ValueError, '구조 선택'): plan(page, page, d, [])
        selected = draft_for(d['analysis']['hook_context'])['analysis']['hook_selection']
        selected.update(opening_text=d['script']['후킹'], resolution=d['script']['본문'])
        d['analysis']['hook_selection'] = selected
        self.assertTrue(plan(page, page, d, [])['content_updates'])

    def test_connected_agent_cli_writes_public_hook_and_readable_index(self):
        c, m, a = sample()
        root = self.path.parent
        for name, value in [('corpus', c), ('metrics', m), ('analysis', a)]:
            (root / (name + '.json')).write_text(json.dumps(value, ensure_ascii=False))
        result = subprocess.run([sys.executable, str(Path(__file__).with_name('hook_library.py')),
                                 '--corpus', str(root / 'corpus.json'), '--metrics', str(root / 'metrics.json'),
                                 '--analysis', str(root / 'analysis.json'), '--field', '정리', '--out', str(self.path)],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['accepted'], 1)
        self.assertIn('왜 안 될까요?', self.path.with_suffix('.md').read_text())

    def test_expanded_references_preserve_evidence_and_metric_types(self):
        rows = research_references()
        self.assertEqual(len(rows), 28)
        captions = [r for r in rows if r['source_kind'] == 'instagram_caption']
        self.assertEqual(len(captions), 8)
        for r in rows:
            self.assertEqual(r['use_scope'], 'structure_only')
            self.assertFalse(r['audio_verified'])
            if r['metric']['kind'] != 'views':
                self.assertIsNone(r['views'])
        observations = json.loads(Path(__file__).with_name('hook-research').joinpath(
            '2026-10-28-instagram-observations.json').read_text())
        by_code = {r['code']: r for r in observations if r.get('status') == 'observed'}
        for r in captions:
            code = r['id'].split('ig-caption-', 1)[1]
            self.assertEqual(hashlib.sha256(r['opening'].encode()).hexdigest(), by_code[code]['caption_excerpt_sha256'])

    def test_general_context_includes_multiple_media_and_languages(self):
        value = context(path=self.path)
        self.assertLessEqual(len(value['references']), 16)
        kinds = {r['source_kind'] for r in value['references']}
        self.assertTrue({'published_transcript', 'instagram_caption', 'web_template', 'reported_reel_opening'} <= kinds)
        self.assertTrue({'ko', 'en'} <= {r.get('language', 'en') for r in value['references']})
        # Related current originals retain precedence over every expanded source.
        preferred = context(['정리'], self.records, self.path)
        self.assertEqual(preferred['preferred_ids'], [self.records[0]['id']])

    def test_written_source_cannot_be_marked_as_spoken_audio(self):
        value = context(['AI'], path=self.path)
        row = next(r for r in value['references'] if r['id'] in value['preferred_ids']
                   and r['source_kind'] == 'instagram_caption')
        draft = draft_for(value)
        draft['analysis']['hook_selection'].update(reference_id=row['id'], source_kind='published_transcript')
        with self.assertRaisesRegex(ValueError, '확인된 음성'):
            validate_selection(draft, value)
        draft['analysis']['hook_selection']['source_kind'] = 'instagram_caption'
        validate_selection(draft, value)

    def test_bad_expanded_evidence_does_not_load_silently(self):
        source = research_references()[0]
        for change in [{'views': 1000}, {'audio_verified': True}, {'opening_source': 'http://unsafe.example'}]:
            row = copy.deepcopy(source); row.update(change)
            path = self.path.parent / 'research.json'
            path.write_text(json.dumps({'version': 1, 'references': [row]}, ensure_ascii=False))
            with self.assertRaises(ValueError): research_references(path)


if __name__ == '__main__':
    unittest.main()
