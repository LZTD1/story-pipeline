"""Браузер на сервере: перенос сессии с ПК, задания «на сервере» без ПК и проверка зависимостей."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import browser_runtime
import publish
import publish_agent as agent
import server_browser
import video_export
import warmup
from test_publish_agent import BROWSER, FFMPEG

STORAGE = {'cookies': [{'name': 'sessionid', 'value': 'from-pc', 'domain': '127.0.0.1', 'path': '/', 'expires': -1,
                        'httpOnly': False, 'secure': False, 'sameSite': 'Lax'}],
           'origins': [{'origin': 'https://www.tiktok.com', 'localStorage': [{'name': 'k', 'value': 'v'}]}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for patcher in (patch.object(publish, 'FOLDER', self.tmp / 'publish'),):
            patcher.start()
            self.addCleanup(patcher.stop)

    def transfer(self, channel='tiktok'):
        """Агент на ПК переносит сессию: команда transfer → cookies на сервер → сервер ставит себе проверку."""
        publish.set_account(channel, state='ok', account='@pc', checkedAt=1, message='')
        publish.request_command(channel, 'transfer')
        task = publish.claim('PC')
        self.assertEqual((task['kind'], task['channel'], task['where']), ('transfer', channel, 'pc'))
        publish.command_report(task['id'], {'final': True, 'state': 'ok', 'account': '@pc', 'storage': STORAGE})
        return task


class SessionTransferTests(Base):
    def test_transfer_saves_cookies_privately_and_queues_server_check(self):
        with self.assertRaisesRegex(ValueError, 'войдите'):
            publish.request_command('tiktok', 'transfer')  # на ПК нет входа — переносить нечего
        self.transfer()
        path = publish.server_session_file('tiktok')
        self.assertEqual(json.loads(path.read_text())['cookies'][0]['value'], 'from-pc')
        if os.name == 'posix':
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        status = publish.status({})
        self.assertEqual(status['tiktok']['server']['command']['type'], 'check')
        self.assertIsNone(publish.claim('PC'))  # проверку на сервере ПК не берёт
        task = publish.claim('Сервер', where='server')
        self.assertEqual((task['kind'], task['where']), ('check', 'server'))
        publish.command_report(task['id'], {'final': True, 'state': 'ok', 'account': '@pc'})
        status = publish.status({})
        self.assertEqual((status['tiktok']['server']['state'], status['tiktok']['server']['account']), ('ok', '@pc'))
        self.assertEqual(status['tiktok']['state'], 'ok')  # сессия на ПК осталась
        # Выход на сервере — удаление профиля сервера, ПК не нужен.
        (publish.server_profiles_dir() / 'tiktok').mkdir(parents=True)
        publish.request_command('tiktok', 'logout', where='server')
        self.assertFalse((publish.server_profiles_dir() / 'tiktok').exists())
        self.assertEqual(publish.account('tiktok', 'server')['state'], 'none')
        with self.assertRaises(ValueError):
            publish.request_command('tiktok', 'login', where='server')  # войти в браузере сервера нельзя

    def test_failed_transfer_is_explained(self):
        publish.set_account('youtube', state='ok', account='Канал', checkedAt=1, message='')
        publish.request_command('youtube', 'transfer')
        task = publish.claim('PC')
        publish.command_report(task['id'], {'final': True, 'state': 'expired', 'message': 'сессия истекла'})
        self.assertIn('Сессию не перенесли', publish.account('youtube', 'server')['message'])
        self.assertFalse(publish.server_session_file('youtube').exists())


class ServerTargetTests(Base):
    def upload(self):
        import test_publish
        video = self.tmp / 'v.mp4'
        test_publish.make_video(video, 3)
        with video.open('rb') as stream:
            return publish.receive_upload(7, 1, 'v.mp4', video.stat().st_size, stream)['id']

    @unittest.skipUnless(FFMPEG, 'нужен FFmpeg')
    def test_publication_on_server_and_on_pc_split_between_browsers(self):
        publish.set_account('tiktok', state='ok', account='@pc', checkedAt=1, message='')
        uid = self.upload()
        body = {'source': {'uploadId': uid}, 'confirm': 'manual',
                'targets': {'tiktok': {'enabled': True, 'caption': 'pc'}, 'tiktok2': {'enabled': True, 'caption': 'srv', 'where': 'server'}}}
        with self.assertRaisesRegex(ValueError, 'на сервере нет рабочей сессии'):
            publish.start(7, body)
        publish.set_account('tiktok2', 'server', state='ok', account='@srv', checkedAt=1, message='')
        job = publish.start(7, body)
        self.assertEqual((job['targets']['tiktok']['where'], job['targets']['tiktok2']['where']), ('pc', 'server'))
        server_task = publish.claim('Сервер', where='server')
        self.assertEqual((server_task['channel'], server_task['confirm'], server_task['source']['kind']), ('tiktok2', 'auto', 'pc'))
        self.assertTrue(Path(server_task['source']['path']).is_file())  # ролик берётся с диска сервера
        pc_task = publish.claim('PC')
        self.assertEqual((pc_task['channel'], pc_task['confirm'], pc_task['source']['kind']), ('tiktok', 'manual', 'download'))
        # Отчёты браузера сервера идут напрямую, без HTTP.
        api = server_browser.LocalApi()
        api.json('POST', f'/api/agent/publish/{job["id"]}/tiktok2/progress', {'message': 'загружаем', 'progress': .5})
        api.json('POST', f'/api/agent/publish/{job["id"]}/tiktok2/fail', {'reason': 'login', 'message': 'нет входа'})
        saved = publish.read_job(job['id'])
        self.assertIn('перенести на сервер', saved['targets']['tiktok2']['message'].lower())
        self.assertEqual(publish.account('tiktok2', 'server')['state'], 'expired')
        self.assertEqual(publish.account('tiktok')['state'], 'ok')

    def test_pc_only_build_cannot_go_to_server(self):
        publish.set_account('tiktok', 'server', state='ok', account='@srv', checkedAt=1, message='')
        meta = {'duration': 10, 'width': 1080, 'height': 1920}
        with self.assertRaisesRegex(ValueError, 'только на ПК'):
            publish.validate({'targets': {'tiktok': {'enabled': True, 'where': 'server'}}}, meta, 'pc')

    def test_warmup_on_server_is_taken_by_server_only(self):
        publish.set_account('tiktok', 'server', state='ok', account='@srv', checkedAt=1, message='')
        warmup.set_config('tiktok', {'enabled': True, 'where': 'server'})
        session = warmup.start('tiktok', now=1000)
        self.assertEqual(session['where'], 'server')
        self.assertIsNone(publish.claim('PC', now=1001))
        task = publish.claim('Сервер', now=1001, where='server')
        self.assertEqual((task['kind'], task['where']), ('warmup', 'server'))
        warmup.set_config('tiktok', {'where': 'pc'})
        with self.assertRaisesRegex(ValueError, 'уже идёт'):
            warmup.start('tiktok')

    def test_server_reports_use_the_same_answers_as_the_agent_api(self):
        """Сеанс уже не актуален — браузер сервера получает 404, как агент по HTTP, и останавливается."""
        import urllib.error
        api = server_browser.LocalApi()
        for path in ('/api/agent/warmup/' + 'a' * 24 + '/progress', '/api/agent/publish/' + 'b' * 24 + '/tiktok/progress',
                     '/api/agent/publish/command/' + 'c' * 16, '/api/agent/unknown'):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as caught:
                api.json('POST', path, {})
            self.assertEqual(caught.exception.code, 404)
        reporter = agent.Reporter(api, '/api/agent/warmup/' + 'a' * 24 + '/progress', 3600)
        self.addCleanup(reporter.close)
        reporter.ping()
        self.assertTrue(reporter.cancelled)
        with patch.object(agent.time, 'sleep') as pause:
            self.assertIsNone(reporter.post('/api/agent/warmup/' + 'a' * 24 + '/done', {}))
        pause.assert_not_called()  # итог никому не нужен — без пяти повторов с паузами

    def test_lost_server_browser_is_named_in_the_session(self):
        publish.set_account('tiktok', 'server', state='ok', account='@srv', checkedAt=1, message='')
        warmup.set_config('tiktok', {'enabled': True, 'where': 'server'})
        warmup.start('tiktok', now=1000)
        warmup.claim('Сервер', now=1000, where='server')
        warmup.tick(now=1000 + warmup.LEASE + 5)
        lost = warmup.status(now=1200)['accounts']['tiktok']['sessions'][0]
        self.assertEqual(lost['status'], 'error')
        self.assertIn('Браузер сервера перестал отвечать', lost['message'])

    def test_missing_browser_fails_the_task_with_instructions(self):
        publish.set_account('tiktok', 'server', state='ok', account='@srv', checkedAt=1, message='')
        warmup.set_config('tiktok', {'enabled': True, 'where': 'server'})
        session = warmup.start('tiktok', now=time.time())
        missing = browser_runtime.DependencyMissing('Не установлен Python-пакет Playwright', ['python3 -m pip install playwright'])
        with patch.object(browser_runtime, 'ensure', side_effect=missing):
            self.assertTrue(server_browser.step())
        done = warmup.status()['accounts']['tiktok']['sessions'][0]
        self.assertEqual((done['id'], done['status']), (session['id'], 'error'))
        self.assertIn('Как исправить: python3 -m pip install playwright', done['message'])


@unittest.skipUnless(BROWSER and FFMPEG, 'нужны Chromium и FFmpeg')
class ServerBrowserRunTests(Base):
    """Настоящий браузер «сервера»: сессия с ПК импортируется, лента листается без ПК."""

    def setUp(self):
        super().setUp()
        import test_warmup
        self.Site = test_warmup.Site
        test_warmup.FeedTests.setUpClass.__func__(test_warmup.FeedTests)  # тот же фальшивый TikTok и ролик
        self.addCleanup(test_warmup.FeedTests.tearDownClass.__func__, test_warmup.FeedTests)
        base = test_warmup.FeedTests.base
        self.Site.events = []
        sites = {'tiktok': dict(agent.SITES['tiktok'], feed=base + '/feed?cookies=1', account=base + '/account')}
        for patcher in (patch.dict(agent.SITES, sites), patch.object(agent, 'HERE', self.tmp),
                        patch.dict(os.environ, {'STORY_SERVER_HEADLESS': '1', 'STORY_BROWSER_ARGS': '--no-sandbox --autoplay-policy=no-user-gesture-required'}),
                        patch.object(browser_runtime, 'ensure', return_value={'chromium': BROWSER, 'chrome': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_transferred_session_is_used_by_server_warmup(self):
        self.transfer()
        check = publish.claim('Сервер', where='server')
        publish.command_report(check['id'], {'final': True, 'state': 'ok', 'account': '@pc'})
        warmup.set_config('tiktok', {'enabled': True, 'where': 'server', 'duration': 5,
                                     'rules': {'skip': 100, 'half': 0, 'full': 0, 'halfPlus': 0}})
        session = warmup.start('tiktok')
        with warmup.LOCK:  # короткий сеанс для теста
            data = warmup._load()
            data['sessions'][-1]['duration'] = 12
            warmup._save(data)
        self.assertTrue(server_browser.step())
        done = warmup.status()['accounts']['tiktok']['sessions'][0]
        self.assertEqual((done['id'], done['status']), (session['id'], 'done'), done.get('message'))
        self.assertGreaterEqual(done['stats']['videos'], 2)
        cookies = [e['value'] for e in self.Site.events if e['kind'] == 'cookie']
        self.assertTrue(cookies and 'sessionid=from-pc' in cookies[0], 'браузер сервера отправил cookies, перенесённые с ПК')
        self.assertFalse(publish.server_session_file('tiktok').exists(), 'после импорта сессия живёт в профиле сервера')
        self.assertTrue((publish.server_profiles_dir() / 'tiktok').is_dir())


class DependencyTests(unittest.TestCase):
    def setUp(self):
        browser_runtime.STATE.update(status='unknown', checkedAt=0, chrome='', chromium='')

    def test_installs_playwright_and_chromium_when_missing(self):
        versions = iter(['', browser_runtime.PLAYWRIGHT_VERSION])
        probes = iter([('', 'Chromium для Playwright не скачан'), ('/browsers/chromium', '')])
        calls = []
        with patch.object(browser_runtime, 'playwright_version', side_effect=lambda: next(versions)), \
                patch.object(browser_runtime, 'probe_chromium', side_effect=lambda log=None: next(probes)), \
                patch.object(browser_runtime, 'install_playwright', side_effect=lambda log=None: calls.append('pip')), \
                patch.object(browser_runtime, 'install_chromium', side_effect=lambda log=None: calls.append('chromium')):
            state = browser_runtime.ensure(log=lambda text: None)
        self.assertEqual(calls, ['pip', 'chromium'])
        self.assertEqual((state['status'], state['chromium']), ('ok', '/browsers/chromium'))
        self.assertTrue(browser_runtime.summary()['ok'])

    def test_clear_message_when_install_is_impossible(self):
        failure = browser_runtime.DependencyMissing('Для установки системных пакетов браузера нужны права администратора',
                                                    ['sudo python3 -m playwright install-deps chromium'])
        with patch.object(browser_runtime, 'playwright_version', return_value=browser_runtime.PLAYWRIGHT_VERSION), \
                patch.object(browser_runtime, 'probe_chromium', return_value=('', 'libnss3.so: cannot open shared object file')), \
                patch.object(browser_runtime, 'install_system_libs', side_effect=failure), \
                patch.object(browser_runtime, 'WINDOWS', False):
            with self.assertRaises(browser_runtime.DependencyMissing) as caught:
                browser_runtime.ensure(log=lambda text: None)
        self.assertIn('install-deps chromium', caught.exception.text())
        summary = browser_runtime.summary()
        self.assertEqual(summary['status'], 'error')
        self.assertTrue(summary['fix'])

    def test_without_install_only_reports(self):
        with patch.object(browser_runtime, 'playwright_version', return_value=''):
            with self.assertRaises(browser_runtime.DependencyMissing) as caught:
                browser_runtime.ensure(install=False)
        self.assertIn(f'playwright=={browser_runtime.PLAYWRIGHT_VERSION}', caught.exception.text())

    def test_server_export_reports_missing_browser_clearly(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        missing = browser_runtime.DependencyMissing('Не установлен Python-пакет Playwright', ['python3 -m pip install playwright'])
        with patch.object(video_export, 'FOLDER', tmp), patch.object(threading.Thread, 'start'):
            from unittest.mock import MagicMock
            api = MagicMock()
            api.store.one.return_value = {'html': '<html></html>', 'part': 1}
            job = video_export.start(api, 7, {'animationId': 9, 'duration': 1, 'cues': []})
            with patch.object(browser_runtime, 'ensure', side_effect=missing):
                video_export.run(job['id'])
            saved = video_export.read(job['id'])
        self.assertEqual(saved['status'], 'error')
        self.assertIn('Как исправить: python3 -m pip install playwright', saved['message'])
        self.assertNotIn("No module named", saved['message'])


if __name__ == '__main__':
    unittest.main()
