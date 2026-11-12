"""Рендер на ПК: ключ компьютера, выдача задания, прогресс, итог без загрузки MP4 на сервер, пакет агента."""
import http.client
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import wave
import zipfile
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import agent_hub
import app
import auth
import video_export as video

CANVAS_HTML = '''<!doctype html><html><head></head><body><canvas width="540" height="960"></canvas><script>
const g=document.querySelector('canvas').getContext('2d');
window.STA_RENDER=t=>{g.setTransform(1,0,0,1,0,0);g.fillStyle='#123';g.fillRect(0,0,540,960);
g.fillStyle='red';g.fillRect(30+t*400,300,70,70);};</script></body></html>'''


def tone(path, seconds=.2):
    with wave.open(str(path), 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(48000)
        out.writeframes(b''.join(struct.pack('<h', (i * 37) % 2000 - 1000) for i in range(int(48000 * seconds))))


def mp4(path, frames, size='1080x1920', audio=True):
    command = ['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', f'color=c=blue:s={size}:r=60']
    if audio:
        command += ['-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-c:a', 'aac', '-shortest']
    command += ['-frames:v', str(frames), '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(path)]
    subprocess.run(command, check=True, capture_output=True)


class AgentCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for target, name, value in ((video, 'FOLDER', root / 'exports'), (agent_hub, 'TOKEN_PATH', root / 'agent.json')):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        state = patch.dict(agent_hub.STATE, {'lastSeen': 0.0, 'info': {}})
        state.start()
        self.addCleanup(state.stop)
        env = patch.dict(os.environ, {'MYPWD': 'test-password'})
        env.start()
        self.addCleanup(env.stop)

    def job(self, status='waiting', target='pc', total=30, since=0.0):
        jid = os.urandom(12).hex()
        folder = video.folder(jid)
        folder.mkdir(parents=True)
        (folder / 'animation.html').write_text(CANVAS_HTML)
        (folder / 'input.json').write_text(json.dumps({'duration': total / 60, 'tracks': [], 'cues': [], 'timeMap': [], 'part': 4}))
        tone(folder / 'mix.wav')
        (folder / 'job.json').write_text(json.dumps({'id': jid, 'storyId': 7, 'animationId': 9, 'part': 4, 'target': target,
                                                    'status': status, 'totalFrames': total, 'completedFrames': 0,
                                                    'waitingSince': since, 'createdAt': since}))
        return jid


class AgentHubTests(AgentCase):
    def test_key_is_created_checked_and_regenerated(self):
        self.assertEqual(agent_hub.token(), '')
        self.assertFalse(agent_hub.check('Bearer anything'))
        first = agent_hub.token(create=True)
        self.assertTrue(agent_hub.check('Bearer ' + first))
        self.assertFalse(agent_hub.check(first))
        second = agent_hub.token(regenerate=True)
        self.assertNotEqual(first, second)
        self.assertFalse(agent_hub.check('Bearer ' + first))
        self.assertTrue(agent_hub.check('Bearer ' + second))

    def test_heartbeat_hands_out_oldest_waiting_job_once(self):
        newer, older = self.job(since=20), self.job(since=10)
        self.job(target='server', status='queued')
        info = {'name': 'HOME-PC', 'cpu': 16, 'workers': 8, 'protocol': agent_hub.PROTOCOL}
        reply = agent_hub.heartbeat(info)
        self.assertEqual(reply['job']['id'], older)
        self.assertEqual(reply['job']['filename'], 'story-7-part4-1080p60.mp4')
        self.assertEqual(video.read(older)['status'], 'running')
        self.assertIn('HOME-PC', video.read(older)['message'])
        busy = agent_hub.heartbeat({**info, 'busy': older})
        self.assertIsNone(busy['job'])
        self.assertEqual(video.read(newer)['status'], 'waiting')
        status = agent_hub.status()
        self.assertTrue(status['online'])
        self.assertEqual((status['busy'], status['waiting'], status['info']['cpu']), (older, 1, 16))

    def test_outdated_agent_is_rejected(self):
        self.job()
        reply = agent_hub.heartbeat({'name': 'PC', 'protocol': 0})
        self.assertFalse(reply['ok'])
        self.assertIn('Настроить компьютер', reply['error'])

    def test_progress_extends_lease_and_reports_cancel(self):
        jid = self.job()
        agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL})
        video.update(jid, leaseAt=0)
        reply = agent_hub.progress(jid, {'completedFrames': 999, 'message': 'ПК: Собираем видео · 45%', 'renderFps': 120.5})
        self.assertFalse(reply['cancel'])
        job = video.read(jid)
        self.assertEqual((job['completedFrames'], job['renderFps']), (30, 120.5))
        self.assertGreater(job['leaseAt'], time.time() - 5)
        video.update(jid, status='cancelled')
        self.assertTrue(agent_hub.progress(jid, {'completedFrames': 1})['cancel'])

    def test_silent_pc_is_interrupted_and_can_finish_on_server(self):
        jid = self.job()
        agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL})
        video.update(jid, leaseAt=time.time() - video.PC_LEASE - 1)
        self.assertEqual(agent_hub.expire(video.read(jid))['status'], 'interrupted')
        with patch.object(threading.Thread, 'start'):
            job = video.resume(jid, 'server')
        self.assertEqual((job['status'], job['target']), ('queued', 'server'))

    def test_waiting_job_can_be_handed_to_server_but_not_claimed_twice(self):
        jid = self.job()
        with self.assertRaises(ValueError):
            video.resume(jid, 'pc')
        with patch.object(threading.Thread, 'start'):
            job = video.resume(jid, 'server')
        self.assertEqual((job['status'], job['target']), ('queued', 'server'))
        self.assertIsNone(agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL})['job'])

    def test_restart_keeps_pc_jobs_but_interrupts_server_jobs(self):
        waiting, running, server = self.job(), self.job(status='running'), self.job(status='running', target='server')
        video.restore()
        self.assertEqual([video.read(j)['status'] for j in (waiting, running, server)], ['waiting', 'running', 'interrupted'])

    def test_done_report_keeps_video_only_on_pc(self):
        jid = self.job(total=30)
        agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL})
        with self.assertRaises(ValueError):
            agent_hub.complete(jid, {'path': 'C:\\Videos\\x.mp4', 'frames': 29})
        self.assertEqual(video.read(jid)['status'], 'running')
        job = agent_hub.complete(jid, {'path': 'C:\\Users\\me\\Videos\\StoryStudio\\story-7-part4-1080p60.mp4',
                                       'file': 'story-7-part4-1080p60.mp4', 'size': 12345, 'frames': 30})
        self.assertEqual((job['status'], job['url'], job['completedFrames'], job['savedOn']), ('done', None, 30, 'pc'))
        self.assertEqual(job['savedPath'], 'C:\\Users\\me\\Videos\\StoryStudio\\story-7-part4-1080p60.mp4')
        self.assertIn('компьютере', job['message'])
        self.assertEqual(list(video.FOLDER.glob('*.mp4')), [])
        # В папке задания не остаётся звука и анимации — только job.json.
        self.assertEqual(sorted(p.name for p in video.folder(jid).iterdir()), ['job.json'])
        with self.assertRaises(LookupError):
            agent_hub.complete(jid, {'frames': 30})

    def test_legacy_upload_is_discarded_not_stored(self):
        jid = self.job(total=30)
        agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL})
        data = os.urandom(4096)
        job = agent_hub.receive(jid, len(data), BytesIO(data))
        self.assertEqual((job['status'], job['url'], job['savedOn']), ('done', None, 'pc'))
        self.assertEqual(list(video.FOLDER.glob('**/*.mp4')), [])

    def test_outdated_agent_version_updates_before_taking_a_job(self):
        jid = self.job()
        reply = agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL, 'version': 'old000000000'})
        self.assertTrue(reply['ok'])
        self.assertIsNone(reply['job'])
        self.assertEqual(video.read(jid)['status'], 'waiting')
        reply = agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL, 'version': agent_hub.agent_version()})
        self.assertEqual(reply['job']['id'], jid)

    def test_connected_pc_is_remembered_for_quick_start(self):
        agent_hub.token(create=True)
        self.assertFalse(agent_hub.status()['connectedBefore'])
        agent_hub.heartbeat({'name': 'HOME-PC', 'protocol': agent_hub.PROTOCOL})
        agent_hub.STATE.update(lastSeen=0.0, info={})  # сервер перезапустился
        status = agent_hub.status()
        self.assertTrue(status['connectedBefore'])
        self.assertEqual(status['info']['name'], 'HOME-PC')
        self.assertEqual(status['quickStart'], 'cd /d "%USERPROFILE%\\StoryStudioRender" && start-agent.bat')
        agent_hub.token(regenerate=True)
        self.assertFalse(agent_hub.status()['connectedBefore'])

    def test_server_result_is_temporary(self):
        jid = self.job(target='server', status='running')
        video.result_path(jid).write_bytes(b'mp4')
        job = video.finish(jid, 'Готово')
        self.assertEqual(job['url'], f'/api/exports/{jid}.mp4')
        self.assertGreater(job['expiresAt'], time.time())
        self.assertEqual(sorted(p.name for p in video.folder(jid).iterdir()), ['job.json'])
        stray = video.FOLDER / 'legacy-export-abc.mp4'
        stray.write_bytes(b'old')
        self.assertEqual(video.prune(), 1)
        self.assertFalse(stray.exists())
        self.assertTrue(video.result_path(jid).is_file())
        self.assertEqual(video.prune(now=time.time() + video.SERVER_KEEP + 1), 1)
        self.assertFalse(video.result_path(jid).exists())
        self.assertIsNone(video.read(jid)['url'])

    def test_running_server_render_is_not_pruned(self):
        jid = self.job(target='server', status='running')
        video.result_path(jid).write_bytes(b'partial')
        video.prune()
        self.assertTrue(video.result_path(jid).is_file())

    def test_bundle_and_package_contents(self):
        jid = self.job()
        with self.assertRaises(LookupError):
            agent_hub.bundle(jid)
        agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL})
        with zipfile.ZipFile(BytesIO(agent_hub.bundle(jid))) as archive:
            self.assertEqual(sorted(archive.namelist()), ['animation.html', 'input.json', 'job.json', 'mix.wav',
                                                          'web/export-runtime.js',
                                                          'web/fonts/story-sans-500.woff', 'web/fonts/story-sans-700.woff',
                                                          'web/fonts/story-serif-500.woff', 'web/fonts/story-serif-700.woff',
                                                          'web/studio-runtime.js'])
        with zipfile.ZipFile(BytesIO(agent_hub.package('http://192.168.1.5:8760/'))) as archive:
            names = set(archive.namelist())
            config = json.loads(archive.read('agent.json'))
            bat = archive.read('start-agent.bat').decode()
            requirements = archive.read('requirements-agent.txt').decode()
            readme = archive.read('README.txt').decode()
        self.assertTrue({'render_agent.py', 'video_export.py', 'shorts.py', 'publish_agent.py', 'README.txt'} <= names)
        self.assertEqual(set(agent_hub.AGENT_FILES), {'render_agent.py', 'video_export.py', 'shorts.py', 'publish_agent.py', 'browser_runtime.py'})
        self.assertIn(agent_hub.QUICK_START, readme)
        self.assertIn('\r\n', readme)
        self.assertNotIn('загружаются в приложение', readme)
        self.assertEqual(config['server'], 'http://192.168.1.5:8760')
        self.assertTrue(agent_hub.check('Bearer ' + config['token']))
        self.assertIn('\r\n', bat)
        self.assertIn('render_agent.py', bat)
        self.assertIn('playwright==1.64.1', requirements)
        self.assertEqual(len(agent_hub.agent_version()), 12)

    def test_failure_is_shown_to_user(self):
        jid = self.job()
        agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL})
        job = agent_hub.fail(jid, {'message': 'Нет FFmpeg'})
        self.assertEqual((job['status'], job['message']), ('error', 'Ошибка на компьютере: Нет FFmpeg'))


class SelfUpdateTests(AgentCase):
    """Самообновление агента: версия установленного агента обязана совпасть с версией сервера,
    иначе агент обновляется по кругу («Агент обновлён до версии сервера, перезапуск…» без конца)."""

    def install(self, folder):
        with zipfile.ZipFile(BytesIO(agent_hub.package('http://server:8760'))) as archive:
            archive.extractall(folder)

    def test_installed_agent_reports_the_version_of_the_server(self):
        import render_agent
        self.assertIs(agent_hub.AGENT_FILES, render_agent.FILES)  # один список файлов на сервер и на агента
        folder = Path(self.tmp.name) / 'pc'
        self.install(folder)
        for name in render_agent.FILES:
            self.assertTrue((folder / name).is_file(), f'{name} входит в версию, значит должен быть в архиве агента')
        with patch.object(render_agent, 'HERE', folder):
            self.assertEqual(render_agent.version(), agent_hub.agent_version())
        # Сервер отдаёт такому агенту задание сразу, без «сначала обновись».
        jid = self.job()
        with patch.object(render_agent, 'HERE', folder):
            reply = agent_hub.heartbeat({'name': 'PC', 'protocol': agent_hub.PROTOCOL, 'version': render_agent.version()})
        self.assertEqual(reply['job']['id'], jid)

    def test_update_replaces_only_changed_files_and_restarts_once(self):
        import render_agent
        folder = Path(self.tmp.name) / 'pc'
        self.install(folder)
        (folder / 'agent.json').write_text('{"server": "http://mine", "token": "mine"}')
        (folder / 'shorts.py').write_text('# старая версия\n')
        bat = folder / 'start-agent.bat'
        os.utime(bat, (1000, 1000))
        api = MagicMock()
        api.call.return_value = agent_hub.package('http://server:8760')
        target = agent_hub.agent_version()
        with patch.object(render_agent, 'HERE', folder), patch.object(render_agent, 'UPDATE_STATE', folder / 'update-state.json'):
            self.assertNotEqual(render_agent.version(), target)
            self.assertFalse(render_agent.update_stuck(target))
            with self.assertRaises(SystemExit) as stop:
                render_agent.self_update(api, target)
            self.assertEqual(stop.exception.code, render_agent.UPDATE_EXIT)
            self.assertEqual(render_agent.version(), target)  # после перезапуска обновляться больше не нужно
            # start-agent.bat выполняется в эту минуту: одинаковый файл не переписывается; настройки ПК не трогаются.
            self.assertEqual(bat.stat().st_mtime, 1000)
            self.assertEqual(json.loads((folder / 'agent.json').read_text())['token'], 'mine')
            # Предохранитель: если версии всё же не совпали, второе обновление до той же версии сразу не начинается.
            self.assertTrue(render_agent.update_stuck(target))
            self.assertFalse(render_agent.update_stuck('другая-версия'))
            self.assertFalse(render_agent.update_stuck(target, now=time.time() + render_agent.UPDATE_RETRY + 1))

    def test_agent_does_not_update_in_a_loop_when_versions_never_match(self):
        """Агент, чья версия не совпадает с сервером и после обновления, не уходит в бесконечный перезапуск."""
        import render_agent
        folder = Path(self.tmp.name) / 'pc'
        self.install(folder)
        beats = []

        class Api:
            server = 'http://server:8760'

            def __init__(self, *args):
                pass

            def json(self, method, path, body=None, **options):
                beats.append(body.get('version'))
                if len(beats) > 2:
                    raise KeyboardInterrupt  # тест: останавливаем агента после трёх обращений
                return {'ok': True, 'agentVersion': 'never-matches', 'job': None}

            def call(self, method, path, **options):
                return agent_hub.package('http://server:8760')

        patches = [patch.object(render_agent, 'HERE', folder), patch.object(render_agent, 'CONFIG', folder / 'agent.json'),
                   patch.object(render_agent, 'JOBS', folder / 'jobs'), patch.object(render_agent, 'UPDATE_STATE', folder / 'update-state.json'),
                   patch.object(render_agent, 'Api', Api), patch.object(render_agent, 'browser_ready', return_value=None),
                   patch.object(render_agent, 'say'), patch.object(render_agent.time, 'sleep'),
                   patch.object(render_agent.shutil, 'which', return_value='ffmpeg')]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        with self.assertRaises(SystemExit) as first:   # первый запуск: версии разные — обновляемся
            render_agent.main()
        self.assertEqual(first.exception.code, render_agent.UPDATE_EXIT)
        beats.clear()
        with self.assertRaises(KeyboardInterrupt):     # после перезапуска: версии снова разные — ждём, а не обновляемся
            render_agent.main()
        self.assertEqual(len(beats), 3)


class RoutesTests(AgentCase):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=30)
        data = json.dumps(body).encode() if body is not None else None
        connection.request(method, path, body=data, headers={'Content-Type': 'application/json', **(headers or {})})
        response = connection.getresponse()
        payload = response.read()
        connection.close()
        return response, payload

    def test_agent_routes_need_computer_key(self):
        key = agent_hub.token(create=True)
        self.assertEqual(self.request('POST', '/api/agent/heartbeat', {})[0].status, 401)
        self.assertEqual(self.request('POST', '/api/agent/heartbeat', {}, {'Authorization': 'Bearer wrong'})[0].status, 401)
        response, payload = self.request('POST', '/api/agent/heartbeat', {'name': 'PC', 'protocol': agent_hub.PROTOCOL},
                                         {'Authorization': 'Bearer ' + key})
        self.assertEqual(response.status, 200)
        self.assertTrue(json.loads(payload)['ok'])
        # Ключ компьютера не открывает остальное приложение.
        self.assertEqual(self.request('GET', '/api/settings', headers={'Authorization': 'Bearer ' + key})[0].status, 401)

    def test_status_and_key_need_session(self):
        self.assertEqual(self.request('GET', '/api/agent/status')[0].status, 401)
        cookie = {'Cookie': f'{auth.SESSION_COOKIE}={auth.make_token()}'}
        response, payload = self.request('GET', '/api/agent/status', headers=cookie)
        self.assertEqual((response.status, json.loads(payload)['online']), (200, False))
        response, payload = self.request('POST', '/api/agent/token', {}, cookie)
        self.assertTrue(agent_hub.check('Bearer ' + json.loads(payload)['token']))

    def test_server_mp4_is_deleted_after_full_download(self):
        cookie = {'Cookie': f'{auth.SESSION_COOKIE}={auth.make_token()}'}
        jid = self.job(target='server', status='running')
        video.result_path(jid).write_bytes(b'x' * 5000)
        video.finish(jid, 'Готово')
        response, payload = self.request('GET', f'/api/exports/{jid}.mp4', headers={**cookie, 'Range': 'bytes=0-99'})
        self.assertEqual((response.status, len(payload)), (206, 100))
        self.assertTrue(video.result_path(jid).is_file(), 'Частичный запрос не удаляет файл')
        response, payload = self.request('GET', f'/api/exports/{jid}.mp4', headers=cookie)
        self.assertEqual((response.status, len(payload)), (200, 5000))
        self.assertIn('attachment', response.getheader('Content-Disposition'))
        for _ in range(50):
            if not video.result_path(jid).exists() and video.read(jid).get('url') is None:
                break
            time.sleep(.05)
        self.assertFalse(video.result_path(jid).exists())
        self.assertIsNone(video.read(jid)['url'])
        self.assertEqual(self.request('GET', f'/api/exports/{jid}.mp4', headers=cookie)[0].status, 410)
        self.assertEqual(self.request('POST', '/api/exports/legacy', {}, cookie)[0].status, 404)

    def test_package_uses_page_origin(self):
        key = agent_hub.token(create=True)
        response, payload = self.request('GET', '/api/agent/package?server=https://studio.example.com',
                                         headers={'Authorization': 'Bearer ' + key})
        self.assertEqual((response.status, response.getheader('Content-Type')), (200, 'application/zip'))
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            self.assertEqual(json.loads(archive.read('agent.json'))['server'], 'https://studio.example.com')
        response, payload = self.request('GET', '/api/agent/package?server=javascript:alert(1)',
                                         headers={'Authorization': 'Bearer ' + key, 'Host': 'home:8760'})
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            self.assertEqual(json.loads(archive.read('agent.json'))['server'], 'http://home:8760')

    def test_page_addresses_open_the_app(self):
        response, _ = self.request('GET', '/p/3/animation?part=2')
        self.assertEqual((response.status, response.getheader('Location')), (302, '/login?next=%2Fp%2F3%2Fanimation%3Fpart%3D2'))
        self.assertEqual(self.request('GET', '/server/app.py')[0].getheader('Location'), '/login')
        cookie = {'Cookie': f'{auth.SESSION_COOKIE}={auth.make_token()}'}
        # У каждого раздела настроек свой адрес: /settings/service, /voice, /computer, /accounts.
        for path in ('/projects', '/settings', '/settings/accounts', '/settings/computer/', '/p/3', '/p/3/animation', '/p/12/music/'):
            response, payload = self.request('GET', path, headers=cookie)
            self.assertEqual(response.status, 200, path)
            self.assertIn(b'id="app"', payload)
        response, _ = self.request('GET', '/settings/accounts')
        self.assertEqual(response.getheader('Location'), '/login?next=%2Fsettings%2Faccounts')
        self.assertEqual(self.request('GET', '/settings/accounts/extra', headers=cookie)[0].status, 404)
        self.assertEqual(self.request('GET', '/p/3/../../server/app.py', headers=cookie)[0].status, 404)


class PartFourTests(unittest.TestCase):
    def test_animation_details_and_music_routes_accept_part_four(self):
        handler = object.__new__(app.Handler)
        handler.body_json = MagicMock(return_value={'details': 'Крупный план'})
        handler.ok, handler.fail = MagicMock(), MagicMock()
        store = MagicMock()
        store.lock = threading.RLock()
        with patch.object(app, 'store', store), patch.object(app, 'story_row', return_value={'settings_json': '{}'}), \
                patch.object(app, 'get_settings', return_value={}):
            handler.api_post('/api/stories/1/animation-details/4')
        handler.ok.assert_called_once()
        self.assertEqual(json.loads(store.x.call_args.args[1][0])['animationDetails'], {'4': 'Крупный план'})

    def test_music_from_part_four_is_mixed_into_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'server' / 'generated_audio' / '7' / '4' / 'abc'
            source.mkdir(parents=True)
            tone(source / 'music.wav', 1)
            with patch.object(video, 'ROOT', root), patch.object(video, 'FOLDER', root / 'exports'):
                jid = os.urandom(12).hex()
                video.folder(jid).mkdir(parents=True)
                (video.folder(jid) / 'job.json').write_text(json.dumps({'id': jid, 'storyId': 7, 'status': 'running'}))
                url = '/api/stories/7/audio-files/7/4/abc/music.wav'
                video.mix_audio(jid, {'duration': 1, 'part': 4, 'tracks': [], 'audioProject': {
                    'variants': [{'id': 'm', 'audioUrl': url}], 'selected': 'm', 'musicVolume': .5}})
                self.assertTrue((video.folder(jid) / 'mix.wav').is_file())
                with self.assertRaises(ValueError):
                    video.mix_audio(jid, {'duration': 1, 'part': 3, 'tracks': [], 'audioProject': {
                        'variants': [{'id': 'm', 'audioUrl': url}], 'selected': 'm'}})


@unittest.skipUnless(os.environ.get('RUN_VIDEO_EXPORT_TESTS'), 'requires Chromium and FFmpeg')
class AgentEndToEndTests(AgentCase):
    """Настоящий агент против настоящего HTTP-сервера: задание → кадры на «ПК» → MP4 → проверка → готово."""

    def test_pc_render_through_http(self):
        import render_agent
        server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        api = MagicMock()
        api.store.one.return_value = {'html': CANVAS_HTML, 'part': 1}
        with patch.object(video, 'CHUNK', 10):
            job = video.start(api, 7, {'animationId': 9, 'duration': .5, 'cues': [], 'target': 'pc'})
            for _ in range(100):
                if video.read(job['id'])['status'] == 'waiting':
                    break
                time.sleep(.1)
            self.assertEqual(video.read(job['id'])['status'], 'waiting', video.read(job['id']).get('message'))
            client = render_agent.Api(f'http://127.0.0.1:{server.server_address[1]}', agent_hub.token(create=True))
            reply = client.json('POST', '/api/agent/heartbeat', {'name': 'TEST-PC', 'protocol': render_agent.PROTOCOL})
            out = Path(self.tmp.name) / 'videos'
            with patch.object(render_agent, 'JOBS', Path(self.tmp.name) / 'agent-jobs'):
                render_agent.process(client, reply['job'], 3, out)
        done = video.read(job['id'])
        self.assertEqual(done['status'], 'done', done.get('message'))
        self.assertIn('TEST-PC', done['message'])
        self.assertIsNone(done['url'])
        self.assertEqual(list(video.FOLDER.glob('**/*.mp4')), [], 'MP4 не должен попадать на сервер')
        self.assertEqual([p.name for p in out.iterdir()], ['story-7-part1-1080p60.mp4'])
        self.assertEqual(done['savedPath'], str(out / 'story-7-part1-1080p60.mp4'))


@unittest.skipUnless(os.environ.get('RUN_VIDEO_EXPORT_TESTS'), 'requires Chromium and FFmpeg')
class ParallelDeterminismTests(unittest.TestCase):
    """Кадры не зависят от числа потоков: каждый кадр N рисуется для времени N/60."""

    def render(self, root, workers, force_png=False):
        target = Path(root) / f'w{workers}-{int(force_png)}'
        target.mkdir()
        (target / 'animation.html').write_text(CANVAS_HTML)
        tone(target / 'mix.wav', .5)
        payload = {'duration': .5, 'tracks': [], 'cues': [], 'timeMap': [], 'part': 1,
                   'subtitles': {'enabled': True, 'cues': [{'start': 0, 'end': .5, 'text': 'Одинаково на сервере и ПК'}]}}
        original = video._Renderer.open

        def open_png(renderer, playwright):
            original(renderer, playwright)
            renderer.direct = False
        with patch.object(video, 'CHUNK', 10), (patch.object(video._Renderer, 'open', open_png) if force_png else nullcontext()):
            engine = video.render_frames(target, payload, 30, runtime_dir=video.ROOT / 'web', workers=workers)
            output = video.encode_final(target, 30, engine, target / 'out.mp4')
        video.verify_output(output, 30)
        return engine, output

    @staticmethod
    def frame_hashes(output):
        frames = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(output), '-map', '0:v', '-f', 'framemd5', '-']).decode()
        return [line.rsplit(',', 1)[1].strip() for line in frames.splitlines() if not line.startswith('#')]

    def test_subtitles_use_embedded_fonts_in_export_page(self):
        from playwright.sync_api import sync_playwright
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            (target / 'animation.html').write_text(CANVAS_HTML)
            runtime = video.ROOT / 'web'
            fonts = {path.name: path.read_bytes() for path in (runtime / 'fonts').glob('*.woff')}
            renderer = video._Renderer(0, video.page_html(target, runtime), (runtime / 'studio-runtime.js').read_text(),
                                       {'duration': .5, 'cues': [], 'timeMap': []}, lambda *_: None, fonts)
            with sync_playwright() as playwright:
                try:
                    renderer.open(playwright)
                    loaded = renderer.page.evaluate('''() => [...document.fonts].filter(f => f.status === 'loaded')
                        .map(f => f.family.replace(/"/g, '') + ' ' + f.weight).sort()''')
                finally:
                    renderer.close()
        self.assertEqual(loaded, ['Story Sans 500', 'Story Sans 700', 'Story Serif 500', 'Story Serif 700'])

    def test_lossless_path_is_bit_identical_with_parallel_workers(self):
        with tempfile.TemporaryDirectory() as tmp:
            outputs = [self.render(tmp, workers, force_png=True) for workers in (1, 3)]
            self.assertEqual({engine for engine, _ in outputs}, {'screenshot-png'})
            hashes = [self.frame_hashes(output) for _, output in outputs]
        self.assertEqual(len(hashes[0]), 30)
        self.assertEqual(hashes[0], hashes[1], 'Параллельный рендер должен давать те же кадры')

    def test_direct_path_gives_same_picture_with_parallel_workers(self):
        # Кодировщик H.264 в Chromium не побитово детерминирован даже между двумя
        # одинаковыми запусками, поэтому сравниваем картинку: PSNR ≥ 50 дБ — неотличимо глазом.
        with tempfile.TemporaryDirectory() as tmp:
            (_, single), (_, parallel) = (self.render(tmp, workers) for workers in (1, 3))
            self.assertEqual(len(self.frame_hashes(single)), len(self.frame_hashes(parallel)))
            report = subprocess.run(['ffmpeg', '-i', str(parallel), '-i', str(single), '-lavfi', 'psnr', '-f', 'null', '-'],
                                    capture_output=True, text=True, check=True).stderr
        match = re.search(r'PSNR .*? min:(inf|[\d.]+)', report)
        self.assertIsNotNone(match, report[-500:])
        self.assertGreaterEqual(float(match[1]), 50, 'Параллельный рендер должен давать ту же картинку')
