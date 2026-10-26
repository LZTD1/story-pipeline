import contextlib
import io
import unittest
import urllib.error
from unittest.mock import patch

from app import anthropic_text, UpstreamError, _post


class ModelResponseTests(unittest.TestCase):
    def test_gateway_timeout_explains_external_limit(self):
        error = urllib.error.HTTPError('https://provider/messages', 504, 'timeout', {},
            io.BytesIO(b'{"error":{"code":"edge_upstream_timeout"},"request_id":"test-id"}'))
        with patch('urllib.request.urlopen', side_effect=error), self.assertRaises(UpstreamError) as result:
            _post('https://provider/messages', {}, {}, timeout=1440)
        self.assertEqual(result.exception.status, 504)
        self.assertIn('test-id', str(result.exception))
        self.assertIn('внешний таймаут', str(result.exception))

    def test_thinking_and_final_text(self):
        self.assertEqual(anthropic_text({'content': [
            {'type': 'thinking', 'thinking': 'internal', 'signature': 'signature'},
            {'type': 'text', 'text': '<html>'},
            {'type': 'text', 'text': '</html>'},
        ], 'stop_reason': 'end_turn'}, 'claude', 16000), '<html></html>')

    def test_thinking_only_diagnostic_excludes_private_content(self):
        log = io.StringIO()
        with contextlib.redirect_stdout(log), self.assertRaises(UpstreamError) as error:
            anthropic_text({'content': [{'type': 'thinking', 'thinking': 'INTERNAL',
                                         'signature': 'SIGNATURE'}],
                            'stop_reason': 'end_turn', 'usage': {'output_tokens': 123}},
                           'claude', 16000)
        self.assertIn('без готового текста', str(error.exception))
        self.assertIn('output_tokens', log.getvalue())
        for secret in ('INTERNAL', 'SIGNATURE'):
            self.assertNotIn(secret, log.getvalue() + str(error.exception))

    def test_token_limit_rejects_partial_output(self):
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(UpstreamError) as error:
            anthropic_text({'content': [{'type': 'text', 'text': '<html>partial'}],
                            'stop_reason': 'max_tokens'}, 'claude', 16000)
        self.assertIn('лимита токенов', str(error.exception))

    def test_whitespace_is_not_final_text(self):
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(UpstreamError):
            anthropic_text({'content': [{'type': 'text', 'text': '  '}]}, 'claude', 16000)
