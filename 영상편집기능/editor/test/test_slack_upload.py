"""HTTP response mocks only: never resolve credentials or contact Slack."""
import contextlib
from email.message import Message
import hashlib
import io
import json
from urllib.parse import parse_qsl
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from urllib.error import HTTPError, URLError

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import slack_upload as upload

TOKEN = 'mock-slack-token-not-a-credential'
CHANNEL = 'C12345678'
THREAD = '1793200000.000001'


class Response:
    status = 200
    def __init__(self, body, scopes=None):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = Message()
        if scopes is not None:
            self.headers['X-OAuth-Scopes'] = scopes
    def read(self, size): return self.body[:size]
    def __enter__(self): return self
    def __exit__(self, *args): return False


def auth(scopes='chat:write, files:write'):
    return Response({'ok': True, 'team_id': 'T12345678'}, scopes)


def success():
    return [auth(), Response({'ok': True, 'file_id': 'F12345678',
                             'upload_url': 'https://files.slack.com/upload/v1/signed-test'}),
            Response(b'OK - 7'), Response({'ok': True, 'files': [{'id': 'F12345678'}]})]


class HTTPMock:
    def __init__(self, responses): self.responses, self.requests = list(responses), []
    def open(self, req, timeout):
        data = req.data if isinstance(req.data, bytes) else b''.join(req.data)
        self.requests.append({'url': req.full_url, 'method': req.method,
                              'headers': dict(req.header_items()), 'data': data})
        if not self.responses: raise AssertionError('Unexpected HTTP call')
        response = self.responses.pop(0)
        if isinstance(response, Exception): raise response
        return response


class UploadTests(unittest.TestCase):
    def test_video_files_use_the_same_verified_bot_as_thread_feedback(self):
        bot = {'ok': True, 'team_id': 'T0C69EYP7EK', 'user_id': 'U0C6UNG4ZUL', 'bot_id': 'B0C6KNXSD61'}
        for wrong in ({'user_id': 'U0123456789'}, {'bot_id': None}):
            http = HTTPMock([Response({**bot, **wrong}, 'files:write')])
            with self.subTest(wrong=wrong), self.assertRaises(upload.UploadError) as caught:
                upload.upload(self.file, 'C0CDRTGJU1K', THREAD, client=upload.Client(TOKEN, http), deliveries=self.store)
            self.assertEqual(caught.exception.code, 'WRONG_VIDEO_SENDER')
            self.assertEqual(len(http.requests), 1)
            self.assertFalse(self.store.exists())
        responses = success()
        responses[0] = Response(bot, 'files:write')
        result = upload.upload(self.file, 'C0CDRTGJU1K', THREAD,
                               client=upload.Client(TOKEN, HTTPMock(responses)), deliveries=self.store)
        self.assertEqual(result['status'], 'uploaded')

    def test_expected_cloud_output_hash_blocks_before_upload(self):
        mock = HTTPMock([auth()])
        client = upload.Client(TOKEN, mock)
        with self.assertRaises(upload.UploadError) as caught:
            upload.upload(self.file, CHANNEL, THREAD, client=client, deliveries=self.store,
                          expected_sha256='0'*64)
        self.assertEqual(caught.exception.code, 'OUTPUT_SHA_MISMATCH')
        self.assertEqual(len(mock.requests), 1)  # auth only, no file upload/share

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.file = self.root / '완성본.mp4'
        self.file.write_bytes(b'mp4test')
        self.store = self.root / 'deliveries'
    def run_upload(self, responses, **kwargs):
        http = HTTPMock(responses)
        result = upload.upload(self.file, CHANNEL, THREAD, client=upload.Client(TOKEN, http),
                               deliveries=self.store, **kwargs)
        return result, http
    def test_success_sequence_thread_and_credentials(self):
        result, http = self.run_upload(success(), initial_comment='완성본입니다.')
        self.assertEqual(result['status'], 'uploaded')
        self.assertEqual(result['sha256'], hashlib.sha256(b'mp4test').hexdigest())
        self.assertEqual([r['url'].split('/')[-1] for r in http.requests],
                         ['auth.test', 'files.getUploadURLExternal', 'signed-test', 'files.completeUploadExternal'])
        self.assertTrue(all(r['method'] == 'POST' for r in http.requests))
        form = lambda data: dict(parse_qsl(data.decode()))
        # Slack rejects JSON bodies for files.getUploadURLExternal; form encoding is required.
        self.assertEqual(form(http.requests[1]['data']), {'filename': '완성본.mp4', 'length': '7'})
        self.assertEqual(http.requests[2]['data'], b'mp4test')
        self.assertNotIn('Authorization', http.requests[2]['headers'])
        self.assertEqual(http.requests[2]['headers']['Content-length'], '7')
        complete = form(http.requests[3]['data'])
        self.assertEqual(len(json.loads(complete['files'])), 1)
        self.assertEqual(complete['channel_id'], CHANNEL)
        self.assertEqual(complete['thread_ts'], THREAD)
        self.assertEqual(complete['initial_comment'], '완성본입니다.')
        self.assertNotIn(TOKEN, json.dumps(result))
        with sqlite3.connect(self.store / 'deliveries.sqlite3') as db:
            row = db.execute('SELECT state,file_id FROM deliveries').fetchone()
        self.assertEqual(row, ('sent', 'F12345678'))
    def test_missing_permission_exit_3_only_auth_called(self):
        http = HTTPMock([auth('chat:write,channels:history,channels:read')])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = upload.main([str(self.file), '--channel', CHANNEL, '--thread-ts', THREAD],
                               client=upload.Client(TOKEN, http))
        self.assertEqual(code, 3)
        self.assertIn(upload.MISSING_SCOPE, output.getvalue())
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertEqual(len(http.requests), 1)
    def test_auth_only_never_uploads_even_if_scope_was_added(self):
        http = HTTPMock([auth()]); output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = upload.main(['--auth-only'], client=upload.Client(TOKEN, http))
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(output.getvalue())['upload_attempted'])
        self.assertEqual(len(http.requests), 1)
    def test_duplicate_sha_thread_sends_no_second_upload(self):
        first, _ = self.run_upload(success())
        renamed = self.root / 'renamed.mp4'; renamed.write_bytes(self.file.read_bytes())
        http = HTTPMock([auth()])
        second = upload.upload(renamed, CHANNEL, THREAD, client=upload.Client(TOKEN, http), deliveries=self.store)
        self.assertEqual(second['status'], 'duplicate')
        self.assertEqual(first['delivery_key'], second['delivery_key'])
        self.assertEqual(len(http.requests), 1)
    def test_different_thread_is_a_distinct_delivery(self):
        first, _ = self.run_upload(success())
        second = upload.upload(self.file, CHANNEL, '1793200000.000002',
                               client=upload.Client(TOKEN, HTTPMock(success())), deliveries=self.store)
        self.assertEqual(second['status'], 'uploaded')
        self.assertNotEqual(first['delivery_key'], second['delivery_key'])
    def test_oversize_before_auth_and_missing_file(self):
        with self.file.open('wb') as file: file.truncate(upload.MAX_BYTES + 1)
        http = HTTPMock([])
        with self.assertRaises(upload.UploadError) as error:
            upload.upload(self.file, CHANNEL, THREAD, client=upload.Client(TOKEN, http), deliveries=self.store)
        self.assertEqual(error.exception.code, 'FILE_TOO_LARGE')
        self.file.unlink()
        with self.assertRaises(upload.UploadError) as error:
            upload.upload(self.file, CHANNEL, THREAD, client=upload.Client(TOKEN, http), deliveries=self.store)
        self.assertEqual(error.exception.code, 'FILE_MISSING')
        self.assertEqual(http.requests, [])
    def test_api_error_is_recorded_and_not_retried(self):
        http = HTTPMock([auth(), Response({'ok': False, 'error': 'channel_not_found'})])
        with self.assertRaises(upload.UploadError) as error:
            upload.upload(self.file, CHANNEL, THREAD, client=upload.Client(TOKEN, http), deliveries=self.store)
        self.assertEqual(error.exception.code, 'API_ERROR')
        with self.assertRaises(upload.UploadError) as error: self.run_upload([auth()])
        self.assertEqual(error.exception.code, 'DELIVERY_UNCERTAIN')
        self.assertEqual(len(http.requests), 2)
    def test_completion_timeout_blocks_replay(self):
        responses = success(); responses[-1] = URLError('sensitive response ' + TOKEN)
        with self.assertRaises(upload.UploadError) as error: self.run_upload(responses)
        self.assertEqual(error.exception.code, 'NETWORK_UNKNOWN')
        self.assertNotIn(TOKEN, str(error.exception))
        with self.assertRaises(upload.UploadError) as error: self.run_upload([auth()])
        self.assertEqual(error.exception.code, 'DELIVERY_UNCERTAIN')
    def test_http_failure_contains_no_token_or_raw_response(self):
        http = HTTPMock([HTTPError('https://slack.com', 500, TOKEN, {}, None)])
        output = io.StringIO()
        with contextlib.redirect_stdout(output): code = upload.main(['--auth-only'], client=upload.Client(TOKEN, http))
        self.assertEqual(code, 1)
        self.assertNotIn(TOKEN, output.getvalue())
    def test_untrusted_upload_url_rejected_before_bytes(self):
        responses = success(); responses[1] = Response({'ok': True, 'file_id': 'F12345678', 'upload_url': 'http://127.0.0.1/private'})
        http = HTTPMock(responses)
        with self.assertRaises(upload.UploadError) as error:
            upload.upload(self.file, CHANNEL, THREAD, client=upload.Client(TOKEN, http), deliveries=self.store)
        self.assertEqual(error.exception.code, 'INVALID_UPLOAD_URL')
        self.assertEqual(len(http.requests), 2)
    def test_invalid_destination_never_calls_http(self):
        http = HTTPMock([])
        with self.assertRaises(upload.UploadError):
            upload.upload(self.file, 'wrong', THREAD, client=upload.Client(TOKEN, http), deliveries=self.store)
        self.assertEqual(http.requests, [])


if __name__ == '__main__': unittest.main()
