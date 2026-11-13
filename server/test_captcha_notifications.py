"""Own-server captcha pages, safe Telegram delivery, settings, and browser handoff lifecycle."""
import http.client
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest.mock import Mock, patch
from http.server import ThreadingHTTPServer

import app
import auth
import captcha_service as service
import publish_agent as agent
import server_browser
from test_publish_agent import BROWSER

TOKEN = '123456789:' + 'a' * 35
SETTINGS = {'telegramBotToken': TOKEN, 'telegramUserId': '123456789', 'captchaPublicUrl': 'http://example.test:8760'}


class NotificationTests(unittest.TestCase):
    def test_settings_validation_and_secret_safe_errors(self):
        data = dict(SETTINGS, captchaPublicUrl=' https://example.test/ ')
        service.validate(data)
        self.assertEqual(data['captchaPublicUrl'], 'https://example.test')
        for field, value in [('telegramBotToken', 'bad'), ('telegramUserId', '@username'),
                             ('captchaPublicUrl', 'https://user:secret@example.test'),
                             ('captchaPublicUrl', 'https://example.test/path'), ('captchaPublicUrl', 'https://[bad')]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                service.validate({field: value})

    def test_telegram_payload_contains_own_server_link_and_one_send(self):
        response = Mock()
        response.read.return_value = b'{"ok":true}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        link = SETTINGS['captchaPublicUrl'] + '/captcha/' + 'a' * 64
        with patch.object(service.urllib.request, 'urlopen', return_value=response) as send:
            service.send(SETTINGS, 'Нужно пройти каптчу\n' + link, link)
        send.assert_called_once()
        body = json.loads(send.call_args.args[0].data)
        self.assertEqual(body['chat_id'], SETTINGS['telegramUserId'])
        self.assertEqual(body['reply_markup']['inline_keyboard'][0][0]['url'], link)
        self.assertNotIn(TOKEN, json.dumps(body))

    def test_telegram_http_error_never_leaks_bot_token_and_is_not_retried(self):
        error = urllib.error.HTTPError(f'https://api.telegram.org/bot{TOKEN}/sendMessage', 401, 'Unauthorized', {}, None)
        with patch.object(service.urllib.request, 'urlopen', side_effect=error) as send:
            with self.assertRaises(ValueError) as failure:
                service.send(SETTINGS, 'test')
        self.assertNotIn(TOKEN, str(failure.exception))
        self.assertIn('401', str(failure.exception))
        send.assert_called_once()

    def test_waits_in_existing_browser_notifies_once_and_closes_link(self):
        ticket = Mock(token='a' * 64, expires=time.monotonic() + 30)
        ticket.process.poll.return_value = None
        run = Mock(platform='tiktok')
        run.browser.config = {'captchaCdp': 'http://127.0.0.1:9224'}
        run.browser.profile = 'tiktok2'
        run.find.side_effect = [True, True, False]
        with patch.object(service, '_settings', return_value=SETTINGS), patch.object(service, 'Ticket', return_value=ticket), \
                patch.object(service, 'send') as send:
            self.assertTrue(service.handle(run))
        send.assert_called_once()
        self.assertIn('/captcha/' + ticket.token, send.call_args.args[1])
        self.assertEqual(run.page.wait_for_timeout.call_count, 3)
        self.assertTrue(run.captcha_handoff_attempted)
        self.assertNotIn(ticket.token, service._tickets)
        ticket.close.assert_called_once()
        self.assertEqual(service.proxy(ticket.token, '/state')[0], 200)
        self.assertEqual(service.proxy(ticket.token, '/input', 'POST', b'{}')[0], 410)

    def test_cancel_revokes_link_and_never_keeps_helper_alive(self):
        ticket = Mock(token='b' * 64, expires=time.monotonic() + 30)
        ticket.process.poll.return_value = None
        run = Mock(platform='tiktok')
        run.browser.config = {'captchaCdp': 'http://127.0.0.1:9224'}
        run.check.side_effect = agent.Cancelled('stop')
        with patch.object(service, '_settings', return_value=SETTINGS), patch.object(service, 'Ticket', return_value=ticket), \
                patch.object(service, 'send'), self.assertRaises(agent.Cancelled):
            service.handle(run)
        self.assertNotIn(ticket.token, service._tickets)
        ticket.close.assert_called_once()

    def test_timeout_revokes_link_and_does_not_repeat_notification(self):
        ticket = Mock(token='c' * 64, expires=time.monotonic() - 1)
        run = Mock(platform='tiktok')
        run.browser.config = {'captchaCdp': 'http://127.0.0.1:9224'}
        with patch.object(service, '_settings', return_value=SETTINGS), patch.object(service, 'Ticket', return_value=ticket), \
                patch.object(service, 'send') as send, self.assertRaisesRegex(agent.Fail, '5 минут'):
            service.handle(run)
        send.assert_called_once()
        self.assertEqual(service.proxy(ticket.token, '/state')[0], 410)
        ticket.close.assert_called_once()

    def test_server_browser_only_opens_loopback_cdp_when_configured(self):
        with patch.object(server_browser, 'display', return_value=None), patch.object(service, 'enabled', return_value=True):
            cfg = server_browser.config({'chrome': '/fake/chrome'})
        self.assertTrue(cfg['captchaCdp'].startswith('http://127.0.0.1:'))
        self.assertIn('--remote-debugging-address=127.0.0.1', cfg['browserArgs'])
        self.assertIs(cfg['captchaHandler'], service.handle)


class HttpTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings_path = Path(tmp.name) / 'settings.json'
        self.settings_path.write_text(json.dumps(SETTINGS))
        for item in (patch.dict(os.environ, {'MYPWD': 'test-password'}),
                     patch.object(app, 'SETTINGS_PATH', self.settings_path), patch.object(app, '_settings_cache', {})):
            item.start(); self.addCleanup(item.stop)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.origin = f'http://127.0.0.1:{self.server.server_address[1]}'
        self.cookie = {'Cookie': f'{auth.SESSION_COOKIE}={auth.make_token()}'}

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=20)
        conn.request(method, path, body=json.dumps(body).encode() if body is not None else None,
                     headers={'Content-Type': 'application/json', **(headers or {})})
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def test_settings_hide_token_and_blank_does_not_erase_it(self):
        response, body = self.request('GET', '/api/settings', headers=self.cookie)
        self.assertEqual(response.status, 200)
        self.assertNotIn(TOKEN.encode(), body)
        self.assertTrue(json.loads(body)['telegramTokenSet'])
        response, body = self.request('POST', '/api/settings', {'telegramBotToken': '', 'telegramUserId': '42'}, self.cookie)
        self.assertEqual(response.status, 200)
        self.assertNotIn(TOKEN.encode(), body)
        saved = json.loads(self.settings_path.read_text())
        self.assertEqual(saved['telegramBotToken'], TOKEN)
        self.assertEqual(saved['telegramUserId'], '42')
        if os.name == 'posix':
            self.assertEqual(self.settings_path.stat().st_mode & 0o777, 0o600)

    def test_invalid_config_is_not_saved_and_test_send_requires_login(self):
        response, _ = self.request('POST', '/api/settings', {'telegramUserId': '@bad'}, self.cookie)
        self.assertEqual(response.status, 400)
        self.assertEqual(json.loads(self.settings_path.read_text()), SETTINGS)
        with patch.object(service, 'send') as send:
            self.assertEqual(self.request('POST', '/api/settings/telegram/test', {})[0].status, 401)
            self.assertEqual(self.request('POST', '/api/settings/telegram/test', {}, self.cookie)[0].status, 200)
        send.assert_called_once()

    @unittest.skipUnless(shutil.which('node'), 'Node.js is required')
    def test_real_helper_page_is_public_only_at_live_ticket_and_stream_is_unavailable(self):
        ticket = service.Ticket('http://127.0.0.1:1', self.origin)
        self.addCleanup(ticket.close)
        with service._lock:
            service._tickets[ticket.token] = ticket
        self.addCleanup(lambda: service._tickets.pop(ticket.token, None))
        path = '/captcha/' + ticket.token
        response, body = self.request('GET', path)
        self.assertEqual(response.status, 200)
        self.assertIn('Проверка TikTok'.encode(), body)
        self.assertNotIn(TOKEN.encode(), body)
        self.assertEqual(response.headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(self.request('GET', path + '/shot')[0].status, 404)
        self.assertEqual(self.request('POST', path + '/input', {})[0].status, 403)
        ticket.expires = time.monotonic() - 1
        self.assertEqual(self.request('GET', path)[0].status, 410)
        self.assertEqual(self.request('GET', '/api/settings')[0].status, 401)

    @unittest.skipUnless(BROWSER and shutil.which('node'), 'Chromium and Node.js are required')
    def test_full_guard_telegram_url_http_touch_and_continuation(self):
        """The real helper touches an existing browser; no Telegram request or real captcha is used."""
        pixel = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'
        page = '''<!doctype html><meta charset="utf-8"><style>
          body{margin:0}#track{width:348px;height:40px;position:relative;touch-action:none}
          #handle{position:absolute;touch-action:none}button{width:64px;height:40px}
          .images{position:relative;height:210px}img{position:absolute}</style>
          <div class="captcha-verify-container"><div class="images">
          <img alt="Captcha" src="PIXEL" style="height:210px;width:210px;clip-path:circle(50%);transform:rotate(0deg)">
          <img alt="Captcha" src="PIXEL" style="height:128px;width:128px;clip-path:circle(50%);transform:rotate(0deg)">
          </div><div id="track"><div id="handle"><button id="captcha_slide_button">→</button></div></div></div>
          <script>window.received=[];let start=0;const h=document.querySelector('#handle');
          h.addEventListener('touchstart',e=>{start=e.touches[0].clientX;received.push({type:'start',trusted:e.isTrusted})});
          h.addEventListener('touchmove',e=>received.push({type:'move',trusted:e.isTrusted,fraction:(e.touches[0].clientX-start)/284}));
          h.addEventListener('touchend',e=>{received.push({type:'end',trusted:e.isTrusted});document.querySelector('.captcha-verify-container').remove()});</script>'''.replace('PIXEL', pixel)
        notified = threading.Event()
        result = {}

        def notify(settings, text, link):
            result['path'] = urlsplit(link).path
            notified.set()

        def phone():
            try:
                if not notified.wait(10):
                    raise AssertionError('Notification was not sent')
                path = result['path']
                self.assertEqual(self.request('GET', path)[0].status, 200)
                response, body = self.request('GET', path + '/state')
                self.assertEqual(response.status, 200)
                state = json.loads(body)
                self.assertTrue(state['ready'])
                data = {'version': state['version'], 'phase': 'start', 'fraction': 0, 'y': 0}
                response, body = self.request('POST', path + '/input', data, {'Origin': self.origin})
                self.assertEqual(response.status, 200)
                data['dragId'] = json.loads(body)['dragId']
                data.update(phase='move', fraction=.15)
                self.assertEqual(self.request('POST', path + '/input', data, {'Origin': self.origin})[0].status, 200)
                data['phase'] = 'end'
                self.assertEqual(self.request('POST', path + '/input', data, {'Origin': self.origin})[0].status, 200)
            except Exception as error:
                result['error'] = error

        from urllib.parse import urlsplit
        port = service.free_port()
        cfg = {'browser': BROWSER, 'browserArgs': ['--no-sandbox', '--remote-debugging-address=127.0.0.1', f'--remote-debugging-port={port}'],
               'publishHeadless': True, 'unattended': True, 'profiles': str(self.settings_path.parent / 'profiles'),
               'captchaCdp': f'http://127.0.0.1:{port}', 'captchaHandler': service.handle}
        with agent.Browser('tiktok', cfg) as browser:
            browser.ctx.route('**/*', lambda route: route.fulfill(content_type='text/html', body=page))
            browser.page.goto('https://www.tiktok.com/foryou')
            thread = threading.Thread(target=phone, daemon=True)
            thread.start()
            settings = dict(SETTINGS, captchaPublicUrl=self.origin)
            with patch.object(service, '_settings', return_value=settings), patch.object(service, 'TIMEOUT', 15), \
                    patch.object(service, 'send', side_effect=notify) as send, patch.object(browser, 'capture_captcha'):
                run = agent.Run(browser, 'tiktok')
                run.guard()
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
            if result.get('error'):
                raise result['error']
            send.assert_called_once()
            events = browser.page.evaluate('received')
            self.assertEqual(events[0]['type'], 'start')
            self.assertEqual(events[-1]['type'], 'end')
            self.assertEqual(sum(e['type'] == 'end' for e in events), 1)
            self.assertTrue(any(e['type'] == 'move' for e in events))
            self.assertTrue(all(e['trusted'] for e in events))
            self.assertAlmostEqual(events[1]['fraction'], .15, places=5)
            self.assertEqual(self.request('GET', result['path'])[0].status, 410)
            self.assertFalse(json.loads(self.request('GET', result['path'] + '/state')[1])['active'])
