import socket
import ssl
import subprocess
import unittest
from unittest.mock import Mock, patch

from https_transport import Connection, Handler, connect
from keychain_store import store_notion_token
from browser import ChromeTab
from graph_capture import query_groups


class TransportTests(unittest.TestCase):
    def test_naver_group_labels_preserved_and_search_spaces_removed(self):
        self.assertEqual(query_groups(['다용도실 정리', '수납']),
                         '다용도실 정리__SZLIG__다용도실정리__OUML__수납__SZLIG__수납')
    def test_naver_english_terms_lowercased_without_changing_labels(self):
        self.assertEqual(query_groups(['PDRN', 'Vitamin D', '약국 크림']),
                         'PDRN__SZLIG__pdrn__OUML__Vitamin D__SZLIG__vitamind__OUML__약국 크림__SZLIG__약국크림')
    def test_ipv4_preferred_when_dns_lists_ipv6_first(self):
        rows = [(socket.AF_INET6, socket.SOCK_STREAM, 6, '', ('::1', 443, 0, 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))]
        connection = Mock()
        with patch('https_transport.socket.getaddrinfo', return_value=rows), \
             patch('https_transport.socket.socket', return_value=connection) as factory:
            self.assertIs(connect(('example.org', 443)), connection)
        factory.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM, 6)
        connection.connect.assert_called_once_with(('127.0.0.1', 443))
        self.assertEqual(connection.settimeout.call_args_list[-1].args, (60,))

    def test_failed_socket_closed_and_ipv6_fallback_available(self):
        rows = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443)),
                (socket.AF_INET6, socket.SOCK_STREAM, 6, '', ('::1', 443, 0, 0))]
        failed, working = Mock(), Mock()
        failed.connect.side_effect = OSError('unreachable')
        with patch('https_transport.socket.getaddrinfo', return_value=rows), \
             patch('https_transport.socket.socket', side_effect=[failed, working]):
            self.assertIs(connect(('example.org', 443)), working)
        failed.close.assert_called_once()
        working.connect.assert_called_once_with(('::1', 443, 0, 0))

    def test_tls_verification_retained(self):
        context = ssl.create_default_context()
        handler = Handler(context=context)
        connection = Connection('example.org', context=context)
        self.assertIs(handler._context, context)
        self.assertIs(connection._context, context)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_invalid_token_rejected_before_keychain_access(self):
        for value in ('', 'invalid', 'ntn_' + 'x' * 30 + '\n'):
            with self.assertRaises(ValueError):
                store_notion_token(value)

    def test_selected_tab_still_requires_original_host(self):
        with patch.object(ChromeTab, 'preferred_tabs', {'instagram.com': 123}), \
             patch('browser.subprocess.run', return_value=Mock(returncode=0, stdout='123\n"ok"')) as run:
            ChromeTab('instagram.com').execute('document.title')
        script = run.call_args.args[0][-1]
        self.assertIn('(id of t as text) is "123" and', script)
        self.assertIn('https://www.instagram.com/', script)

    def test_browser_timeout_hides_executed_command(self):
        with patch('browser.subprocess.run', side_effect=subprocess.TimeoutExpired(['osascript', 'private command'], 30)):
            with self.assertRaisesRegex(RuntimeError, 'Chrome 제어 응답 시간 초과') as caught:
                ChromeTab('instagram.com').execute('private command')
        self.assertNotIn('private command', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
