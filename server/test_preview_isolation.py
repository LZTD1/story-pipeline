import io
import unittest
from unittest.mock import Mock

import app


class PreviewIsolationTests(unittest.TestCase):
    def headers_for(self, path, content_type):
        handler = object.__new__(app.Handler)
        handler.path = path
        handler.command = 'GET'
        handler.wfile = io.BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.json_out(200, b'<html></html>', content_type)
        return dict(call.args for call in handler.send_header.call_args_list)

    def test_generated_html_is_sandboxed_even_when_opened_directly(self):
        for path in ('/api/stories/1/animations/1', '/api/stories/1/anim/jobs/job/preview'):
            with self.subTest(path=path):
                policy = self.headers_for(path, 'text/html; charset=utf-8')['Content-Security-Policy']
                self.assertIn('sandbox allow-scripts;', policy)
                self.assertNotIn('allow-same-origin', policy)
                self.assertIn("connect-src 'none'", policy)
                self.assertIn("form-action 'none'", policy)

    def test_trusted_pages_and_json_keep_normal_access(self):
        for path, content_type in (('/login', 'text/html; charset=utf-8'),
                                   ('/p/1/animation', 'text/html; charset=utf-8'),
                                   ('/api/stories/1', 'application/json')):
            with self.subTest(path=path):
                self.assertNotIn('Content-Security-Policy', self.headers_for(path, content_type))
