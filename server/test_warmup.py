"""Прогрев TikTok: настройки, расписание, автоотключение, сеансы на сервере и просмотр ленты агентом."""
import json
import random
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import publish
import publish_agent as agent
import warmup
from test_publish_agent import BROWSER, FFMPEG


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = patch.object(publish, 'FOLDER', self.tmp / 'publish')
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def login(channel='tiktok'):
        publish.set_account(channel, state='ok', account='@warm', checkedAt=time.time(), message='')

    @staticmethod
    def at(text, zone='Europe/Moscow'):
        return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(zone)).timestamp()


class ConfigTests(Base):
    def test_session_keeps_applied_rules_and_reports_action_warnings(self):
        self.login()
        warmup.set_config('tiktok', {'enabled': True, 'maxVideoDuration': 45, 'rules': {'like': 60, 'comment': 35}})
        session = warmup.start('tiktok', now=1000)
        task = warmup.claim('PC', now=1001)
        warmup.set_config('tiktok', {'maxVideoDuration': 20, 'rules': {'like': 0, 'comment': 0}})
        warning = 'Лайк не поставлен: не найдена кнопка у текущего ролика'
        warmup.progress(session['id'], {'warnings': [warning, warning], 'stats': {'videos': 2}}, now=1002)
        done = warmup.finish(session['id'], {'reason': 'Время вышло', 'stats': {'videos': 3}}, now=1003)
        self.assertEqual(done['rules'], task['rules'])
        self.assertEqual(done['rules']['like'], 60)
        self.assertEqual(task['limits']['maxVideoDuration'], 45)
        self.assertEqual(done['limits']['maxVideoDuration'], 45)
        self.assertEqual(done['warnings'], [warning])
        self.assertIn('Роликов: 3', done['message'])
        self.assertIn('Не все действия выполнены: ' + warning, done['message'])

    def test_defaults_and_validation(self):
        config = warmup.account_config('tiktok')
        self.assertFalse(config['enabled'])
        self.assertEqual(config['duration'], 30)
        saved = warmup.set_config('tiktok', {'enabled': True, 'duration': 45, 'timezone': 'Europe/Moscow',
                                             'schedule': {'enabled': True, 'times': ['21:05', '9:30', '14:00'], 'duration': 25}})
        self.assertEqual(saved['schedule']['times'], ['09:30', '14:00', '21:05'])
        self.assertEqual((saved['duration'], saved['timezone']), (45, 'Europe/Moscow'))
        self.assertEqual(warmup.account_config('tiktok')['schedule']['duration'], 25)
        self.assertFalse(warmup.account_config('tiktok2')['enabled'])  # у второго аккаунта свои настройки
        for bad in ({'duration': 2}, {'duration': 30.5}, {'schedule': {'times': ['10:00', '11:00', '12:00', '13:00']}},
                    {'schedule': {'times': ['25:00']}}, {'schedule': {'times': ['10:00', '10:00']}},
                    {'rules': {'like': 70, 'comment': 40}}, {'rules': {'skip': 0, 'half': 0, 'full': 0, 'halfPlus': 0}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                warmup.set_config('tiktok', bad)
        self.assertEqual(warmup.set_config('tiktok', {'timezone': 'Mars/Base'})['timezone'], 'UTC')
        with self.assertRaises(ValueError):
            warmup.set_config('youtube', {'enabled': True})

    def test_video_duration_limit_defaults_persists_and_validates_per_account(self):
        # Старый файл настроек без нового поля получает безопасное значение по умолчанию.
        warmup.path().parent.mkdir(parents=True)
        warmup.path().write_text(json.dumps({'accounts': {'tiktok': {'duration': 45}}}))
        self.assertEqual(warmup.account_config('tiktok')['maxVideoDuration'], 30)
        self.assertEqual(warmup.account_config('tiktok')['duration'], 45)
        for value in (1, 45, 3600):
            warmup.set_config('tiktok', {'maxVideoDuration': value})
            self.assertEqual(warmup.account_config('tiktok')['maxVideoDuration'], value)
            self.assertEqual(warmup.account_config('tiktok2')['maxVideoDuration'], 30)
        for value in (True, None, '30', 0, -1, 30.5, 3601, float('nan'), float('inf')):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'длительность ролика'):
                warmup.set_config('tiktok', {'maxVideoDuration': value})
        self.assertEqual(warmup.account_config('tiktok')['maxVideoDuration'], 3600)


class SessionTests(Base):
    def test_manual_start_needs_switch_and_login(self):
        with self.assertRaisesRegex(ValueError, 'включите'):
            warmup.start('tiktok')
        warmup.set_config('tiktok', {'enabled': True})
        with self.assertRaisesRegex(ValueError, 'войдите'):
            warmup.start('tiktok')
        self.login()
        session = warmup.start('tiktok', now=1000)
        self.assertEqual((session['status'], session['duration']), ('queued', 30 * 60))
        with self.assertRaisesRegex(ValueError, 'уже идёт'):
            warmup.start('tiktok')

    def test_agent_session_auto_shutoff_and_stop(self):
        warmup.set_config('tiktok', {'enabled': True, 'duration': 30, 'rules': {'like': 50, 'comment': 20}})
        self.login()
        session = warmup.start('tiktok', now=1000)
        task = publish.claim('PC', now=1001)  # прогрев идёт тем же каналом, что и публикации
        self.assertEqual((task['kind'], task['id'], task['platform'], task['channel']), ('warmup', session['id'], 'tiktok', 'tiktok'))
        self.assertEqual((task['seconds'], task['rules']['like'], task['rules']['comment']), (1800, 50, 20))
        reply = warmup.progress(session['id'], {'stats': {'videos': 3, 'likes': 1}, 'url': 'https://www.tiktok.com/@a/video/123'}, now=1100)
        self.assertFalse(reply['cancel'])
        # Автоотключение: через 30 минут сервер просит остановиться.
        reply = warmup.progress(session['id'], {'stats': {'videos': 70}}, now=1001 + 1800)
        self.assertEqual((reply['cancel'], reply['reason']), (True, 'Время вышло (автоотключение)'))
        done = warmup.finish(session['id'], {'reason': reply['reason'], 'stats': {'videos': 71, 'likes': 9, 'comments': 2}})
        self.assertEqual(done['status'], 'done')
        self.assertIn('Роликов: 71, лайков: 9, комментариев: 2', done['message'])
        # «Остановить» и выключатель.
        second = warmup.start('tiktok', now=5000)
        warmup.claim('PC', now=5001)
        warmup.stop('tiktok')
        self.assertTrue(warmup.progress(second['id'], {}, now=5010)['cancel'])
        self.assertEqual(warmup.finish(second['id'], {})['status'], 'stopped')
        third = warmup.start('tiktok', now=6000)
        warmup.set_config('tiktok', {'enabled': False})  # ещё в очереди — снимается сразу
        self.assertEqual(warmup.status(now=6001)['accounts']['tiktok']['sessions'][0]['status'], 'stopped')
        self.assertIsNone(warmup.claim('PC', now=6002))
        self.assertEqual(third['status'], 'queued')

    def test_publication_has_priority(self):
        warmup.set_config('tiktok', {'enabled': True})
        self.login()
        session = warmup.start('tiktok', now=1000)
        warmup.claim('PC', now=1001)
        with patch.object(publish, 'all_jobs', return_value=[{'status': 'running', 'targets': {'tiktok': {'status': 'waiting'}}}]):
            reply = warmup.progress(session['id'], {}, now=1010)
        self.assertTrue(reply['cancel'])
        self.assertIn('публикация', reply['reason'])

    def test_warmup_yields_only_to_work_for_the_same_browser(self):
        """Сеанс на сервере не останавливается из-за публикации, которая ждёт ПК, и наоборот."""
        publish.set_account('tiktok', 'server', state='ok', account='@srv', checkedAt=1, message='')
        warmup.set_config('tiktok', {'enabled': True, 'where': 'server'})
        session = warmup.start('tiktok', now=1000)
        self.assertEqual(warmup.claim('Сервер', now=1001, where='server')['id'], session['id'])
        waits = lambda where: [{'status': 'running', 'targets': {'youtube': {'status': 'waiting', 'where': where}}}]
        with patch.object(publish, 'all_jobs', return_value=waits('pc')):
            self.assertFalse(warmup.progress(session['id'], {}, now=1010)['cancel'])  # публикацию ждёт ПК, сервер свободен
        with patch.object(publish, 'all_jobs', return_value=waits('server')):
            reply = warmup.progress(session['id'], {}, now=1020)
        self.assertTrue(reply['cancel'])
        self.assertIn('браузер сервера', reply['reason'])
        warmup.finish(session['id'], {'reason': reply['reason']}, now=1030)
        # И наоборот: прогрев на ПК не уступает публикации, которая идёт в браузере сервера.
        self.login('tiktok2')
        warmup.set_config('tiktok2', {'enabled': True})
        second = warmup.start('tiktok2', now=2000)
        warmup.claim('PC', now=2001)
        with patch.object(publish, 'all_jobs', return_value=waits('server')):
            self.assertFalse(warmup.progress(second['id'], {}, now=2010)['cancel'])

    def test_login_and_check_commands_have_priority(self):
        """«Войти» / «Проверить» / «Перенести на сервер» не ждут конца сеанса: прогрев уступает браузер."""
        warmup.set_config('tiktok', {'enabled': True})
        self.login()
        self.login('youtube')
        session = warmup.start('tiktok', now=time.time())
        warmup.claim('PC')
        publish.set_account('youtube', 'server', state='ok', account='Канал', checkedAt=1, message='')
        publish.request_command('youtube', 'check', where='server')   # ждёт браузер сервера — ПК это не касается
        self.assertFalse(warmup.progress(session['id'], {})['cancel'])
        publish.request_command('youtube', 'check')                   # ждёт ПК, а он занят прогревом
        reply = warmup.progress(session['id'], {})
        self.assertTrue(reply['cancel'])
        self.assertIn('проверка аккаунта', reply['reason'])
        self.assertEqual(warmup.finish(session['id'], {'reason': reply['reason']})['status'], 'done')
        self.assertEqual(publish.claim('PC')['kind'], 'check')        # освободившийся ПК сразу берёт команду

    def test_lost_agent_and_expired_login(self):
        warmup.set_config('tiktok', {'enabled': True})
        self.login()
        session = warmup.start('tiktok', now=1000)
        warmup.claim('PC', now=1000)
        warmup.tick(now=1000 + warmup.LEASE + 5)
        lost = warmup.status(now=1200)['accounts']['tiktok']['sessions'][0]
        self.assertEqual(lost['status'], 'error')
        self.assertIn('Компьютер перестал отвечать', lost['message'])
        session = warmup.start('tiktok', now=2000)
        warmup.claim('PC', now=2000)
        warmup.finish(session['id'], {'reason': 'login', 'message': 'нет входа'}, failed=True, now=2010)
        self.assertEqual(publish.account('tiktok')['state'], 'expired')

    def test_schedule_runs_two_or_three_times_a_day_in_user_timezone(self):
        warmup.set_config('tiktok', {'enabled': True, 'timezone': 'Europe/Moscow',
                                     'schedule': {'enabled': True, 'times': ['09:00', '14:30', '21:00'], 'duration': 20}})
        self.login()
        self.assertEqual(warmup.tick(now=self.at('2026-11-12T08:59:00')), [])
        self.assertEqual(warmup.next_run(warmup.account_config('tiktok'), self.at('2026-11-12T08:59:00')), self.at('2026-11-12T09:00:00'))
        created = warmup.tick(now=self.at('2026-11-12T09:03:00'))
        self.assertEqual([(s['slot'], s['trigger'], s['duration']) for s in created], [('2026-11-12 09:00', 'schedule', 1200)])
        self.assertEqual(warmup.tick(now=self.at('2026-11-12T09:04:00')), [])  # слот уже запущен
        task = warmup.claim('PC', now=self.at('2026-11-12T09:05:00'))
        warmup.finish(task['id'], {'reason': 'Время вышло'}, now=self.at('2026-11-12T09:25:00'))
        self.assertEqual(warmup.tick(now=self.at('2026-11-12T14:20:00')), [])
        self.assertEqual(len(warmup.tick(now=self.at('2026-11-12T14:31:00'))), 1)
        # ПК не в сети: сеанс ждёт и через 2 часа помечается пропущенным, вечерний запуск не мешает.
        warmup.tick(now=self.at('2026-11-12T16:40:00'))
        sessions = warmup.status(now=self.at('2026-11-12T16:41:00'))['accounts']['tiktok']['sessions']
        self.assertEqual(sessions[0]['status'], 'missed')
        self.assertEqual(len(warmup.tick(now=self.at('2026-11-12T21:00:30'))), 1)
        # Выключенное расписание и выключенный прогрев ничего не запускают.
        warmup.set_config('tiktok', {'schedule': {'enabled': False}})
        self.assertIsNone(warmup.next_run(warmup.account_config('tiktok'), self.at('2026-11-13T08:00:00')))
        self.assertEqual(warmup.tick(now=self.at('2026-11-13T09:01:00')), [])


class CommentFailureTests(unittest.TestCase):
    def test_optional_comment_timeout_does_not_abort_watch_or_count_comment(self):
        run = Mock(warmup_warnings=[], reporter=None)
        field = Mock()
        field.fill.side_effect = TimeoutError('Locator.fill: Timeout 5000ms exceeded')
        run.find.return_value = field
        stats = {'likes': 0, 'comments': 0}
        plan = {'like': False, 'comment': True, 'commentAt': 0, 'seconds': 0}
        agent.watch(run, plan, stats, time.time() + 30, {}, 'https://www.tiktok.com/@a/video/123')
        self.assertEqual(stats, {'likes': 0, 'comments': 0})
        self.assertEqual(len(run.warmup_warnings), 1)
        self.assertIn('прогрев продолжается', run.warmup_warnings[0])
        run.page.keyboard.press.assert_not_called()

    def test_cancel_login_and_captcha_are_not_swallowed(self):
        for failure in (agent.Cancelled('stop'), agent.LoginNeeded('login'), agent.Fail('captcha')):
            with self.subTest(failure=type(failure).__name__):
                run = Mock(warmup_warnings=[], reporter=None)
                run.guard.side_effect = failure
                with self.assertRaises(type(failure)):
                    agent.warmup_comment(run, 'link')
                self.assertEqual(run.warmup_warnings, [])
        run = Mock(warmup_warnings=[], reporter=None)
        run.find.return_value.fill.side_effect = TimeoutError('timeout')
        run.guard.side_effect = [None, agent.Fail('captcha appeared during fill')]
        with self.assertRaisesRegex(agent.Fail, 'captcha appeared'):
            agent.warmup_comment(run, 'link')


class ReactionTests(unittest.TestCase):
    def reaction(self):
        run = Mock()
        run.page.url = 'https://www.tiktok.com/foryou'
        reaction = agent.WarmupReaction(run, 'comment', '123', 'Test')
        request = Mock(url='https://www.tiktok.com/api/comment/publish/?aweme_id=123&text=Test',
                       method='POST', post_data=None)
        response = request.response.return_value
        response.status, response.ok, response.headers = 200, True, {'content-type': 'application/json'}
        reaction.requested(request)
        return reaction, request, response

    def test_empty_http_200_is_not_accepted_and_records_body_size(self):
        reaction, request, response = self.reaction()
        response.body.return_value = b''
        reaction.finished(request)
        self.assertFalse(reaction.outcome['accepted'])
        self.assertEqual(reaction.outcome['httpStatus'], 200)
        self.assertEqual(reaction.outcome['bodyBytes'], 0)
        self.assertEqual(reaction.outcome['errorType'], 'JSONDecodeError')
        self.assertIn('пустой ответ', reaction.warning())

    def test_pending_response_is_not_published_as_a_rejection(self):
        reaction, request, response = self.reaction()
        def body():
            # Чтение тела отдаёт управление Playwright: основной цикл ещё не должен
            # видеть частичный accepted=False и преждевременно отклонять реакцию.
            self.assertEqual(reaction.outcome, {})
            return b'{"status_code":0,"comment":{"cid":"456","text":"Test"}}'
        response.body.side_effect = body
        reaction.finished(request)
        self.assertTrue(reaction.outcome['accepted'])
        self.assertEqual(reaction.outcome['commentId'], '456')


class PlanTests(unittest.TestCase):
    def test_long_video_skips_immediately_before_random_watch_and_reactions(self):
        for limit, duration in ((30, 30.001), (30, 31), (30, 7200), (10, 10.1), (60, 61)):
            with self.subTest(limit=limit, duration=duration):
                rng = Mock()
                plan = agent.plan_watch(duration, {'full': 100, 'comment': 100}, rng,
                                        max_video_duration=limit)
                self.assertEqual((plan['kind'], plan['seconds'], plan['duration']), ('skip', 0, duration))
                self.assertFalse(plan['like'] or plan['comment'])
                self.assertIsNone(plan['likeAt'])
                self.assertIsNone(plan['commentAt'])
                self.assertEqual(rng.mock_calls, [])
        rules = {'skip': 0, 'half': 0, 'full': 100, 'halfPlus': 0, 'like': 0, 'comment': 100}
        for limit in (30, 60):
            plan = agent.plan_watch(limit, rules, random.Random(1), max_video_duration=limit)
            self.assertEqual(plan['kind'], 'full')
            self.assertTrue(plan['comment'])
        self.assertEqual(agent.plan_watch(31)['seconds'], 0)  # старое задание без настройки

    def test_warmup_advances_long_video_without_watch_reactions_or_delay(self):
        for limits, duration in (({}, 31), ({'maxVideoDuration': 10}, 11)):
            with self.subTest(limits=limits):
                run = Mock()
                api = Api()
                task = {'id': 'b' * 24, 'seconds': 60, 'limits': limits,
                        'rules': {'skip': 0, 'full': 100, 'comment': 100}}
                with patch.object(agent, 'Browser'), patch.object(agent, 'Run', return_value=run), \
                        patch.object(agent, 'open_feed'), \
                        patch.object(agent, 'current_video', return_value={'duration': duration, 'key': 'long', 'url': 'video'}), \
                        patch.object(agent, 'watch') as watch, \
                        patch.object(agent, 'next_video', side_effect=agent.Cancelled('stop after skip')) as advance:
                    stats, failure = agent.warmup(api, task, {})
                self.assertIsNone(failure)
                self.assertEqual((stats['videos'], stats['skip'], stats['watchedSeconds']), (1, 1, 0))
                self.assertEqual((stats['likes'], stats['comments']), (0, 0))
                watch.assert_not_called()
                run.sleep.assert_not_called()
                run.page.evaluate.assert_not_called()
                advance.assert_called_once()

    def test_watch_plan_follows_the_rules(self):
        rng = random.Random(7)
        rules = {'skip': 30, 'half': 25, 'full': 25, 'halfPlus': 20, 'like': 40, 'comment': 15}
        plans = [agent.plan_watch(20.0, rules, rng) for _ in range(4000)]
        share = {kind: sum(p['kind'] == kind for p in plans) / len(plans) for kind in agent.WATCH_KINDS}
        for kind, expected in (('skip', .30), ('half', .25), ('full', .25), ('halfPlus', .20)):
            self.assertAlmostEqual(share[kind], expected, delta=0.03)
        for plan in plans:
            seconds, kind = plan['seconds'], plan['kind']
            if kind == 'skip':
                self.assertLessEqual(seconds, 2.5)
            elif kind == 'half':
                self.assertTrue(9.4 <= seconds <= 10.6)
            elif kind == 'full':
                self.assertTrue(20.3 <= seconds <= 21.2)
            else:
                self.assertTrue(11 <= seconds <= 20)
            if kind in ('skip', 'half'):
                self.assertFalse(plan['like'] or plan['comment'])  # лайки — только дальше середины
            if plan['like']:
                self.assertTrue(10 < plan['likeAt'] < seconds)
            if plan['comment']:
                self.assertTrue(plan['like'])  # комментарий всегда с лайком
                self.assertTrue(plan['likeAt'] < plan['commentAt'] <= seconds)
        past = [p for p in plans if p['kind'] in ('full', 'halfPlus')]
        self.assertAlmostEqual(sum(p['comment'] for p in past) / len(past), .15, delta=0.03)
        self.assertAlmostEqual(sum(p['like'] and not p['comment'] for p in past) / len(past), .40, delta=0.04)

    def test_unknown_and_long_videos(self):
        plan = agent.plan_watch(None, {'skip': 0, 'half': 0, 'full': 100, 'halfPlus': 0}, random.Random(1))
        self.assertEqual(plan['duration'], agent.UNKNOWN_DURATION)
        plan = agent.plan_watch(900, {'skip': 0, 'half': 0, 'full': 100, 'halfPlus': 0, 'like': 100, 'comment': 0},
                                random.Random(1), 240, max_video_duration=3600)
        self.assertEqual(plan['seconds'], 240)
        self.assertFalse(plan['like'])  # 4 минуты из 15 — не дальше середины


FEED = '''<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:0} article{height:100vh;display:flex;align-items:center;gap:10px} video{height:80vh;width:45vh;background:#000}
#panel{position:fixed;right:0;top:0;width:300px;height:100vh;background:#eee} #panel[hidden]{display:none}</style></head><body>
%ITEMS%
<div id="panel" hidden><div data-e2e="comment-input"><div contenteditable="true" role="textbox"></div></div>
<button data-e2e="comment-post">Post</button><ul id="list"></ul></div>
<script>
const send = (kind, value) => fetch('/event', {method: 'POST', body: JSON.stringify({kind, value})});
if (location.search.includes('cookies')) send('cookie', document.cookie);
document.querySelectorAll('[data-e2e="like-icon"]').forEach(b => b.onclick = () => {
  const on = b.getAttribute('aria-pressed') !== 'true'; b.setAttribute('aria-pressed', String(on));
  const value = b.closest('article').querySelector('a').getAttribute('href');
  fetch('/api/commit/item/digg/', {method:'POST', body:new URLSearchParams({aweme_id:value.split('/').pop(), type:on?'1':'0'})}); });
document.querySelectorAll('[data-e2e="comment-icon"]').forEach(b => b.onclick = () => { document.getElementById('panel').hidden = false; });
document.querySelector('[data-e2e="comment-post"]').onclick = () => {
  const box = document.querySelector('[contenteditable]'); const text = box.innerText.trim(); if (!text) return;
  const link = document.querySelector('[data-warmup-item] a').getAttribute('href');
  fetch('/api/comment/publish/', {method:'POST', body:new URLSearchParams({aweme_id:link.split('/').pop(), text})});
  box.innerText = ''; };
document.addEventListener('keydown', e => {
  if (e.key !== 'ArrowDown') return; if (!location.search.includes('jumpy')) e.preventDefault(); const items = [...document.querySelectorAll('article')];
  const i = items.findIndex(a => Math.abs(a.getBoundingClientRect().top) < 5); items[i + 1]?.scrollIntoView(); });
</script></body></html>'''
ITEM = ('<article><video src="/clip.mp4" muted autoplay loop playsinline></video><div><a href="/@author{n}/video/{id}">@author{n}</a>'
        '<button data-e2e="like-icon" aria-pressed="false">♥</button><button data-e2e="comment-icon">💬</button></div></article>')


class Site(BaseHTTPRequestHandler):
    events = []
    clip = b''

    def log_message(self, *args):
        pass

    def send(self, body, ctype):
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith('/feed'):
            items = ''.join(ITEM.format(n=n, id=7300000000000000000 + n) for n in range(40))
            return self.send(FEED.replace('%ITEMS%', items).encode(), 'text/html; charset=utf-8')
        if self.path == '/clip.mp4':
            return self.send(Site.clip, 'video/mp4')
        if self.path == '/account':
            return self.send(json.dumps({'data': {'username': 'warm'}}).encode(), 'application/json')
        self.send_error(404)

    def do_POST(self):
        if self.path.startswith('/api/comment/publish/'):
            from urllib.parse import parse_qs
            data = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
            text, video_id = data['text'][0], data['aweme_id'][0]
            Site.events.append({'kind': 'comment', 'value': text})
            return self.send(json.dumps({'status_code': 0, 'comment': {
                'cid': str(7400000000000000000 + len(Site.events)), 'aweme_id': video_id, 'text': text}}).encode(), 'application/json')
        if self.path.startswith('/api/commit/item/digg/'):
            from urllib.parse import parse_qs
            data = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
            n = int(data['aweme_id'][0]) - 7300000000000000000
            Site.events.append({'kind': 'like' if data['type'] == ['1'] else 'unlike',
                                'value': f'/@author{n}/video/{data["aweme_id"][0]}'})
            return self.send(b'{"status_code":0,"is_digg":0}', 'application/json')
        Site.events.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        self.send(b'{}', 'application/json')


class Api:
    server, key = 'http://127.0.0.1:1', 'key'

    def __init__(self, stop_after=None):
        self.posts, self.stop_after, self.started = [], stop_after, time.time()

    def json(self, method, path, body, timeout=20):
        self.posts.append((path, body))
        if self.stop_after and time.time() - self.started > self.stop_after:
            return {'cancel': True, 'reason': 'Остановлено вами'}
        return {'cancel': False}


@unittest.skipUnless(BROWSER and FFMPEG, 'нужны Chromium и FFmpeg')
class FeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = Path(tempfile.mkdtemp())
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=180x320:rate=25', '-t', '9',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(tmp / 'c.mp4')], check=True)
        Site.clip = (tmp / 'c.mp4').read_bytes()
        shutil.rmtree(tmp, True)
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), Site)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.http.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()

    def setUp(self):
        Site.events = []
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = {'browser': BROWSER, 'browserArgs': ['--no-sandbox', '--autoplay-policy=no-user-gesture-required'],
                       'publishHeadless': True, 'profiles': str(self.tmp / 'profiles'), 'warmupFeed': self.base + '/feed'}
        for patcher in (patch.object(agent, 'HERE', self.tmp),
                        patch.dict(agent.SITES, {'tiktok': dict(agent.SITES['tiktok'], account=self.base + '/account')})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def task(self, seconds, **rules):
        return {'kind': 'warmup', 'id': 'a' * 24, 'platform': 'tiktok', 'channel': 'tiktok2', 'seconds': seconds,
                'rules': {'skip': 0, 'half': 0, 'full': 0, 'halfPlus': 100, 'like': 50, 'comment': 50, **rules},
                'limits': {'likes': 60, 'comments': 10, 'maxWatch': 240}}

    def test_like_requires_backend_acceptance_even_when_heart_is_active(self):
        cases = [(200, '{"status_code":8}'), (200, '{"status_code":0,"is_digg":1}'),
                 (403, '{"status_code":0}'), (200, '{}'), (200, 'invalid json'),
                 (200, '{"status_code":true}'), (200, '{"status_code":0}', 'abort')]
        for case in cases:
            with self.subTest(case=case), agent.Browser('tiktok', self.config) as browser:
                page = browser.page
                page.goto(self.base + '/feed')
                page.route('**/api/commit/item/digg/**', lambda route: route.abort() if len(case) > 2 else
                           route.fulfill(status=case[0], body=case[1], content_type='application/json'))
                run = agent.Run(browser, 'tiktok')
                current = agent.current_video(run)
                stats = {'likes': 0, 'comments': 0}
                agent.watch(run, {'like': True, 'comment': False, 'likeAt': 0, 'seconds': 0},
                            stats, time.time() + 30, {}, current['url'])
                self.assertEqual(stats['likes'], 0)
                self.assertTrue(run.find('warmupLike').evaluate(agent.LIKED_JS), 'сердечко оптимистично активно')
                self.assertIn('Лайк не подтверждён', run.warmup_warnings[0])
                # Если сайт откатил сердечко, повторная попытка после комментария запрещена.
                run.find('warmupLike').evaluate("el => el.setAttribute('aria-pressed', 'false')")
                self.assertFalse(agent.warmup_like(run))
                self.assertEqual(len([e for e in browser.events if e.get('phase') == 'request']), 1)

    def test_optimistic_heart_without_matching_like_request_never_counts(self):
        with agent.Browser('tiktok', self.config) as browser:
            page = browser.page
            page.goto(self.base + '/feed')
            page.evaluate('''() => document.querySelector('[data-e2e="like-icon"]').onclick = e => {
              e.currentTarget.setAttribute('aria-pressed', 'true');
              fetch('/api/commit/item/digg/?aweme_id=7300000000000000002&type=1', {method:'POST'});
              fetch('/api/commit/item/digg/?aweme_id=7300000000000000000&type=0', {method:'POST'});
            }''')
            page.route('**/api/commit/item/digg/**', lambda route: route.fulfill(
                body='{"status_code":0}', content_type='application/json'))
            run = agent.Run(browser, 'tiktok')
            self.assertFalse(agent.warmup_like(run))
            self.assertFalse([e for e in browser.events if e.get('phase') == 'confirmed'])
            self.assertIn('нет успешного ответа', run.warmup_warnings[0])

    def test_like_accepts_query_parameters_but_detects_delayed_rollback(self):
        for rollback in (False, True):
            with self.subTest(rollback=rollback), agent.Browser('tiktok', self.config) as browser:
                page = browser.page
                page.goto(self.base + '/feed')
                page.evaluate('''rollback => document.querySelector('[data-e2e="like-icon"]').onclick = e => {
                  const b = e.currentTarget;
                  b.setAttribute('aria-pressed', 'true');
                  fetch('/api/commit/item/digg/?aweme_id=7300000000000000000&type=1', {method:'POST'});
                  if (rollback) setTimeout(() => b.setAttribute('aria-pressed', 'false'), 1000);
                }''', rollback)
                page.route('**/api/commit/item/digg/**', lambda route: route.fulfill(
                    body='{"status_code":0}', content_type='application/json'))
                run = agent.Run(browser, 'tiktok')
                self.assertEqual(agent.warmup_like(run), not rollback)

    def test_like_does_not_swallow_captcha_or_cancel(self):
        for error in (agent.Fail('captcha'), agent.Cancelled('stop')):
            with self.subTest(error=type(error).__name__):
                run = Mock(reporter=None, warmup_warnings=[])
                run.guard.side_effect = error
                with self.assertRaises(type(error)):
                    agent.warmup_like(run)
                self.assertEqual(run.warmup_warnings, [])

    def test_comment_requires_matching_backend_id_even_when_editor_clears(self):
        text = 'Очень атмосферный кадр!'
        cases = [(200, '\n'), (200, '{"status_code":8}'), (403, '{"status_code":0}'),
                 (200, '{"status_code":0}'),
                 (200, json.dumps({'status_code': 0, 'comment': {'cid': '123', 'text': 'other'}})),
                 (200, json.dumps({'status_code': 0, 'comment': {'cid': '123', 'text': text, 'aweme_id': '999'}})),
                 (200, json.dumps({'status_code': 0, 'comment': {'cid': '0', 'text': text}})),
                 (200, '{}', 'abort')]
        for case in cases:
            with self.subTest(case=case), agent.Browser('tiktok', self.config) as browser:
                page = browser.page
                page.goto(self.base + '/feed')
                page.route('**/api/comment/publish/**', lambda route: route.abort() if len(case) > 2 else
                           route.fulfill(status=case[0], body=case[1], content_type='application/json'))
                run = agent.Run(browser, 'tiktok')
                agent.current_video(run)
                self.assertFalse(agent.warmup_comment(run, text))
                self.assertEqual(page.locator('[contenteditable]').inner_text().strip(), '')
                self.assertIn('Комментарий не подтверждён', run.warmup_warnings[0])
                self.assertFalse(agent.warmup_comment(run, text), 'не отправляем сомнительный комментарий повторно')
                events = [e for e in browser.events if e.get('kind') == 'comment' and e.get('phase') == 'request']
                self.assertEqual(len(events), 1)
                if case == (200, '\n'):
                    response = next(e for e in browser.events if e.get('kind') == 'comment' and e.get('phase') == 'response')
                    self.assertEqual(response['bodyBytes'], 1)
                    self.assertEqual(response['errorType'], 'JSONDecodeError')

    def test_successful_comment_logs_backend_comment_id_and_does_not_duplicate(self):
        with agent.Browser('tiktok', self.config) as browser:
            browser.page.goto(self.base + '/feed')
            run = agent.Run(browser, 'tiktok')
            agent.current_video(run)
            text = 'Очень атмосферный кадр!'
            self.assertTrue(agent.warmup_comment(run, text))
            event = next(e for e in browser.events if e.get('kind') == 'comment' and e.get('phase') == 'confirmed')
            self.assertTrue(event['commentId'].isdigit())
            self.assertTrue(event['accepted'])
            self.assertFalse(agent.warmup_comment(run, text))
            self.assertEqual([e for e in Site.events if e['kind'] == 'comment'], [{'kind': 'comment', 'value': text}])

    def test_comment_wrong_request_or_uncleared_editor_does_not_count(self):
        for mode in ('wrong-request', 'uncleared'):
            with self.subTest(mode=mode), agent.Browser('tiktok', self.config) as browser:
                page = browser.page
                page.goto(self.base + '/feed')
                page.evaluate('''mode => document.querySelector('[data-e2e="comment-post"]').onclick = () => {
                  const box = document.querySelector('[contenteditable]'), text = box.innerText;
                  fetch('/api/comment/publish/?aweme_id=7300000000000000000&text='+encodeURIComponent(mode==='wrong-request'?'other':text),{method:'POST'});
                  if(mode==='wrong-request') box.innerText='';
                }''', mode)
                page.route('**/api/comment/publish/**', lambda route: route.fulfill(content_type='application/json',
                           body='{"status_code":0,"comment":{"cid":"123","text":"Test"}}'))
                run = agent.Run(browser, 'tiktok')
                self.assertFalse(agent.warmup_comment(run, 'Test'))
                self.assertIn('Комментарий не подтверждён', run.warmup_warnings[0])

    def test_rules_remain_open_on_start_poll_save_and_account_switch(self):
        with agent.Browser('tiktok', self.config) as browser:
            page = browser.page
            page.goto(self.base + '/empty')
            page.set_content('<div class="tab" data-tab="settings"><div id="warmupCard"></div></div>')
            page.evaluate('''config => {
              window.S = {tab:'settings'}; window.esc = v => String(v ?? ''); window.toast = () => {};
              window.calls = [];
              const data = {accounts:Object.fromEntries(['tiktok','tiktok2'].map(ch =>
                [ch,{config:{...structuredClone(config),enabled:true},login:{state:'ok'},sessions:[]}]))};
              window.api = async (path, options) => {
                calls.push(path);
                if (options) {
                  const a = data.accounts[path.split('/')[3]];
                  if (path.endsWith('/start')) a.active = {status:'running',duration:1800,stats:{}};
                  else {
                    const patch = options.body.config;
                    Object.assign(a.config, {...patch, schedule:{...a.config.schedule,...patch.schedule},
                      rules:{...a.config.rules,...patch.rules}});
                  }
                }
                return structuredClone(data);
              };
            }''', warmup.defaults())
            page.add_script_tag(path=str(Path(__file__).resolve().parent.parent / 'web' / 'warmup.js'))
            summary = page.locator('.warm-rules summary')
            summary.wait_for()
            summary.click()
            page.locator('[data-warm-action="start"]').click()
            page.locator('[data-warm-action="stop"]').wait_for()
            self.assertTrue(page.locator('.warm-rules').evaluate('el => el.open'))
            page.wait_for_function("calls.filter(p => p === '/api/warmup').length >= 2", timeout=6000)
            self.assertTrue(page.locator('.warm-rules').evaluate('el => el.open'))
            page.locator('[data-warm="schedule.enabled"]').check()
            page.wait_for_function("calls.includes('/api/warmup/tiktok')")
            self.assertTrue(page.locator('.warm-rules').evaluate('el => el.open'))
            page.get_by_role('radio', name='TikTok 2', exact=True).click()
            self.assertFalse(page.locator('.warm-rules').evaluate('el => el.open'))
            page.get_by_role('radio', name='TikTok 1', exact=True).click()
            self.assertTrue(page.locator('.warm-rules').evaluate('el => el.open'))
            summary.click()
            page.evaluate("window.dispatchEvent(new Event('runtime-status'))")
            self.assertFalse(page.locator('.warm-rules').evaluate('el => el.open'))

    def test_settings_duration_limit_autosaves_for_selected_account(self):
        with agent.Browser('tiktok', self.config) as browser:
            page = browser.page
            page.goto(self.base + '/empty')
            page.set_content('<div class="tab" data-tab="settings"><div id="warmupCard"></div></div>')
            page.evaluate('''config => {
              window.S = {tab:'settings'}; window.esc = value => String(value ?? '');
              window.toast = () => {}; window.calls = [];
              const data = {accounts:Object.fromEntries(['tiktok','tiktok2'].map(channel =>
                [channel, {config:structuredClone(config), sessions:[]}]))};
              window.api = async (path, options) => {
                if (options) {
                  calls.push({path, config:options.body.config});
                  Object.assign(data.accounts[path.split('/').pop()].config, options.body.config);
                }
                return structuredClone(data);
              };
            }''', warmup.defaults())
            page.add_script_tag(path=str(Path(__file__).resolve().parent.parent / 'web' / 'warmup.js'))
            field = page.locator('[data-warm="maxVideoDuration"]')
            field.wait_for()
            self.assertEqual(field.input_value(), '30')
            field.fill('45')
            field.press('Tab')
            page.wait_for_function('calls.length === 1')
            self.assertEqual(page.evaluate('calls[0].path'), '/api/warmup/tiktok')
            self.assertEqual(page.evaluate('calls[0].config.maxVideoDuration'), 45)
            page.get_by_role('radio', name='TikTok 2', exact=True).click()
            self.assertEqual(field.input_value(), '30')
            field.fill('15')
            field.press('Tab')
            page.wait_for_function('calls.length === 2')
            self.assertEqual(page.evaluate('calls[1].path'), '/api/warmup/tiktok2')
            self.assertEqual(page.evaluate('calls[1].config.maxVideoDuration'), 15)
            page.get_by_role('radio', name='TikTok 1', exact=True).click()
            self.assertEqual(field.input_value(), '45')

    def test_reactions_and_link_outside_the_inner_feed_video(self):
        # Реальная лента TikTok: feed-video — вложенный плеер, автор и реакции — его соседи.
        # В cinema layout видео и панель реакций находятся в anchoring-player-column.
        for layout in ('article', 'anchored'):
            with self.subTest(layout=layout), agent.Browser('tiktok', self.config) as browser:
                item = ITEM.format(n=1, id=7300000000000000001)
                item = item.replace('<video ', '<section data-e2e="feed-video"><video ').replace('</video>', '</video></section>')
                if layout == 'anchored':
                    item = item.replace('<article>', '<article data-e2e="anchoring-player-column">')
                browser.page.route(self.base + '/nested-feed', lambda route: route.fulfill(
                    body=FEED.replace('%ITEMS%', item), content_type='text/html'))
                browser.page.goto(self.base + '/nested-feed')
                run = agent.Run(browser, 'tiktok')
                current = agent.current_video(run)
                self.assertEqual(current['url'], self.base + '/@author1/video/7300000000000000001')
                self.assertEqual(browser.page.locator('[data-warmup-item]').evaluate('el => el.tagName'), 'ARTICLE')
                self.assertTrue(agent.warmup_like(run))
                self.assertFalse(agent.warmup_like(run))  # не снимаем уже поставленный лайк
                self.assertTrue(agent.warmup_comment(run, current['url']))
                self.assertEqual(getattr(run, 'warmup_warnings', []), [])

    def test_missing_reactions_are_reported_instead_of_silently_ignored(self):
        with agent.Browser('tiktok', self.config) as browser:
            browser.page.set_content('<article><video style="width:200px;height:300px"></video></article>')
            run = agent.Run(browser, 'tiktok')
            self.assertFalse(agent.warmup_like(run))
            self.assertFalse(agent.warmup_comment(run, 'https://www.tiktok.com/@author/video/7300000000000000001'))
            self.assertEqual(len(run.warmup_warnings), 2)
            self.assertIn('не найдена кнопка', run.warmup_warnings[0])
            self.assertFalse(agent.warmup_like(run))
            self.assertEqual(len(run.warmup_warnings), 2)  # одинаковая ошибка не раздувает отчёт

    def test_comment_editor_covered_center_does_not_require_pointer_click(self):
        with agent.Browser('tiktok', self.config) as browser:
            browser.page.goto(self.base + '/feed')
            run = agent.Run(browser, 'tiktok')
            current = agent.current_video(run)
            browser.page.evaluate('''() => {
              document.querySelector('#panel').hidden = false;
              const field = document.querySelector('[contenteditable]');
              field.style.minHeight = '40px';
              const r = field.getBoundingClientRect(), cover = document.createElement('div');
              Object.assign(cover.style, {position:'fixed', left:r.x+'px', top:r.y+'px',
                width:r.width+'px', height:r.height+'px', zIndex:100, background:'transparent'});
              document.body.append(cover);
            }''')
            self.assertTrue(agent.warmup_comment(run, current['url']))
            self.assertEqual([e['value'] for e in Site.events if e['kind'] == 'comment'], [current['url']])

    def test_comment_opener_timeout_is_a_warning(self):
        with agent.Browser('tiktok', self.config) as browser:
            browser.page.goto(self.base + '/feed')
            run = agent.Run(browser, 'tiktok')
            current = agent.current_video(run)
            browser.page.evaluate('''() => {
              const cover = document.createElement('div');
              Object.assign(cover.style, {position:'fixed', inset:0, zIndex:100});
              document.body.append(cover);
            }''')
            self.assertFalse(agent.warmup_comment(run, current['url']))
            self.assertIn('прогрев продолжается', run.warmup_warnings[0])
            self.assertEqual(Site.events, [])

    def test_rejected_text_and_disabled_post_never_submit_or_count_comment(self):
        for mode in ('reject', 'disabled'):
            with self.subTest(mode=mode), agent.Browser('tiktok', self.config) as browser:
                browser.page.goto(self.base + '/feed')
                run = agent.Run(browser, 'tiktok')
                current = agent.current_video(run)
                browser.page.evaluate('''mode => {
                  const field = document.querySelector('[contenteditable]');
                  if (mode === 'reject') field.addEventListener('input', () => { field.innerText = ''; });
                  else document.querySelector('[data-e2e="comment-post"]').disabled = true;
                  document.addEventListener('keydown', e => { if (e.key === 'Enter') send('unexpected-enter', ''); });
                }''', mode)
                self.assertFalse(agent.warmup_comment(run, current['url']))
                self.assertEqual(len(run.warmup_warnings), 1)
                self.assertEqual(Site.events, [])

    def test_anchored_controls_use_current_video_identity_not_preloaded_live_author(self):
        with agent.Browser('tiktok', self.config) as browser:
            browser.page.goto(self.base + '/empty')
            browser.page.set_content('''<div data-e2e="anchoring-player-column">
              <article style="position:absolute;left:-3000px"><video id="preload" style="width:200px;height:300px"></video></article>
              <article><section data-e2e="feed-video"><div id="xgwrapper-0-7300000000000000001">
                <video id="active" style="width:200px;height:300px"></video></div></section></article>
              <a href="/@wrong/live">Next live stream</a>
              <div data-e2e="anchoring-chrome-host"><a href="/@right">Right author</a>
                <button data-more-menu-item-id="7300000000000000001">More</button>
                <button data-e2e="like-icon" aria-pressed="false">Like</button>
                <button data-e2e="comment-icon">Comments</button></div></div>''')
            browser.page.evaluate('''() => document.querySelectorAll('video').forEach(v => {
              Object.defineProperty(v, 'duration', {value:20}); v.play = () => { window.played = v.id; return Promise.resolve(); };
            })''')
            run = agent.Run(browser, 'tiktok')
            current = agent.current_video(run)
            self.assertEqual(current['url'], self.base + '/@right/video/7300000000000000001')
            self.assertTrue(run.find('warmupLike'))
            self.assertTrue(run.find('warmupCommentOpen'))
            browser.page.evaluate(agent.PLAY_JS)
            self.assertEqual(browser.page.evaluate('window.played'), 'active')
            browser.page.locator('[data-more-menu-item-id]').evaluate("el => el.setAttribute('data-more-menu-item-id', '7300000000000000002')")
            self.assertIsNone(agent.current_video(run, wait=0))  # панель от другого ролика: реакции запрещены

    def test_configured_duration_limit_skips_live_feed_without_reactions(self):
        api = Api()
        task = self.task(8)
        task['limits']['maxVideoDuration'] = 5  # локальные тестовые ролики длятся 9 секунд
        stats, failure = agent.handle(api, task, self.config)
        self.assertIsNone(failure)
        self.assertGreaterEqual(stats['videos'], 2)
        self.assertEqual(stats['skip'], stats['videos'])
        self.assertEqual((stats['likes'], stats['comments'], stats['watchedSeconds']), (0, 0, 0))
        self.assertEqual(Site.events, [])

    def test_scrolls_watches_likes_and_comments_with_video_link(self):
        api = Api()
        stats, failure = agent.handle(api, self.task(55), self.config)
        self.assertIsNone(failure)
        self.assertGreaterEqual(stats['videos'], 4)
        self.assertEqual(stats['videos'], stats['halfPlus'])
        likes = [e['value'] for e in Site.events if e['kind'] == 'like']
        comments = [e['value'] for e in Site.events if e['kind'] == 'comment']
        self.assertFalse([e for e in Site.events if e['kind'] == 'unlike'], 'лайк не снимается повторным кликом')
        self.assertEqual((len(likes), len(comments)), (stats['likes'], stats['comments']))
        self.assertTrue(comments, 'хотя бы один комментарий при 50 %')
        for text in comments:
            # Комментарий — ссылка на ролик, к которому он оставлен, и этому же ролику поставлен лайк.
            self.assertRegex(text, r'^http://127\.0\.0\.1:\d+/@author\d+/video/73\d+$')
            self.assertIn(text.split(str(self.http.server_port))[1], likes)
        self.assertEqual(len(set(likes)), len(likes), 'один лайк на ролик')
        self.assertTrue((self.tmp / 'profiles' / 'tiktok2').is_dir(), 'второй аккаунт — свой профиль браузера')
        path, body = api.posts[-1]
        self.assertEqual(path, '/api/agent/warmup/' + 'a' * 24 + '/done')
        self.assertEqual(body['reason'], 'Время вышло (автоотключение)')
        self.assertEqual(body['stats']['videos'], stats['videos'])

    def test_skips_and_stop_from_server(self):
        # «Дёрганая» лента: стрелка иногда возвращает к уже просмотренному ролику — агент к нему не возвращается.
        api = Api(stop_after=12)
        config = dict(self.config, warmupFeed=self.base + '/feed?jumpy=1')
        stats, failure = agent.handle(api, self.task(120, skip=100, halfPlus=0), config)
        self.assertIsNone(failure)
        self.assertGreaterEqual(stats['skip'], 2)
        urls = [b['url'] for _, b in api.posts if isinstance(b, dict) and b.get('url')]
        self.assertEqual(len(set(urls)), stats['videos'], 'каждый ролик — новый')
        self.assertEqual(stats['likes'] + stats['comments'], 0)
        self.assertEqual(api.posts[-1][1]['reason'], 'Остановлено вами')
        self.assertLess(time.time() - api.started, 40)


class RouteTests(Base):
    """API: «Настройки» → «Прогрев TikTok» и отчёты агента."""

    def setUp(self):
        super().setUp()
        import os
        import agent_hub
        import app
        import auth
        from test_multilingual import ServerCase
        self.case = ServerCase()
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        token = patch.object(agent_hub, 'TOKEN_PATH', self.tmp / 'render_agent.json')
        token.start()
        self.addCleanup(token.stop)
        self.key = 'Bearer ' + agent_hub.token(create=True)

    def agent_call(self, path, body):
        import urllib.request
        request = urllib.request.Request(f'http://127.0.0.1:{self.case.server.server_port}{path}', data=json.dumps(body).encode(),
                                         method='POST', headers={'Authorization': self.key, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read())

    def test_settings_start_stop_and_agent_reports(self):
        call = self.case.call
        status, data = call('/api/warmup')
        self.assertEqual((status, data['channels']), (200, ['tiktok', 'tiktok2']))
        self.assertFalse(data['accounts']['tiktok']['config']['enabled'])
        self.assertEqual(data['accounts']['tiktok']['config']['maxVideoDuration'], 30)
        status, data = call('/api/warmup/tiktok', {'config': {'enabled': True, 'duration': 30, 'maxVideoDuration': 45, 'timezone': 'Europe/Moscow',
                                                               'schedule': {'enabled': True, 'times': ['10:00', '18:00']}}})
        self.assertEqual(status, 200)
        self.assertTrue(data['accounts']['tiktok']['config']['enabled'])
        self.assertEqual(call('/api/warmup')[1]['accounts']['tiktok']['config']['maxVideoDuration'], 45)
        self.assertEqual(call('/api/warmup/tiktok', {'config': {'maxVideoDuration': 0}})[0], 400)
        self.assertIsNotNone(data['accounts']['tiktok']['nextRun'])
        self.assertEqual(call('/api/warmup/tiktok', {'config': {'duration': 1000}})[0], 400)
        self.assertEqual(call('/api/warmup/youtube', {'config': {}})[0], 404)
        self.assertEqual(call('/api/warmup/tiktok/start', {})[0], 400)  # нет входа в аккаунт
        self.login()
        status, data = call('/api/warmup/tiktok/start', {})
        self.assertEqual(data['accounts']['tiktok']['active']['status'], 'queued')
        task = publish.claim('PC')
        self.assertEqual(task['limits']['maxVideoDuration'], 45)
        reply = self.agent_call(f'/api/agent/warmup/{task["id"]}/progress', {'stats': {'videos': 4, 'likes': 1}})
        self.assertFalse(reply['cancel'])
        call('/api/warmup/tiktok/stop', {})
        self.assertTrue(self.agent_call(f'/api/agent/warmup/{task["id"]}/progress', {})['cancel'])
        done = self.agent_call(f'/api/agent/warmup/{task["id"]}/done', {'stats': {'videos': 5, 'likes': 1, 'comments': 1}})
        self.assertEqual(done['status'], 'stopped')
        session = call('/api/warmup')[1]['accounts']['tiktok']['sessions'][0]
        self.assertEqual((session['stats']['videos'], session['stats']['comments']), (5, 1))


if __name__ == '__main__':
    unittest.main()
