import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from final_handoff import (FOLDER, FIELDS, cell_text, choose_client, digest, document_plan,
                           find_script_table, freeze_source, next_folder, plan_handoff,
                           production_references, verify_script_document)


def folder(ident, title, parent):
    return {'id': ident, 'title': title, 'mime_type': FOLDER, 'parent_ids': [parent]}


def source():
    script = dict(zip(FIELDS, ['제목😀', ' 첫 질문!\n', '본문\n\n  끝  \n', '본문 확인하고 공유해주세요!']))
    value = {'page_id': 'page', 'client': '이용혁', 'topic': '염증', 'script': script}
    return {**value, 'source_sha256': digest(value)}


def document(script=None):
    script = script or dict(zip(FIELDS, ['과거 제목', '이전 후킹', '옛 문장😀\n', '예전 CTA']))
    rows, index = [], 10
    for key, value in [('항목', '내용'), *script.items()]:
        cells = []
        for text in [key, value, '장면' if key == '항목' else '옛 촬영 지시']:
            start = index + 1
            end = start + len(text.encode('utf-16-le')) // 2 + 1
            cells.append({'startIndex': index, 'endIndex': end, 'content': [
                {'startIndex': start, 'endIndex': end, 'paragraph': {'elements': [
                    {'startIndex': start, 'endIndex': end, 'textRun': {'content': text + '\n'}}]}}]})
            index = end
        rows.append({'tableCells': cells})
        index += 1
    return {'documentId': 'copy', 'revisionId': 'revision-1', 'tabs': [{'tabId': 'tab', 'body': {
        'content': [{'table': {'tableRows': rows}}]}}]}


class FinalHandoffTests(unittest.TestCase):
    def setUp(self):
        self.s = source()
        self.auth = {'intent': 'apply_final_to_drive', 'explicit_action': True, 'source': 'slack_participant',
                     'page_id': 'page', 'source_sha256': self.s['source_sha256'], 'sender_id': 'U1',
                     'channel_id': 'C1', 'thread_ts': '1.1', 'message_ts': '2.2'}
        self.inv = {'complete': True, 'root': folder('root', '00숏폼', ''), 'folders': [
            folder('branch', '01클라이언트', 'root'), folder('wrong-branch', '98기타', 'root'),
            folder('shared', '05_약사대표님들_최영수이용혁최태영', 'branch'),
            folder('client', '22이용혁대표님_약사', 'branch'), folder('outside', '이용혁', 'wrong-branch')]}
        self.listing = {'parent_id': 'client', 'complete': True, 'items': [
            folder('ep1', '01_전편', 'client'), folder('ep4', '04_최근', 'client')]}
        self.copy_receipt = {'copy_verified': True, 'template_id': 'original', 'document_id': 'copy'}

    def test_freeze_preserves_whitespace_typo_and_trailing_breaks(self):
        rows = ''.join('<tr><td>' + k + '</td><td>\n' + v.replace('\n', '<br />') + '\n</td></tr>'
                       for k, v in self.s['script'].items())
        page = {'id': 'page', 'properties': {'클라이언트': '이용혁', '콘텐츠': '염증'},
                'body': '<toggle heading="h2">\n최종 (A+B+C)\n\n<table><tr><td>항목</td><td>내용</td></tr>' + rows + '</table>\n</toggle>'}
        self.assertEqual(freeze_source(page), self.s)

    def test_handoff_resolves_actual_client_and_next_folder(self):
        p = plan_handoff(self.s, self.auth, self.inv, self.listing, [])
        self.assertEqual((p['client_folder_id'], p['folder_name']), ('client', '05_염증'))
        self.assertEqual(p['script'], self.s['script'])
        self.assertIn('copy_used_document', p['steps'])

    def test_explicit_heading_selects_one_final_without_touching_its_text(self):
        rows = ''.join('<tr><td>' + k + '</td><td>\n' + v.replace('\n', '<br />') + '\n</td></tr>'
                       for k, v in self.s['script'].items())
        def section(title, content):
            return ('<toggle heading="h2">\n' + title + '\n\n<table>'
                    '<tr><td>항목</td><td>내용</td></tr>' + content + '</table>\n</toggle>')
        page = {'id': 'page', 'properties': {'클라이언트': '이용혁', '콘텐츠': '염증'},
                'body': section('최종 1 · 남자', rows) + '\n' +
                        section('최종 2 · 여자', rows.replace('제목😀', '다른 제목'))}
        self.assertEqual(freeze_source(page, '## 최종 1 · 남자'), self.s)
        with self.assertRaises(ValueError):
            freeze_source(page)
        with self.assertRaises(ValueError):
            freeze_source(page, '## 없는 최종')

    def test_hypothetical_bot_or_other_page_cannot_authorize(self):
        for patch in [{'explicit_action': False}, {'intent': 'develop_workflow'}, {'source': 'bot'},
                      {'page_id': 'other'}, {'thread_ts': ''}, {'source_sha256': 'old'}]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                plan_handoff(self.s, {**self.auth, **patch}, self.inv, self.listing, [])

    def test_source_changed_after_freeze_is_rejected(self):
        self.s['script']['본문'] += '수정'
        with self.assertRaisesRegex(ValueError, '해시'):
            plan_handoff(self.s, self.auth, self.inv, self.listing, [])

    def test_incomplete_or_ambiguous_customer_search_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '불완전'):
            choose_client({**self.inv, 'complete': False}, '이용혁')
        self.inv['folders'].append(folder('duplicate', '23이용혁대표님', 'branch'))
        with self.assertRaisesRegex(ValueError, '여러 개'):
            choose_client(self.inv, '이용혁')

    def test_outside_root_and_shared_names_never_count(self):
        self.inv['folders'] = [x for x in self.inv['folders'] if x['id'] != 'client']
        with self.assertRaises(ValueError):
            choose_client(self.inv, '이용혁')

    def test_numbering_uses_folders_not_files_and_preserves_prefix(self):
        self.listing['items'].append({'id': 'file', 'title': '99대본', 'mime_type': 'application/vnd.google-apps.document'})
        self.assertEqual(next_folder(self.listing, '새 주제'), '05_새 주제')
        self.listing['items'] = [folder('one', '릴스009_지난편', 'client')]
        self.assertEqual(next_folder(self.listing, '새 주제'), '릴스010_새 주제')

    def test_verified_client_identity_retains_exact_matching(self):
        self.inv['folders'][3]['title'] = '22이용혁대표님_약사'
        with self.assertRaises(ValueError):
            choose_client(self.inv, '용혁')
        self.inv['client_identities'] = [{'client': '용혁', 'name': '이용혁',
            'verified': True, 'evidence': ['same-client prior script and observed Drive parent']}]
        self.assertEqual(choose_client(self.inv, '용혁')['id'], 'client')
        self.inv['client_identities'][0]['verified'] = False
        with self.assertRaises(ValueError):
            choose_client(self.inv, '용혁')

    def test_unseparated_episode_name_keeps_no_separator(self):
        self.listing['items'] = [folder('one', '03다이어트 식재료', 'client')]
        self.assertEqual(next_folder(self.listing, '햄버거'), '04햄버거')

    def test_mixed_duplicate_empty_or_partial_numbering_fails(self):
        for items in [[], [folder('a', '01a', 'client'), folder('b', '릴스35_다른편', 'client')],
                      [folder('a', '01a', 'client'), folder('b', '01b', 'client')]]:
            with self.subTest(items=items), self.assertRaises(ValueError):
                next_folder({**self.listing, 'items': items}, '주제')
        with self.assertRaises(ValueError):
            next_folder({**self.listing, 'complete': False}, '주제')

    def test_confirmed_scheme_selects_only_that_family(self):
        self.listing['items'].append(folder('reel35', '릴스35_새 방식', 'client'))
        self.assertEqual(next_folder(self.listing, '염증', scheme='릴스'), '릴스36_염증')

    def test_other_customer_listing_and_existing_marker_block_duplicate(self):
        with self.assertRaises(ValueError):
            plan_handoff(self.s, self.auth, self.inv, {**self.listing, 'parent_id': 'other'}, [])
        self.listing['items'][0]['description'] = '03reels-final:page'
        with self.assertRaisesRegex(ValueError, '이미 생성'):
            plan_handoff(self.s, self.auth, self.inv, self.listing, [])

    def test_resume_verifies_existing_artifacts_instead_of_creating(self):
        receipt = {'marker': '03reels-final:page', 'client_folder_id': 'client',
                   'source_sha256': self.s['source_sha256'], 'folder_id': 'folder', 'document_id': 'copy'}
        self.listing['items'].append(folder('folder', '05_염증', 'client'))
        self.assertEqual(plan_handoff(self.s, self.auth, self.inv, self.listing, [], receipt)['mode'], 'verify_existing')
        self.assertEqual(plan_handoff(self.s, self.auth, self.inv, self.listing, [], {**receipt, 'document_id': ''})['mode'], 'copy_in_existing_folder')
        with self.assertRaises(ValueError):
            plan_handoff(self.s, self.auth, self.inv, self.listing, [], {**receipt, 'folder_id': 'moved-away'})
        with self.assertRaises(ValueError):
            plan_handoff(self.s, self.auth, self.inv, self.listing, [], {**receipt, 'source_sha256': 'old'})

    def test_only_required_production_references_survive(self):
        refs = [{'url': 'https://example.com/research', 'purposes': ['information']},
                {'url': 'https://example.com/video', 'purposes': ['layout'], 'reason': '같은 3분할 구도'}]
        self.assertEqual(production_references(refs + [refs[-1]]), [refs[-1]])
        with self.assertRaises(ValueError):
            production_references([{'url': 'https://example.com', 'purposes': ['filming']}])

    def test_document_edits_are_guarded_descending_and_literal(self):
        doc = document(); untouched = copy.deepcopy(doc)
        p = document_plan(doc, self.s, self.copy_receipt, self.s)
        self.assertEqual(doc, untouched)
        self.assertEqual(p['write_control'], {'requiredRevisionId': 'revision-1'})
        positions = [r.get('deleteContentRange', {}).get('range', {}).get('startIndex',
                    r.get('insertText', {}).get('location', {}).get('index')) for r in p['requests']]
        self.assertEqual(positions, sorted(positions, reverse=True))
        self.assertEqual({r['insertText']['text'] for r in p['requests'] if 'insertText' in r}, set(self.s['script'].values()))
        self.assertTrue(all(r['insertText']['location']['tabId'] == 'tab' for r in p['requests'] if 'insertText' in r))

    def test_original_document_stale_revision_and_unverified_copy_are_blocked(self):
        for change in [{'template_id': 'copy'}, {'copy_verified': False}, {'document_id': 'elsewhere'}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                document_plan(document(), self.s, {**self.copy_receipt, **change}, self.s)
        doc = document(); doc.pop('revisionId')
        with self.assertRaisesRegex(ValueError, 'revisionId'):
            document_plan(doc, self.s, self.copy_receipt, self.s)

    def test_readback_detects_even_one_lost_trailing_newline(self):
        doc = document(self.s['script'])
        self.assertTrue(verify_script_document(doc, self.s)['verified'])
        changed = dict(self.s['script']); changed['본문'] = changed['본문'].rstrip('\n')
        self.assertFalse(verify_script_document(document(changed), self.s)['verified'])

    def test_duplicate_tabs_wrong_headers_and_rich_controls_are_blocked(self):
        doc = document(); doc['tabs'].append(copy.deepcopy(doc['tabs'][0]))
        with self.assertRaisesRegex(ValueError, '중복'):
            document_plan(doc, self.s, self.copy_receipt, self.s)
        doc = document(); doc['tabs'][0]['body']['content'][0]['table']['tableRows'][0]['tableCells'][1]['content'][0]['paragraph']['elements'][0]['textRun']['content'] = '장면\n'
        with self.assertRaises(ValueError):
            document_plan(doc, self.s, self.copy_receipt, self.s)
        with self.assertRaisesRegex(ValueError, '이미지'):
            cell_text({'content': [{'paragraph': {'elements': [{'inlineObjectElement': {}}]}}]})

    def test_utf16_mismatch_is_rejected(self):
        doc = document(); doc['tabs'][0]['body']['content'][0]['table']['tableRows'][3]['tableCells'][1]['content'][0]['endIndex'] -= 1
        with self.assertRaisesRegex(ValueError, 'UTF-16'):
            document_plan(doc, self.s, self.copy_receipt, self.s)

    def test_new_notion_revision_after_copy_blocks_document_edit(self):
        latest = copy.deepcopy(self.s); latest['script']['본문'] += ' 새 수정'
        latest['source_sha256'] = digest({k: latest[k] for k in ('page_id', 'client', 'topic', 'script')})
        with self.assertRaisesRegex(ValueError, 'Notion 최종 원고가 변경'):
            document_plan(document(), self.s, self.copy_receipt, latest)

    def test_cli_never_overwrites_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp); inp = path/'input.json'; out = path/'output.json'
            inp.write_text(json.dumps({'document': document(self.s['script']), 'source': self.s}))
            cmd = [sys.executable, str(Path(__file__).with_name('final_handoff.py')), 'verify', '--input', str(inp), '--out', str(out)]
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            saved = out.read_text()
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual(out.read_text(), saved)


if __name__ == '__main__':
    unittest.main()
