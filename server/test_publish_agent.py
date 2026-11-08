"""Агент публикации на ПК: сценарии YouTube Studio и TikTok Studio на локальных макетах страниц.

Настоящие сайты здесь не трогаются: проверяется логика агента (сессия, баннер cookies, обрезка Shorts,
целый файл в TikTok, ручное подтверждение, отчёты серверу).
"""
import base64
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import publish_agent as agent
import shorts

FFMPEG = shutil.which('ffmpeg') and shutil.which('ffprobe')


def find_browser():
    for path in (os.environ.get('CHROMIUM'), '/usr/local/bin/chromium', shutil.which('chromium'), shutil.which('chromium-browser'),
                 shutil.which('google-chrome')):
        if path and Path(path).exists():
            return path
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            path = p.chromium.executable_path
        return path if Path(path).exists() else None
    except Exception:  # noqa: BLE001
        return None


BROWSER = find_browser()

YT_PAGE = '''<!doctype html><html><head><meta charset="utf-8"><style>
ytcp-uploads-dialog,ytcp-video-share-dialog,ytcp-video-info,tp-yt-paper-radio-button{display:block;padding:4px}
[hidden]{display:none!important}</style></head><body>
<input type="file" id="file">
<ytcp-uploads-dialog hidden>
  <section id="step1">
    <div id="title-textarea"><div id="textbox" contenteditable="true">story</div></div>
    <div id="description-textarea"><div id="textbox" contenteditable="true"></div></div>
    <tp-yt-paper-radio-button name="VIDEO_MADE_FOR_KIDS_MFK">Yes</tp-yt-paper-radio-button>
    <tp-yt-paper-radio-button name="VIDEO_MADE_FOR_KIDS_NOT_MFK">No</tp-yt-paper-radio-button>
  </section>
  <section id="step4" hidden>
    <tp-yt-paper-radio-button name="PRIVATE">Private</tp-yt-paper-radio-button>
    <tp-yt-paper-radio-button name="UNLISTED">Unlisted</tp-yt-paper-radio-button>
    <tp-yt-paper-radio-button name="PUBLIC">Public</tp-yt-paper-radio-button>
  </section>
  <ytcp-video-upload-progress><span class="progress-label">Uploading 10%</span></ytcp-video-upload-progress>
  <ytcp-video-info><a href="#">link</a></ytcp-video-info>
  <button id="next-button">Next</button>
  <button id="done-button" disabled>Save</button>
</ytcp-uploads-dialog>
<ytcp-video-share-dialog hidden><button id="close-button">Close</button></ytcp-video-share-dialog>
<script>
const q = s => document.querySelector(s), state = {kids: null, privacy: null, steps: 1, file: ''};
q('#file').addEventListener('change', e => {
  state.file = e.target.files[0].name; state.size = e.target.files[0].size;
  q('ytcp-uploads-dialog').hidden = false;
  setTimeout(() => { q('.progress-label').textContent = 'Uploading 70%'; }, 300);
  setTimeout(() => { q('.progress-label').textContent = 'Upload complete. Checks complete'; q('#done-button').disabled = false; }, 900);
  q('ytcp-video-info a').href = 'https:' + '//youtu.be/abc123XYZ';
});
document.querySelectorAll('tp-yt-paper-radio-button').forEach(r => r.addEventListener('click', () => {
  if (r.getAttribute('name').startsWith('VIDEO_')) state.kids = r.getAttribute('name'); else state.privacy = r.getAttribute('name');
}));
q('#next-button').addEventListener('click', () => { state.steps += 1; if (state.steps >= 4) { q('#step1').hidden = true; q('#step4').hidden = false; } });
q('#done-button').addEventListener('click', async () => {
  const boxes = document.querySelectorAll('#textbox');
  await fetch('/record', {method: 'POST', body: JSON.stringify({site: 'youtube', title: boxes[0].innerText, description: boxes[1].innerText, ...state})});
  q('ytcp-video-share-dialog').hidden = false;
});
q('#close-button').addEventListener('click', () => { q('ytcp-uploads-dialog').hidden = true; q('ytcp-video-share-dialog').hidden = true; });
</script></body></html>'''

TT_PAGE = '''<!doctype html><html><head><meta charset="utf-8"><style>[hidden]{display:none!important}
tiktok-cookie-banner{display:block}</style></head><body>
<tiktok-cookie-banner><button id="decline">Decline optional cookies</button><button>Allow all</button></tiktok-cookie-banner>
<input type="file" accept="video/*" id="file">
<form id="form" hidden>
  <div class="public-DraftEditor-content" contenteditable="true"></div>
  <div data-e2e="video_visibility_container"><div role="combobox" tabindex="0">Everyone</div>
    <div role="listbox" hidden><div role="option">Everyone</div><div role="option">Friends</div><div role="option">Only you</div></div></div>
  <div data-e2e="advanced_settings_container"><div role="button">Show more</div></div>
  <div data-e2e="aigc_container" hidden><div role="switch" aria-checked="false" tabindex="0">AI-generated</div></div>
  <button type="button" data-e2e="post_video_button" disabled>Post</button>
</form>
<div role="dialog" id="aigcDialog" hidden><button type="button">Turn on</button></div>
<div role="dialog" id="postDialog" hidden><button type="button" id="postNow">Post now</button></div>
<script>
const q = s => document.querySelector(s), state = {cookies: 'shown', aigc: false, file: ''};
const manual = location.search.includes('user=1');
q('#decline').addEventListener('click', () => { state.cookies = 'declined'; q('tiktok-cookie-banner').remove(); });
q('#file').addEventListener('change', e => {
  state.file = e.target.files[0].name; state.size = e.target.files[0].size; q('#form').hidden = false;
  setTimeout(() => { q('[data-e2e=post_video_button]').disabled = false; if (manual) setTimeout(() => q('[data-e2e=post_video_button]').click(), 800); }, 1200);
});
q('[role=combobox]').addEventListener('click', () => { q('[role=listbox]').hidden = false; });
document.querySelectorAll('[role=option]').forEach(o => o.addEventListener('click', () => {
  q('[role=combobox]').textContent = o.textContent; q('[role=listbox]').hidden = true; }));
q('[data-e2e=advanced_settings_container] [role=button]').addEventListener('click', () => { q('[data-e2e=aigc_container]').hidden = false; });
q('[role=switch]').addEventListener('click', e => {
  const on = e.target.getAttribute('aria-checked') !== 'true'; e.target.setAttribute('aria-checked', String(on));
  if (on) q('#aigcDialog').hidden = false; });
q('#aigcDialog button').addEventListener('click', () => { state.aigc = true; q('#aigcDialog').hidden = true; });
const post = async by => {
  await fetch('/record', {method: 'POST', body: JSON.stringify({site: 'tiktok', by, caption: q('[contenteditable]').innerText,
    privacy: q('[role=combobox]').textContent, ...state})});
  location.href = '/tiktokstudio/content';
};
q('[data-e2e=post_video_button]').addEventListener('click', () => { if (manual) post('user'); else q('#postDialog').hidden = false; });
q('#postNow').addEventListener('click', () => post('agent'));
</script></body></html>'''


class Site(BaseHTTPRequestHandler):
    records = []

    def log_message(self, *args):
        pass

    def send(self, code, body, ctype='text/html; charset=utf-8', headers=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/yt/studio':
            return self.send(200, '<html><body><div id="entity-name">Мой канал</div></body></html>')
        if path == '/yt/nochannel':
            return self.send(200, '<html><body><div id="create-channel-button">Create channel</div></body></html>')
        if path == '/yt/upload':
            return self.send(200, YT_PAGE)
        if path == '/tt/upload':
            return self.send(200, TT_PAGE)
        if path == '/tt/account':
            return self.send(200, json.dumps({'data': {'username': 'story'}}), 'application/json')
        if path in ('/expired', '/consent'):
            target = '/login' if path == '/expired' else '/consent.google.com/'
            return self.send(302, '', headers={'Location': target})
        if path in ('/login', '/consent.google.com/', '/tiktokstudio/content'):
            return self.send(200, '<html><body>page</body></html>')
        self.send(404, 'nope')

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        Site.records.append(json.loads(self.rfile.read(length) or b'{}'))
        self.send(200, '{}', 'application/json')


class Api:
    server, key = 'http://127.0.0.1:1', 'key'

    def __init__(self):
        self.posts = []

    def json(self, method, path, body, timeout=20):
        self.posts.append((path, body))
        return {'ok': True, 'cancel': False}


class Reporter:
    cancelled = False

    def __init__(self):
        self.messages = []

    def set(self, message=None, progress=None):
        if message:
            self.messages.append(message)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = {'browser': BROWSER, 'browserArgs': ['--no-sandbox'], 'publishHeadless': True,
                       'profiles': str(self.tmp / 'profiles')}
        patcher = patch.object(agent, 'HERE', self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)


class OfflineTests(Base):
    def test_selectors_can_be_overridden_without_new_agent(self):
        (self.tmp / 'selectors.json').write_text(json.dumps({'tiktok': {'post': ['#new-post']}}), encoding='utf-8')
        merged = agent.selectors('tiktok')
        self.assertEqual(merged['post'], ['#new-post'])
        self.assertEqual(merged['caption'], agent.SELECTORS['tiktok']['caption'])
        (self.tmp / 'selectors.json').write_text('{broken', encoding='utf-8')
        self.assertEqual(agent.selectors('youtube'), agent.SELECTORS['youtube'])

    def test_no_profile_means_not_logged_in(self):
        result = agent.check('tiktok', self.config)
        self.assertEqual(result['state'], 'none')

    def test_logout_deletes_profile_with_session(self):
        profile = agent.profile_dir('youtube', self.config)
        (profile / 'Default').mkdir(parents=True)
        (profile / 'Default' / 'Cookies').write_bytes(b'secret')
        self.assertEqual(agent.logout('youtube', self.config)['state'], 'none')
        self.assertFalse(profile.exists())

    def test_login_opens_plain_browser_window_with_own_profile(self):
        log = self.tmp / 'args.txt'
        fake = self.tmp / 'fake-browser'
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{log}"\n', encoding='utf-8')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        config = dict(self.config, browser=str(fake))
        with patch.object(agent, 'check', return_value={'state': 'ok', 'account': '@story', 'message': ''}) as checked:
            result = agent.login('tiktok', config, Reporter())
        self.assertEqual(result['state'], 'ok')
        checked.assert_called_once()
        args = log.read_text(encoding='utf-8').split('\n')
        self.assertIn(f'--user-data-dir={agent.profile_dir("tiktok", config)}', args)
        self.assertIn(agent.SITES['tiktok']['login'], args)
        self.assertFalse([a for a in args if 'remote-debugging' in a or 'enable-automation' in a])

    def test_unfinished_login_is_explained(self):
        fake = self.tmp / 'fake-browser'
        fake.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        with patch.object(agent, 'check', return_value={'state': 'expired', 'message': 'x'}):
            result = agent.login('youtube', dict(self.config, browser=str(fake)), Reporter())
        self.assertIn('Вход не завершён', result['message'])

    def test_command_reports_final_state(self):
        api = Api()
        profile = agent.profile_dir('tiktok', self.config)
        profile.mkdir(parents=True)
        result = agent.handle(api, {'kind': 'logout', 'id': 'c1', 'platform': 'tiktok'}, self.config)
        self.assertEqual(result['state'], 'none')
        self.assertEqual(api.posts[-1], ('/api/agent/publish/command/c1', {**result, 'final': True}))
        self.assertIsNone(agent.handle(api, {'kind': 'hack', 'platform': 'tiktok'}, self.config))

    def test_missing_pc_file_is_clear_error(self):
        api = Api()
        task = {'kind': 'publish', 'jid': 'j1', 'platform': 'tiktok', 'source': {'kind': 'pc', 'path': str(self.tmp / 'gone.mp4')}}
        result, failure = agent.publish(api, task, self.config)
        self.assertIsNone(result)
        self.assertIn('Файл не найден', failure['message'])
        self.assertEqual(api.posts[-1][0], '/api/agent/publish/j1/tiktok/fail')


@unittest.skipUnless(BROWSER, 'Chromium не найден')
class BrowserTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), Site)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.http.server_port}'
        cls.videos = Path(tempfile.mkdtemp())
        cls.video = cls.videos / 'story.mp4'
        if FFMPEG:
            subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=108x192:rate=30', '-f', 'lavfi',
                            '-i', 'sine=frequency=440:sample_rate=48000', '-t', '6', '-c:v', 'libx264', '-preset', 'ultrafast',
                            '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(cls.video)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        shutil.rmtree(cls.videos, ignore_errors=True)

    def setUp(self):
        super().setUp()
        Site.records.clear()
        sites = {'youtube': dict(agent.SITES['youtube'], check=self.base + '/yt/studio', upload=self.base + '/yt/upload'),
                 'tiktok': dict(agent.SITES['tiktok'], check=self.base + '/tt/upload', upload=self.base + '/tt/upload',
                                account=self.base + '/tt/account')}
        patcher = patch.dict(agent.SITES, sites)
        patcher.start()
        self.addCleanup(patcher.stop)
        agent.profile_dir('youtube', self.config).mkdir(parents=True)
        agent.profile_dir('tiktok', self.config).mkdir(parents=True)

    def site(self, platform, **change):
        agent.SITES[platform] = dict(agent.SITES[platform], **change)

    def task(self, platform, **extra):
        task = {'kind': 'publish', 'jid': 'j' + platform, 'platform': platform, 'confirm': 'auto', 'duration': 6.0,
                'source': {'kind': 'pc', 'path': str(self.video), 'name': 'story.mp4'}, 'shortsMax': 180.0, 'trim': None}
        if platform == 'youtube':
            task.update(title='История про кота', description='Описание\n\n#Shorts', privacy='unlisted', madeForKids=False)
        else:
            task.update(caption='История #кот', privacy='self', aigc=True)
        task.update(extra)
        return task

    def test_check_reads_live_sessions(self):
        self.assertEqual(agent.check('youtube', self.config), {'state': 'ok', 'account': 'Мой канал', 'message': ''})
        self.assertEqual(agent.check('tiktok', self.config)['account'], '@story')

    def test_check_detects_expired_session_consent_and_missing_channel(self):
        self.site('tiktok', check=self.base + '/expired')
        self.assertEqual(agent.check('tiktok', self.config)['state'], 'expired')
        self.site('youtube', check=self.base + '/consent')
        result = agent.check('youtube', self.config)
        self.assertEqual(result['state'], 'expired')
        self.assertIn('cookies', result['message'])
        self.site('youtube', check=self.base + '/yt/nochannel')
        result = agent.check('youtube', self.config)
        self.assertEqual(result['state'], 'error')
        self.assertIn('нет канала', result['message'])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_youtube_gets_trimmed_short(self):
        api = Api()
        task = self.task('youtube', shortsMax=4.0, trim={'keep': 3.9, 'fade': 0.3})
        result, failure = agent.publish(api, task, self.config)
        self.assertIsNone(failure)
        self.assertEqual(result['url'], agent.SHORTS_URL + 'abc123XYZ')
        record = Site.records[-1]
        self.assertEqual((record['file'], record['kids'], record['privacy']), ('youtube-shorts.mp4', 'VIDEO_MADE_FOR_KIDS_NOT_MFK', 'UNLISTED'))
        self.assertEqual(record['title'].strip(), 'История про кота')
        self.assertIn('#Shorts', record['description'])
        self.assertLess(record['size'], self.video.stat().st_size)
        self.assertEqual(api.posts[-1][0], '/api/agent/publish/jyoutube/youtube/done')
        self.assertFalse((self.tmp / 'publish-work' / 'jyoutube').exists(), 'Временные файлы удалены')

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_long_video_without_trim_is_refused_for_shorts(self):
        result, failure = agent.publish(Api(), self.task('youtube', shortsMax=4.0), self.config)
        self.assertIn('включите обрезку', failure['message'])
        self.assertEqual(Site.records, [])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_gets_whole_file_and_settings(self):
        api = Api()
        result, failure = agent.publish(api, self.task('tiktok'), self.config)
        self.assertIsNone(failure)
        record = Site.records[-1]
        self.assertEqual((record['file'], record['size']), ('story.mp4', self.video.stat().st_size))
        self.assertEqual((record['by'], record['privacy'], record['aigc'], record['cookies']), ('agent', 'Only you', True, 'declined'))
        self.assertEqual(record['caption'].strip(), 'История #кот')
        self.assertEqual((result['account'], result['url'], result['manual']), ('@story', agent.TIKTOK_URL + 'story', False))
        self.assertEqual(api.posts[-1][0], '/api/agent/publish/jtiktok/tiktok/done')

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_manual_mode_leaves_post_button_to_user(self):
        self.site('tiktok', upload=self.base + '/tt/upload?user=1')
        result, failure = agent.publish(Api(), self.task('tiktok', confirm='manual'), self.config)
        self.assertIsNone(failure)
        self.assertTrue(result['manual'])
        self.assertEqual(Site.records[-1]['by'], 'user')

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_expired_session_is_reported_with_screenshot(self):
        self.site('tiktok', upload=self.base + '/expired')
        api = Api()
        result, failure = agent.publish(api, self.task('tiktok'), self.config)
        self.assertIsNone(result)
        self.assertEqual(failure['reason'], 'login')
        path, body = api.posts[-1]
        self.assertEqual(path, '/api/agent/publish/jtiktok/tiktok/fail')
        self.assertEqual(base64.b64decode(body['screenshot'])[:3], b'\xff\xd8\xff')


if __name__ == '__main__':
    unittest.main()
