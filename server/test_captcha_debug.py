"""Диагностика капчи сохраняется до закрытия браузера, включая cross-origin iframe."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import publish_agent as agent
from test_publish_agent import BROWSER


class DebugStorageTests(unittest.TestCase):
    def test_metadata_urls_remove_credentials_query_values_and_fragment(self):
        value = agent.debug_url('https://user:password@example.com/verify?token=secret&lang=en#private')
        self.assertIn('https://example.com/verify?', value)
        self.assertIn('token=', value)
        for secret in ('password', 'secret', 'user:', '#private'):
            self.assertNotIn(secret, value)
        self.assertEqual(agent.debug_url('data:text/html,private'), 'data:')
        self.assertNotIn('secret', agent.debug_text('token=secret https://example.com/?token=secret'))

    def test_event_buffers_are_bounded_and_network_does_not_displace_actions(self):
        browser = agent.Browser('tiktok', {})
        browser.record('action', message='open comments')
        for i in range(500):
            browser.record('response', status=200, url=str(i))
        self.assertEqual(len(browser.network), 200)
        self.assertEqual(browser.events[0]['message'], 'open comments')
        for i in range(500):
            browser.record('console', text=str(i))
        self.assertEqual(len(browser.events), 200)

    def test_retention_limits_count_and_bytes_without_touching_other_debug_files(self):
        for limit, budget in ((2, 1000), (10, 15)):
            with self.subTest(limit=limit), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'tiktok-error.html').write_text('keep')
                unrelated = root / 'profile-backup'
                unrelated.mkdir()
                for index in range(4):
                    folder = root / f'tiktok-captcha-20261113T12000{index}-abcdef123456'
                    folder.mkdir()
                    (folder / 'report.json').write_text('0123456789')
                with patch.object(agent, 'CAPTCHA_DEBUG_KEEP', limit), patch.object(agent, 'CAPTCHA_DEBUG_BYTES', budget):
                    agent.Browser.prune_captcha_debug(root)
                remaining = list(root.glob('*-captcha-*'))
                self.assertEqual(len(remaining), 2 if limit == 2 else 1)
                self.assertTrue(any('120003' in p.name for p in remaining))
                self.assertTrue(unrelated.is_dir())
                self.assertEqual((root / 'tiktok-error.html').read_text(), 'keep')


PAGE = '''<!doctype html><title>Feed before verification</title>
<h1>TikTok test feed</h1><iframe src="http://challenge.test/verify?token=secret"></iframe>
<script>
console.warn('diagnostic console marker');
fetch('/blocked?token=secret'); fetch('/rate-limit?token=secret');
setTimeout(() => { throw Error('diagnostic JS error'); }, 0);
</script>'''
CHALLENGE = '''<!doctype html><title>Verification frame</title>
<div id="captcha-verify-container" style="width:220px;height:120px;background:#eef">
 <h2>Verify you are human</h2><span>Challenge marker</span>
 <img src="http://challenge.test/picture.svg"><input type="range" aria-label="Challenge slider">
</div>'''


def routes(context):
    def route(request):
        url = request.request.url
        if '/blocked' in url:
            request.abort('failed')
        elif '/rate-limit' in url:
            request.fulfill(status=429, body='rate limited')
        elif '/picture.svg' in url:
            request.fulfill(content_type='image/svg+xml', body='<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10" fill="red"/></svg>')
        else:
            request.fulfill(content_type='text/html', body=CHALLENGE if 'challenge.test' in url else PAGE)
    context.route('**/*', route)


@unittest.skipUnless(BROWSER, 'нужен Chromium')
class CaptchaBrowserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        here = patch.object(agent, 'HERE', self.tmp)
        here.start()
        self.addCleanup(here.stop)
        self.config = {'browser': BROWSER, 'browserArgs': ['--no-sandbox'], 'publishHeadless': True,
                       'unattended': True, 'profiles': str(self.tmp / 'profiles')}

    def folders(self):
        return list((self.tmp / 'publish-debug').glob('*-captcha-*'))

    def ready(self, browser):
        routes(browser.ctx)
        browser.page.goto('http://feed.test/foryou')
        browser.page.frame_locator('iframe').locator('#captcha-verify-container').wait_for()
        browser.page.wait_for_function("performance.getEntriesByType('resource').some(e => e.name.includes('rate-limit'))")

    def test_capture_contains_screenshot_html_mhtml_frames_and_prior_events(self):
        with agent.Browser('tiktok', self.config, 'tiktok2') as browser:
            self.ready(browser)
            reporter = Mock(path='/api/agent/warmup/' + 'a' * 24 + '/progress', cancelled=False)
            reporter.body.return_value = {'message': 'Opening comments', 'stats': {'videos': 3}}
            run = agent.Run(browser, 'tiktok', reporter)
            run.diagnostic_context = {'kind': 'warmup', 'id': 'a' * 24, 'rules': {'comment': 15}}
            run.say('About to open comments')
            with self.assertRaisesRegex(agent.Fail, 'проверку'):
                run.guard()
            folder, = self.folders()
            report = json.loads((folder / 'report.json').read_text())
            self.assertTrue(folder.name.startswith('tiktok2-captcha-'))
            self.assertEqual(report['operation']['id'], 'a' * 24)
            self.assertEqual(report['progress']['stats']['videos'], 3)
            self.assertEqual(report['task'], reporter.path)
            self.assertEqual(report['errors'], [])
            self.assertIn('Challenge marker', (folder / 'frame-1.html').read_text())
            self.assertIn('TikTok test feed', (folder / 'page.html').read_text())
            self.assertIn('multipart/related', (folder / 'page.mhtml').read_text())
            self.assertIn('Challenge marker', (folder / 'page.mhtml').read_text())
            for name in ('viewport.png', 'captcha.png'):
                self.assertTrue((folder / name).read_bytes().startswith(b'\x89PNG'))
            self.assertTrue(report['frames'][1]['page']['matches'])
            self.assertIn('Challenge marker', report['frames'][1]['page']['text'])
            kinds = {event['kind'] for event in report['events']}
            self.assertTrue({'console', 'pageerror', 'navigation', 'action', 'captcha'} <= kinds)
            self.assertTrue(any(e['status'] == 429 for e in report['network'] if e['kind'] == 'response'))
            self.assertTrue(any(e['kind'] == 'requestfailed' for e in report['network']))
            self.assertNotIn('secret', json.dumps(report['network']))
            if os.name == 'posix':
                self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
                self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in folder.iterdir()))
            with self.assertRaises(agent.Fail):
                run.guard()
            self.assertEqual(len(self.folders()), 1, 'Repeated checks do not duplicate the incident')
            frame = browser.page.frames[1]
            frame.locator('#captcha-verify-container').evaluate('el => el.remove()')
            run.guard()
            frame.set_content(CHALLENGE)
            with self.assertRaises(agent.Fail):
                run.guard()
            self.assertEqual(len(self.folders()), 2, 'A later challenge gets its own snapshot')
        self.assertTrue((folder / 'report.json').is_file(), 'Evidence survives browser closure')

    def test_partial_failure_keeps_report_and_original_captcha_error(self):
        with agent.Browser('tiktok', self.config) as browser:
            self.ready(browser)
            run = agent.Run(browser, 'tiktok')
            with patch.object(browser.page, 'screenshot', side_effect=RuntimeError('screenshot unavailable')), \
                    patch.object(browser.ctx, 'new_cdp_session', side_effect=RuntimeError('MHTML unavailable')):
                with self.assertRaisesRegex(agent.Fail, 'проверку'):
                    run.guard()
            folder, = self.folders()
            report = json.loads((folder / 'report.json').read_text())
            self.assertTrue((folder / 'page.html').is_file())
            self.assertEqual({e['step'] for e in report['errors']}, {'screenshot', 'MHTML'})

    def test_unwritable_folder_does_not_replace_captcha_error(self):
        (self.tmp / 'publish-debug').write_text('not a directory')
        with agent.Browser('tiktok', self.config) as browser:
            self.ready(browser)
            with self.assertRaisesRegex(agent.Fail, 'проверку'):
                agent.Run(browser, 'tiktok').guard()

    def test_size_limit_keeps_metadata_and_lists_omitted_files(self):
        with agent.Browser('tiktok', self.config) as browser:
            self.ready(browser)
            with patch.object(agent, 'DEBUG_FILE_LIMIT', 1):
                with self.assertRaisesRegex(agent.Fail, 'проверку'):
                    agent.Run(browser, 'tiktok').guard()
            folder, = self.folders()
            report = json.loads((folder / 'report.json').read_text())
            self.assertEqual(report['files'], [])
            self.assertEqual(len(report['errors']), 5)
            self.assertTrue(all('size limit' in e['error'] for e in report['errors']))
            self.assertTrue(report['frames'][1]['page']['matches'])

    def test_warmup_collects_diagnostics_before_context_is_closed(self):
        original = agent.Browser

        class TestBrowser(original):
            def __enter__(self):
                browser = super().__enter__()
                routes(browser.ctx)
                return browser

        api = Mock()
        api.json.return_value = {'cancel': False}
        task = {'id': 'a' * 24, 'seconds': 30, 'channel': 'tiktok2'}
        config = {**self.config, 'warmupFeed': 'http://feed.test/foryou'}
        with patch.object(agent, 'Browser', TestBrowser), patch.object(agent, 'tiktok_name', return_value='@test'):
            stats, failure = agent.warmup(api, task, config)
        self.assertIn('проверку', failure['message'])
        self.assertEqual(stats['videos'], 0)
        folder, = self.folders()
        report = json.loads((folder / 'report.json').read_text())
        self.assertEqual(report['operation']['kind'], 'warmup')
        self.assertEqual(report['operation']['id'], task['id'])
        self.assertTrue((folder / 'viewport.png').is_file())
        self.assertTrue((folder / 'page.mhtml').is_file())
        self.assertTrue(api.json.call_args.args[1].endswith('/fail'))

    def test_timeout_before_guard_still_captures_captcha_on_context_exit(self):
        with self.assertRaisesRegex(RuntimeError, 'click timed out'):
            with agent.Browser('tiktok', self.config) as browser:
                self.ready(browser)
                agent.Run(browser, 'tiktok')
                raise RuntimeError('click timed out before guard')
        folder, = self.folders()
        report = json.loads((folder / 'report.json').read_text())
        self.assertTrue((folder / 'captcha.png').is_file())
        self.assertTrue(report['frames'][1]['page']['matches'])
        self.assertEqual(report['exception']['type'], 'RuntimeError')
        self.assertIn('click timed out', report['exception']['message'])


if __name__ == '__main__':
    unittest.main()
