"""Тесты шага 10 «Публикация» через браузер на ПК: аккаунты и команды входа,
правило Shorts (до 180 с, обрезка конца с согласия), TikTok без обрезки, задания для агента и маршруты.
"""
import base64
import http.client
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import agent_hub
import app
import auth
import publish
import video_export

FFMPEG = shutil.which('ffmpeg') and shutil.which('ffprobe')
AGENT = {'online': True, 'name': 'PC', 'supportsPublish': True}
JPEG = b'\xff\xd8\xff\xe0' + b'0' * 64


def make_video(path, seconds, width=108, height=192):
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=30',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', str(seconds),
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-g', '15',
                    '-c:a', 'aac', '-shortest', '-movflags', '+faststart', str(path)], check=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name, value in (('FOLDER', self.tmp / 'publish'), ('SHORTS_MAX', 180.0)):
            patcher = patch.object(publish, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def login(*platforms):
        for platform in platforms:
            publish.set_account(platform, state='ok', account=f'{platform}-acc', checkedAt=time.time(), message='')

    def run_command(self, platform, kind, final):
        publish.request_command(platform, kind)
        task = publish.claim('PC')
        self.assertEqual((task['kind'], task['platform']), (kind, platform))
        publish.command_report(task['id'], {'message': 'Окно открыто'})
        self.assertEqual(publish.status(AGENT)[platform]['command']['status'], 'running')
        publish.command_report(task['id'], {'final': True, **final})
        return publish.status(AGENT)[platform]


class AccountTests(Base):
    def test_status_shape_without_any_secrets(self):
        out = publish.status(AGENT)
        self.assertEqual(out['shortsMaxSeconds'], 180.0)
        self.assertEqual(out['agent'], AGENT)
        for platform in publish.PLATFORMS:
            self.assertEqual((out[platform]['state'], out[platform]['command']), ('none', None))
        self.assertFalse(publish.status()['agent']['online'])
        text = json.dumps(out).lower()
        for word in ('token', 'cookie', 'password', 'secret'):
            self.assertNotIn(word, text)

    def test_login_command_saves_account_name(self):
        item = self.run_command('tiktok', 'login', {'state': 'ok', 'account': '@story'})
        self.assertEqual((item['state'], item['account'], item['command']), ('ok', '@story', None))
        self.assertGreater(item['checkedAt'], 0)
        # Повторная проверка без имени не стирает аккаунт.
        self.assertEqual(self.run_command('tiktok', 'check', {'state': 'ok'})['account'], '@story')

    def test_check_can_find_expired_session_and_logout_forgets_account(self):
        self.login('youtube')
        item = self.run_command('youtube', 'check', {'state': 'expired', 'message': 'Сессия истекла'})
        self.assertEqual((item['state'], item['message']), ('expired', 'Сессия истекла'))
        item = self.run_command('youtube', 'logout', {'state': 'none'})
        self.assertEqual((item['state'], item['account']), ('none', ''))

    def test_one_command_at_a_time_per_platform(self):
        publish.request_command('youtube', 'login')
        with self.assertRaises(ValueError):
            publish.request_command('youtube', 'check')
        publish.request_command('tiktok', 'check')  # другая площадка не ждёт
        for platform, kind in (('vk', 'login'), ('youtube', 'hack')):
            with self.assertRaises(ValueError):
                publish.request_command(platform, kind)
        with self.assertRaises(FileNotFoundError):
            publish.command_report('0' * 16, {'final': True, 'state': 'ok'})

    def test_unknown_state_from_agent_is_error(self):
        self.assertEqual(self.run_command('youtube', 'check', {'state': 'hacked'})['state'], 'error')

    def test_forgotten_commands_expire_with_hint(self):
        publish.request_command('youtube', 'check', now=1000)
        item = publish.status(AGENT, now=1000 + publish.COMMAND_WAIT + 1)['youtube']
        self.assertIsNone(item['command'])
        self.assertIn('не взял', item['message'])
        publish.request_command('tiktok', 'login', now=2000)
        publish.claim('PC', now=2000)
        item = publish.status(AGENT, now=2000 + publish.COMMAND_LEASE + 1)['tiktok']
        self.assertIsNone(item['command'])
        self.assertIn('перестал отвечать', item['message'])

    def test_shorts_rule_and_description(self):
        self.assertTrue(publish.shorts_plan(180)['fits'])
        plan = publish.shorts_plan(200)
        self.assertFalse(plan['fits'])
        self.assertLess(plan['youtube'], 180)
        self.assertAlmostEqual(plan['cut'], 20)
        self.assertEqual(plan['tiktok'], 200)
        self.assertIn('#Shorts', publish.youtube_description('История', 'описание'))


class PcBuildTests(Base):
    def export(self, **extra):
        job = {'id': 'e' * 24, 'storyId': 7, 'status': 'done', 'target': 'pc', 'savedPath': 'C:/Videos/story.mp4',
               'savedFile': 'story.mp4', 'totalFrames': 600, 'fps': 60, 'part': 2, **extra}
        return patch.object(video_export, 'read', lambda jid: dict(job))

    def test_pc_build_stays_on_pc(self):
        self.login('tiktok')
        with self.export():
            job = publish.start(7, {'source': {'exportId': 'e' * 24}, 'title': 'История',
                                    'tiktok': {'enabled': True, 'privacy': 'everyone', 'aigc': True}})
        self.assertEqual((job['source']['kind'], job['source']['path'], job['part'], job['size']),
                         ('pc', 'C:/Videos/story.mp4', 2, None))
        self.assertFalse((publish.job_dir(job['id']) / 'source.mp4').exists())
        task = publish.claim('PC')
        self.assertEqual(task['source'], {'kind': 'pc', 'path': 'C:/Videos/story.mp4', 'name': 'story.mp4'})
        self.assertEqual((task['duration'], task['trim'], task['caption'], task['account']), (10.0, None, 'История', 'tiktok-acc'))
        publish.agent_fail(job['id'], 'tiktok', {'message': 'Сайт не ответил'})
        # Файл на ПК — «Повторить» работает без копии на сервере.
        self.assertEqual(publish.retry(7, job['id'])['targets']['tiktok']['status'], 'waiting')

    def test_pc_build_without_known_path_asks_for_file(self):
        self.login('tiktok')
        with self.export(savedPath=None), self.assertRaises(ValueError) as error:
            publish.start(7, {'source': {'exportId': 'e' * 24}, 'tiktok': {'enabled': True}})
        self.assertIn('выберите файл', str(error.exception))

    def test_foreign_story_build_is_rejected(self):
        self.login('tiktok')
        with self.export(storyId=8), self.assertRaises(ValueError):
            publish.start(7, {'source': {'exportId': 'e' * 24}, 'tiktok': {'enabled': True}})


@unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
class JobTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.videos = Path(tempfile.mkdtemp())
        cls.tall = cls.videos / 'tall.mp4'
        cls.wide = cls.videos / 'wide.mp4'
        make_video(cls.tall, 6)
        make_video(cls.wide, 3, 192, 108)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.videos, ignore_errors=True)

    def upload(self, path):
        with path.open('rb') as file:
            return publish.receive_upload(7, 1, 'story.mp4', path.stat().st_size, file)['id']

    def body(self, uid, youtube=None, tiktok=None, **extra):
        return {'part': 1, 'source': {'uploadId': uid}, 'title': 'История', 'description': '#тест', 'confirm': 'auto',
                'youtube': {'enabled': True, 'privacy': 'unlisted', 'madeForKids': False, 'trim': True, **(youtube or {})},
                'tiktok': {'enabled': True, 'privacy': 'self', 'aigc': True, **(tiktok or {})}, **extra}

    def test_publishing_needs_live_session(self):
        uid = self.upload(self.tall)
        with self.assertRaises(ValueError) as error:
            publish.start(7, self.body(uid))
        self.assertIn('войдите в YouTube', str(error.exception))
        publish.set_account('youtube', state='expired')
        self.login('tiktok')
        with self.assertRaises(ValueError):
            publish.start(7, self.body(uid))
        job = publish.start(7, self.body(uid, youtube={'enabled': False}))  # файл не потерялся
        self.assertEqual(list(job['targets']), ['tiktok'])

    def test_access_is_public_by_default_and_tiktok_caption_fits_the_page_limit(self):
        self.login('youtube', 'tiktok')
        body = self.body(self.upload(self.tall), youtube={'privacy': None}, tiktok={'privacy': '', 'caption': 'я' * 5000})
        job = publish.start(7, body)
        self.assertEqual((job['targets']['youtube']['privacy'], job['targets']['tiktok']['privacy']), ('public', 'everyone'))
        self.assertEqual(len(job['targets']['tiktok']['caption']), 4000)
        with self.assertRaises(ValueError):
            publish.start(7, self.body(self.upload(self.tall), youtube={'privacy': 'everyone'}))

    def test_full_job_trims_only_youtube(self):
        publish.SHORTS_MAX = 4.0
        self.login('youtube', 'tiktok')
        job = publish.start(7, self.body(self.upload(self.tall), confirm='manual'))
        jid = job['id']
        yt, tt = job['targets']['youtube'], job['targets']['tiktok']
        self.assertTrue(yt['trim'])
        self.assertAlmostEqual(yt['sendDuration'], 3.9, places=2)
        self.assertFalse(tt['trim'])
        self.assertAlmostEqual(tt['sendDuration'], job['duration'], places=3)
        self.assertEqual(tt['caption'], 'История #тест')

        task = publish.claim('PC')
        self.assertEqual((task['kind'], task['platform'], task['confirm'], task['privacy']), ('publish', 'youtube', 'manual', 'unlisted'))
        self.assertEqual(task['source']['kind'], 'download')
        self.assertTrue(task['source']['path'].endswith(f'/{jid}/youtube/video'))
        self.assertAlmostEqual(task['trim']['keep'], 3.9, places=2)
        self.assertIn('#Shorts', task['description'])
        self.assertEqual((task['title'], task['account'], task['madeForKids']), ('История', 'youtube-acc', False))
        self.assertTrue(publish.agent_video(jid, 'youtube').is_file())
        self.assertEqual(publish.agent_progress(jid, 'youtube', {'progress': 0.5, 'message': 'Загружаем'}),
                         {'cancel': False, 'status': 'running'})
        publish.agent_done(jid, 'youtube', {'url': 'https://www.youtube.com/shorts/abc123', 'account': 'Канал', 'manual': True})
        yt = publish.get_job(7, jid)['targets']['youtube']
        self.assertEqual((yt['status'], yt['url']), ('done', 'https://www.youtube.com/shorts/abc123'))
        self.assertIn('обрезано', yt['message'])
        self.assertIn('Подтверждено вами', yt['message'])
        self.assertEqual(publish.account('youtube')['account'], 'Канал')

        task = publish.claim('PC')
        self.assertEqual((task['platform'], task['trim'], task['aigc'], task['privacy']), ('tiktok', None, True, 'self'))
        self.assertNotIn('title', task)
        job = publish.agent_done(jid, 'tiktok', {'url': 'javascript:alert(1)'})
        self.assertIsNone(job['targets']['tiktok']['url'])
        self.assertIn('целиком', job['targets']['tiktok']['message'])
        self.assertEqual((job['status'], job['filesRemoved']), ('done', True))
        self.assertFalse((publish.job_dir(jid) / 'source.mp4').exists())
        self.assertIsNone(publish.claim('PC'))

    def test_short_video_goes_to_youtube_untrimmed(self):
        self.login('youtube')
        job = publish.start(7, self.body(self.upload(self.tall), youtube={'trim': False}, tiktok={'enabled': False}))
        self.assertFalse(job['targets']['youtube']['trim'])
        self.assertIsNone(publish.claim('PC')['trim'])

    def test_over_limit_requires_consent_to_cut(self):
        publish.SHORTS_MAX = 4.0
        self.login('youtube', 'tiktok')
        uid = self.upload(self.tall)
        with self.assertRaises(ValueError) as error:
            publish.start(7, self.body(uid, youtube={'trim': False}))
        self.assertIn('обрезать конец', str(error.exception))
        job = publish.start(7, self.body(uid, youtube={'enabled': False, 'trim': False}))
        self.assertEqual(list(job['targets']), ['tiktok'])

    def test_horizontal_video_rejected_for_shorts(self):
        self.login('youtube', 'tiktok')
        uid = self.upload(self.wide)
        with self.assertRaises(ValueError) as error:
            publish.start(7, self.body(uid))
        self.assertIn('вертикальные', str(error.exception))
        self.assertEqual(list(publish.start(7, self.body(uid, youtube={'enabled': False}))['targets']), ['tiktok'])

    def test_expired_session_marks_account_and_keeps_screenshot(self):
        self.login('youtube')
        jid = publish.start(7, self.body(self.upload(self.tall), tiktok={'enabled': False}))['id']
        publish.claim('PC')
        job = publish.agent_fail(jid, 'youtube', {'reason': 'login', 'message': 'Нужен вход',
                                                    'screenshot': base64.b64encode(JPEG).decode()})
        target = job['targets']['youtube']
        self.assertEqual((job['status'], target['status'], target['screenshot']), ('error', 'error', True))
        self.assertIn('сессия истекла', target['message'])
        self.assertEqual(publish.account('youtube')['state'], 'expired')
        self.assertEqual(publish.screenshot_path(7, jid, 'youtube').read_bytes(), JPEG)
        with self.assertRaises(FileNotFoundError):
            publish.screenshot_path(8, jid, 'youtube')
        with self.assertRaises(ValueError):
            publish.retry(7, jid)  # сначала нужно войти заново
        self.login('youtube')
        target = publish.retry(7, jid)['targets']['youtube']
        self.assertEqual((target['status'], target['screenshot']), ('waiting', False))
        with self.assertRaises(FileNotFoundError):
            publish.screenshot_path(7, jid, 'youtube')

    def test_bad_screenshot_is_ignored(self):
        self.login('tiktok')
        jid = publish.start(7, self.body(self.upload(self.tall), youtube={'enabled': False}))['id']
        publish.claim('PC')
        job = publish.agent_fail(jid, 'tiktok', {'message': 'Кнопка не найдена', 'screenshot': base64.b64encode(b'<svg/>').decode()})
        self.assertFalse(job['targets']['tiktok'].get('screenshot'))
        self.assertEqual(job['targets']['tiktok']['message'], 'TikTok: Кнопка не найдена')

    def test_cancel_stops_waiting_and_running_targets(self):
        self.login('youtube', 'tiktok')
        jid = publish.start(7, self.body(self.upload(self.tall)))['id']
        publish.claim('PC')  # YouTube уже в работе
        job = publish.cancel(7, jid)
        self.assertEqual(job['targets']['tiktok']['status'], 'cancelled')
        self.assertTrue(job['targets']['youtube']['cancel'])
        self.assertTrue(publish.agent_progress(jid, 'youtube', {})['cancel'])
        job = publish.agent_fail(jid, 'youtube', {'reason': 'cancelled'})
        self.assertEqual(job['status'], 'cancelled')
        self.assertEqual(publish.retry(7, jid)['status'], 'running')

    def test_silent_pc_turns_into_error(self):
        self.login('tiktok')
        jid = publish.start(7, self.body(self.upload(self.tall), youtube={'enabled': False}))['id']
        now = time.time()
        publish.claim('PC', now=now)
        publish.expire(now + publish.LEASE + 1)
        target = publish.get_job(7, jid)['targets']['tiktok']
        self.assertEqual(target['status'], 'error')
        self.assertIn('перестал отвечать', target['message'])

    def test_commands_go_before_publishing(self):
        self.login('tiktok')
        publish.start(7, self.body(self.upload(self.tall), youtube={'enabled': False}))
        publish.request_command('youtube', 'login')
        self.assertEqual(publish.claim('PC')['kind'], 'login')
        self.assertEqual(publish.claim('PC')['kind'], 'publish')


class RoutesTests(Base):
    def setUp(self):
        super().setUp()
        for target, name, value in ((agent_hub, 'TOKEN_PATH', self.tmp / 'agent.json'),):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for patcher in (patch.dict(agent_hub.STATE, {'lastSeen': 0.0, 'info': {}}),
                        patch.dict(os.environ, {'MYPWD': 'test-password'})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.cookie = {'Cookie': f'{auth.SESSION_COOKIE}={auth.make_token()}'}
        self.key = {'Authorization': 'Bearer ' + agent_hub.token(create=True)}

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=30)
        data = json.dumps(body).encode() if body is not None else None
        connection.request(method, path, body=data, headers={'Content-Type': 'application/json', **(headers or {})})
        response = connection.getresponse()
        payload = response.read()
        connection.close()
        return response.status, json.loads(payload or b'null') if payload[:1] in (b'{', b'[') else payload

    def heartbeat(self, features=('publish',)):
        return self.request('POST', '/api/agent/heartbeat', {'name': 'PC', 'protocol': agent_hub.PROTOCOL,
                                                             'version': agent_hub.agent_version(), 'features': list(features)}, self.key)

    def test_removed_automation_routes_are_unavailable(self):
        paths = [('GET', '/api/warmup'), ('POST', '/api/warmup/tiktok/start'),
                 ('POST', '/api/warmup/tiktok2'), ('GET', '/warmup.js'),
                 ('POST', '/api/settings/telegram/test'), ('GET', '/tiktok-captcha.html'),
                 ('GET', '/captcha/' + 'a' * 64)]
        for method, path in paths:
            with self.subTest(path=path):
                self.assertEqual(self.request(method, path, {} if method == 'POST' else None, self.cookie)[0], 404)
        self.assertEqual(self.request('POST', '/api/agent/warmup/' + 'a' * 24 + '/progress', {}, self.key)[0], 404)

    def test_old_notification_settings_are_discarded(self):
        obsolete = {'telegramBotToken': 'private-old-token', 'telegramUserId': '42', 'captchaPublicUrl': 'https://old.test'}
        path = self.tmp / 'settings.json'
        path.write_text(json.dumps({**obsolete, 'temperature': 0.42}))
        with patch.object(app, 'SETTINGS_PATH', path), patch.dict(app._settings_cache, {}, clear=True):
            code, data = self.request('GET', '/api/settings', headers=self.cookie)
            self.assertEqual(code, 200)
            self.assertFalse(set(obsolete) & data.keys())
            self.assertEqual(data['temperature'], 0.42)
            self.assertNotIn('private-old-token', json.dumps(data))
            code, _ = self.request('POST', '/api/settings', {**obsolete, 'temperature': 0.5}, self.cookie)
            self.assertEqual(code, 200)
            saved = json.loads(path.read_text())
            self.assertFalse(set(obsolete) & saved.keys())
            self.assertEqual(saved['temperature'], 0.5)

    def test_status_needs_session(self):
        self.assertEqual(self.request('GET', '/api/publish/status')[0], 401)
        self.assertEqual(self.request('GET', '/api/publish/status', headers=self.key)[0], 401)
        code, data = self.request('GET', '/api/publish/status', headers=self.cookie)
        self.assertEqual((code, data['agent']['online'], data['youtube']['state']), (200, False, 'none'))

    def test_login_through_agent(self):
        code, data = self.request('POST', '/api/publish/youtube/login', {}, self.cookie)
        self.assertEqual(code, 409)
        self.assertIn('не в сети', data['error'])
        code, reply = self.heartbeat(features=())  # старый агент без публикации
        self.assertEqual(code, 200)
        self.assertFalse(self.request('GET', '/api/publish/status', headers=self.cookie)[1]['agent']['supportsPublish'])
        self.heartbeat()
        code, data = self.request('POST', '/api/publish/youtube/login', {}, self.cookie)
        self.assertEqual((code, data['youtube']['command']['type'], data['agent']['supportsPublish']), (200, 'login', True))
        self.assertEqual(self.request('POST', '/api/publish/youtube/login', {}, self.cookie)[0], 409)
        code, reply = self.heartbeat()
        task = reply['publish']
        self.assertEqual((task['kind'], task['platform']), ('login', 'youtube'))
        path = f'/api/agent/publish/command/{task["id"]}'
        self.assertEqual(self.request('POST', path, {'final': True, 'state': 'ok'}, self.cookie)[0], 401)
        code, data = self.request('POST', path, {'final': True, 'state': 'ok', 'account': 'Канал'}, self.key)
        self.assertEqual((code, data['ok']), (200, True))
        self.assertEqual(self.request('POST', path, {'final': True, 'state': 'ok'}, self.key)[0], 404)
        data = self.request('GET', '/api/publish/status', headers=self.cookie)[1]
        self.assertEqual((data['youtube']['state'], data['youtube']['account'], data['youtube']['command']), ('ok', 'Канал', None))
        self.assertEqual(self.request('POST', '/api/publish/vk/login', {}, self.cookie)[0], 404)

    def test_job_routes_check_story_and_files(self):
        cookie = self.cookie
        self.assertEqual(self.request('GET', '/api/stories/7/publish/' + 'a' * 24 + '/youtube/screenshot', headers=cookie)[0], 404)
        self.assertEqual(self.request('POST', '/api/stories/7/publish/' + 'a' * 24 + '/cancel', {}, cookie)[0], 404)
        self.assertEqual(self.request('GET', '/api/agent/publish/' + 'a' * 24 + '/youtube/video', headers=self.key)[0], 404)
        self.assertEqual(self.request('GET', '/api/agent/publish/' + 'a' * 24 + '/youtube/video', headers=cookie)[0], 401)


if __name__ == '__main__':
    unittest.main()
