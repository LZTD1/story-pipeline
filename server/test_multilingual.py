"""Мультиязычность: категории голосов, озвучка RU/EN, средняя длительность, два видео и публикация в 2+2 аккаунта."""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import app
import auth


class ServerCase(unittest.TestCase):
    """Настоящий HTTP-сервер приложения поверх временной базы."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'MYPWD': 'secret'})
        self.env.start()
        self.store = app.Store(Path(self.tmp.name) / 'test.db')
        self.store_patch = patch.object(app, 'store', self.store)
        self.store_patch.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = f'{auth.SESSION_COOKIE}={auth.make_token()}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store_patch.stop()
        self.env.stop()
        self.tmp.cleanup()

    def call(self, path, body=None, method=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f'http://127.0.0.1:{self.server.server_port}{path}', data=data,
                                         method=method or ('POST' if body is not None else 'GET'),
                                         headers={'Cookie': self.cookie, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read() or b'null')
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b'null')


class VoiceCategoryTests(ServerCase):
    def test_new_database_has_russian_and_english_categories(self):
        status, voices = self.call('/api/voices')
        self.assertEqual(status, 200)
        langs = {v['lang'] for v in voices}
        self.assertEqual(langs, {'ru', 'en'})
        status, english = self.call('/api/voices?lang=en')
        self.assertTrue(english and all(v['lang'] == 'en' for v in english))
        # Английская копия встроенного голоса синтезируется тем же голосом Fish Audio.
        self.assertTrue(all(v['ref'] and v['id'] == 'en_' + v['ref'] for v in english))

    def test_same_fish_voice_can_be_added_to_both_categories(self):
        self.assertEqual(self.call('/api/voices', {'id': 'abc123', 'name': 'Мой', 'lang': 'ru'})[0], 200)
        status, reply = self.call('/api/voices', {'id': 'abc123', 'name': 'Mine', 'lang': 'en'})
        self.assertEqual(status, 200)
        self.assertEqual(reply['id'], 'en_abc123')
        rows = {r['id']: dict(r) for r in self.store.q("SELECT * FROM voices WHERE id IN ('abc123','en_abc123')")}
        self.assertEqual(rows['abc123']['lang'], 'ru')
        self.assertEqual((rows['en_abc123']['lang'], rows['en_abc123']['ref']), ('en', 'abc123'))
        self.assertEqual(app.voice_reference('en_abc123'), 'abc123')
        self.assertEqual(self.call('/api/voices', {'id': 'x', 'lang': 'de'})[0], 400)

    def test_old_database_gets_language_columns_once(self):
        path = Path(self.tmp.name) / 'old.db'
        schema = (Path(app.__file__).with_name('schema.sql').read_text('utf-8')
                  .replace("    lang     TEXT NOT NULL DEFAULT 'ru',               -- категория голоса: ru | en\n", '')
                  .replace(",\n    ref      TEXT NOT NULL DEFAULT ''                  -- reference_id Fish Audio, если отличается от id", ''))
        import sqlite3
        conn = sqlite3.connect(path)
        conn.executescript(schema)
        conn.execute("INSERT INTO voices(id,name) VALUES ('mine','Мой')")
        conn.commit()
        conn.close()
        store = app.Store(path)
        self.assertEqual(store.one("SELECT lang FROM voices WHERE id='mine'")['lang'], 'ru')
        self.assertTrue(store.q("SELECT id FROM voices WHERE lang='en'"))
        store.x("DELETE FROM voices WHERE lang='en'")
        self.assertFalse(app.Store(path).q("SELECT id FROM voices WHERE lang='en'"))

    def test_auto_assignment_uses_only_voices_of_the_language(self):
        self.store.x("INSERT INTO stories(created_at,updated_at,title) VALUES ('now','now','t')")
        cues = [{'key': 'c1', 'text': 'Hello there.'}, {'key': 'c2', 'text': '— Who is it?'}]
        with patch.object(app, 'call_terra', side_effect=app.UpstreamError(502, 'offline')):
            status, reply = self.call('/api/stories/1/voices/assign', {'cues': cues, 'lang': 'en'})
            self.assertEqual(status, 200)
            english = {r['id'] for r in self.store.q("SELECT id FROM voices WHERE lang='en'")}
            self.assertTrue(set(reply['assign'].values()) <= english)
            status, reply = self.call('/api/stories/1/voices/assign', {'cues': cues})
            self.assertTrue(set(reply['assign'].values()).isdisjoint(english))


class BilingualSpeechTests(ServerCase):
    """«Сначала озвучка»: русские и английские реплики, перевод, озвучка голосами своей категории."""

    def setUp(self):
        super().setUp()
        self.store.x("INSERT INTO stories(created_at,updated_at,title,settings_json) VALUES ('now','now','Тест','{}')")
        self.store.x("INSERT INTO revisions(story_id,part,version,body,is_final,created_at) VALUES (1,1,1,?,1,'now')",
                     ('Первая реплика истории.\n\n— Кто там?',))
        self.ru_voice = self.store.one("SELECT id FROM voices WHERE lang='ru' ORDER BY pos")['id']
        self.en_voice = self.store.one("SELECT id FROM voices WHERE lang='en' ORDER BY pos")['id']
        self.lengths = iter([])
        self.patches = [patch.object(app, 'call_fish_tts', side_effect=lambda text, voice, model: f'{voice}:{text}'.encode()),
                        patch('voice_first.duration', side_effect=lambda audio: 2.0 if b'en_' not in audio else 3.0),
                        patch('speech_speed.tempo', side_effect=lambda audio, speed: audio),
                        patch.object(app, 'translate_cues', side_effect=lambda texts, **kw: [f'EN {i}: {t}' for i, t in enumerate(texts, 1)])]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        super().tearDown()

    def speech(self, action, **body):
        return self.call(f'/api/stories/1/speech/{action}', {'part': 1, **body})

    def test_languages_are_saved_and_validated(self):
        self.assertEqual(self.call('/api/stories/1')[1]['speechLanguages'], ['ru'])
        self.assertEqual(self.call('/api/stories/1/speech/languages', {'languages': ['en', 'ru']})[1]['languages'], ['ru', 'en'])
        self.assertEqual(self.call('/api/stories/1')[1]['speechLanguages'], ['ru', 'en'])
        self.assertEqual(self.call('/api/stories/1/speech/languages', {'languages': []})[0], 400)
        self.assertEqual(self.call('/api/stories/1/speech/languages', {'languages': ['de']})[0], 400)

    def test_english_cues_follow_russian_and_are_translated(self):
        status, ru = self.speech('prepare')
        self.assertEqual(status, 200)
        keys = [c['key'] for c in ru['draft']['cues']]
        status, en = self.speech('prepare', lang='en')
        self.assertEqual([c['key'] for c in en['draft']['cues']], keys)
        self.assertTrue(all(c['untranslated'] for c in en['draft']['cues']))
        # Непереведённую реплику нельзя озвучить.
        self.speech('save', lang='en', cues=[{'key': k, 'text': ''} for k in keys], assign={k: self.en_voice for k in keys})
        status, reply = self.speech('tts', lang='en', key=keys[0], model=app.FISH_MODELS[0])
        self.assertEqual(status, 400)
        status, en = self.speech('translate', lang='en')
        self.assertEqual(status, 200)
        self.assertEqual(en['translated'], 2)
        self.assertFalse(any(c.get('untranslated') for c in en['draft']['cues']))
        self.assertTrue(en['draft']['cues'][0]['text'].startswith('EN 1: '))
        # Русская реплика изменилась — английская снова ждёт перевода, остальные переводы сохраняются.
        changed = [dict(c) for c in ru['draft']['cues']]
        changed[1]['text'] = '— Кто стучит?'
        self.speech('save', cues=changed, assign={k: self.ru_voice for k in keys})
        status, en = self.speech('prepare', lang='en')
        flags = [bool(c.get('untranslated')) for c in en['draft']['cues']]
        self.assertEqual(flags, [False, True])
        # Разбивать реплики можно только на русской вкладке.
        self.assertEqual(self.speech('split', lang='en')[0], 400)

    def test_each_language_is_voiced_with_its_own_voices_and_tracks(self):
        keys = [c['key'] for c in self.speech('prepare')[1]['draft']['cues']]
        self.speech('translate', lang='en')
        en_cues = self.speech('prepare', lang='en')[1]['draft']['cues']
        # Русский голос не подходит для английских реплик.
        status, _ = self.speech('save', lang='en', cues=en_cues, assign={k: self.ru_voice for k in keys})
        self.assertEqual(status, 400)
        self.assertEqual(self.speech('save', lang='en', cues=en_cues, assign={k: self.en_voice for k in keys})[0], 200)
        ru_cues = self.speech('prepare')[1]['draft']['cues']
        self.assertEqual(self.speech('save', cues=ru_cues, assign={k: self.ru_voice for k in keys})[0], 200)
        for key in keys:
            self.assertEqual(self.speech('tts', key=key, model=app.FISH_MODELS[0])[0], 200)
            status, reply = self.speech('tts', lang='en', key=key, model=app.FISH_MODELS[0])
            self.assertEqual(status, 200, reply)
        story = self.call('/api/stories/1')[1]
        ru_draft, en_draft = story['speechDrafts']['1'], story['speechDrafts']['1:en']
        self.assertTrue(all(t['voice'] == self.ru_voice for t in ru_draft['tracks'].values()))
        self.assertTrue(all(t['voice'] == self.en_voice for t in en_draft['tracks'].values()))
        langs = {t['id']: t['lang'] for t in story['voiceTracks']}
        self.assertEqual({langs[t['id']] for t in en_draft['tracks'].values()}, {'en'})
        self.assertEqual({langs[t['id']] for t in ru_draft['tracks'].values()}, {'ru'})
        # Английский синтез идёт исходным голосом Fish Audio.
        spoken = [call.args for call in app.call_fish_tts.call_args_list]
        self.assertIn(self.en_voice, [args[1] for args in spoken])


class AverageDurationTests(BilingualSpeechTests):
    """Анимация под озвучку: средняя длительность русской и английской реплики, если отмечены оба языка."""

    def voice_both(self):
        keys = [c['key'] for c in self.speech('prepare')[1]['draft']['cues']]
        self.speech('translate', lang='en')
        for lang, voice in (('ru', self.ru_voice), ('en', self.en_voice)):
            cues = self.speech('prepare', lang=lang)[1]['draft']['cues']
            self.assertEqual(self.speech('save', lang=lang, cues=cues, assign={k: voice for k in keys})[0], 200)
            for key in keys:
                self.assertEqual(self.speech('tts', lang=lang, key=key, model=app.FISH_MODELS[0])[0], 200)
        return keys

    def snapshot(self):
        import voice_first
        return voice_first.snapshot(app, 1, 1)

    def test_both_languages_use_the_average_and_each_gets_its_own_timeline(self):
        import voice_first
        keys = self.voice_both()
        self.call('/api/stories/1/speech/languages', {'languages': ['ru', 'en']})
        snap = self.snapshot()
        self.assertEqual(snap['languages'], ['ru', 'en'])
        # Русская озвучка — 2 с, английская — 3 с: анимация строится под 2,5 с на реплику.
        spans = [round(c['end'] - c['start'], 3) for c in snap['cues']]
        self.assertEqual(spans, [2.5, 2.5])
        self.assertEqual(snap['cues'][0]['text'], 'Первая реплика истории.')
        self.assertAlmostEqual(snap['duration'], 2.5 * 2 + 2 * voice_first.GAP + voice_first.TAIL, places=5)
        cues_js = json.dumps([{k: c[k] for k in ('key', 'start', 'end', 'text')} for c in snap['cues']], ensure_ascii=False)
        html = f'<script>const CUES = {cues_js}; const DUR = {snap["duration"]};</script>'
        aid = self.store.x("INSERT INTO animations(story_id,part,version,html,created_at) VALUES (1,1,1,?,'now')", (html,)).lastrowid
        voice_first.attach(app, 1, aid, snap)
        story = self.call('/api/stories/1')[1]
        by_lang = {lang: [t for t in story['voiceTracks'] if t['animId'] == aid and t['lang'] == lang] for lang in ('ru', 'en')}
        self.assertEqual([len(by_lang['ru']), len(by_lang['en'])], [2, 2])
        self.assertTrue(all(t['voiceId'] == self.en_voice for t in by_lang['en']))
        ru_plan, en_plan = story['speechTimelines'][str(aid)], story['speechTimelines'][f'{aid}:en']
        self.assertEqual([round(c['end'] - c['start'], 3) for c in ru_plan['cues']], [2.0, 2.0])
        self.assertEqual([round(c['end'] - c['start'], 3) for c in en_plan['cues']], [3.0, 3.0])
        self.assertTrue(en_plan['cues'][0]['text'].startswith('EN 1: '))
        self.assertTrue(story['cueTexts'][f'{aid}:en'][keys[0]].startswith('EN 1: '))
        self.assertEqual(story['speechOutdated'], [])
        self.assertEqual(story['speechOutdatedByLang'], {'en': []})
        # Перевод поправили — английская версия ролика устарела и обновится сама после переозвучки.
        en_cues = self.speech('prepare', lang='en')[1]['draft']['cues']
        en_cues[0]['text'] = 'A new English line.'
        self.speech('save', lang='en', cues=en_cues, assign={k: self.en_voice for k in keys})
        self.assertEqual(self.call('/api/stories/1')[1]['speechOutdatedByLang'], {'en': [aid]})
        status, reply = self.speech('tts', lang='en', key=keys[0], model=app.FISH_MODELS[0])
        self.assertEqual(reply['sync']['synced'], [aid])
        story = self.call('/api/stories/1')[1]
        self.assertEqual(story['cueTexts'][f'{aid}:en'][keys[0]], 'A new English line.')
        self.assertEqual(len([t for t in story['voiceTracks'] if t['animId'] == aid and t['lang'] == 'ru']), 2)

    def test_single_language_uses_its_own_durations(self):
        import voice_first
        self.voice_both()
        self.call('/api/stories/1/speech/languages', {'languages': ['en']})
        snap = self.snapshot()
        self.assertEqual([round(c['end'] - c['start'], 3) for c in snap['cues']], [3.0, 3.0])
        self.assertEqual(list(snap['voices']), ['en'])
        self.call('/api/stories/1/speech/languages', {'languages': ['ru']})
        snap = self.snapshot()
        self.assertEqual([round(c['end'] - c['start'], 3) for c in snap['cues']], [2.0, 2.0])
        # Только русский: снимок такой же, как до мультиязычности.
        draft = json.loads(self.store.one('SELECT settings_json FROM stories WHERE id=1')['settings_json'])['speechDrafts']['1']
        self.assertEqual(snap['fingerprint'], voice_first.fingerprint(draft))

    def test_both_languages_must_be_voiced(self):
        self.speech('prepare')
        self.call('/api/stories/1/speech/languages', {'languages': ['ru', 'en']})
        with self.assertRaisesRegex(ValueError, 'реплики'):
            self.snapshot()


class AnimationFirstLanguageTests(ServerCase):
    """«Сначала анимация»: английские тексты, голоса и дорожки ролика хранятся под ключом «id:en»."""

    def setUp(self):
        super().setUp()
        self.store.x("INSERT INTO stories(created_at,updated_at,title,settings_json) VALUES ('now','now','Тест','{}')")
        self.store.x("INSERT INTO animations(story_id,part,version,html,created_at) VALUES (1,1,1,'<html></html>','now')")
        self.en_voice = self.store.one("SELECT id FROM voices WHERE lang='en' ORDER BY pos")['id']
        self.ru_voice = self.store.one("SELECT id FROM voices WHERE lang='ru' ORDER BY pos")['id']

    def test_translate_endpoint_and_english_assignments(self):
        with patch.object(app, 'call_terra', return_value='[{"n": 1, "text": "Hello."}, {"n": 2, "text": "Who is there?"}]'):
            status, reply = self.call('/api/stories/1/translate', {'cues': [{'key': 'c1', 'text': 'Привет.'}, {'key': 'c2', 'text': 'Кто тАм?'}]})
        self.assertEqual(status, 200)
        self.assertEqual(reply['texts'], {'c1': 'Hello.', 'c2': 'Who is there?'})
        with patch.object(app, 'call_terra', return_value='[{"n": 1, "text": "Hello."}]'):
            self.assertEqual(self.call('/api/stories/1/translate', {'cues': [{'key': 'c1', 'text': 'А'}, {'key': 'c2', 'text': 'Б'}]})[0], 502)
        body = {'assign': {'c1': self.en_voice}, 'texts': {'c1': 'Hello.'}, 'speech': {}, 'lang': 'en'}
        self.assertEqual(self.call('/api/stories/1/voice-assignments/1', body)[0], 200)
        self.assertEqual(self.call('/api/stories/1/voice-assignments/1', {**body, 'assign': {'c1': self.ru_voice}})[0], 400)
        story = self.call('/api/stories/1')[1]
        self.assertEqual(story['cueTexts']['1:en'], {'c1': 'Hello.'})
        self.assertNotIn('1', story['cueTexts'])

    def test_english_tts_is_stored_separately(self):
        with patch.object(app, 'call_fish_tts', return_value=b'mp3'), patch('speech_speed.tempo', side_effect=lambda a, s: a):
            body = {'animationId': 1, 'cues': [{'key': 'c1', 'text': 'Hello.'}], 'assign': {'c1': self.en_voice}, 'model': 'x'}
            status, reply = self.call('/api/stories/1/voices/tts', {**body, 'lang': 'en'})
            self.assertEqual((status, reply['failed']), (200, []))
            # Английский голос для русских реплик не подходит.
            status, reply = self.call('/api/stories/1/voices/tts', body)
            self.assertEqual(len(reply['failed']), 1)
        tracks = self.call('/api/stories/1')[1]['voiceTracks']
        self.assertEqual([(t['cueKey'], t['lang']) for t in tracks], [('c1', 'en')])


class TwoVideoExportTests(ServerCase):
    """Экспорт: русское и английское видео — отдельные задания со своей озвучкой и именем файла."""

    def setUp(self):
        super().setUp()
        import video_export
        self.video = video_export
        self.folder = patch.object(video_export, 'FOLDER', Path(self.tmp.name) / 'exports')
        self.folder.start()
        self.launch = patch.object(video_export, 'launch')
        self.launch.start()
        self.store.x("INSERT INTO stories(created_at,updated_at,title,settings_json) VALUES ('now','now','t','{}')")
        self.store.x("INSERT INTO animations(story_id,part,version,html,created_at) VALUES (1,2,1,'<html></html>','now')")
        self.tracks = {}
        for lang, voice in (('ru', 'ru-voice'), ('en', 'en_voice')):
            cur = self.store.x("INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,ok,created_at,lang,bytes) VALUES (1,2,1,'c1',?,1,'now',?,3)", (voice, lang))
            self.store.x("INSERT INTO voice_audio(track_id,audio) VALUES (?,?)", (cur.lastrowid, b'mp3'))
            self.tracks[lang] = cur.lastrowid

    def tearDown(self):
        self.launch.stop()
        self.folder.stop()
        super().tearDown()

    def body(self, lang, track):
        return {'animationId': 1, 'duration': 3, 'cues': [{'key': 'c1', 'text': 'x', 'start': 0, 'end': 2}],
                'tracks': {'c1': track}, 'lang': lang}

    def test_each_language_gets_its_own_video(self):
        status, ru = self.call('/api/stories/1/exports', self.body('ru', self.tracks['ru']))
        self.assertEqual((status, ru['lang']), (202, 'ru'))
        status, en = self.call('/api/stories/1/exports', self.body('en', self.tracks['en']))
        self.assertEqual((status, en['lang']), (202, 'en'))
        self.assertNotEqual(ru['id'], en['id'])
        self.assertEqual(self.video.output_name(ru), 'story-1-part2-ru-1080p60.mp4')
        self.assertEqual(self.video.output_name(en), 'story-1-part2-en-1080p60.mp4')
        self.assertEqual(self.video.output_name({'storyId': 1, 'part': 2}), 'story-1-part2-1080p60.mp4')
        files = sorted(p.name for p in self.video.folder(en['id']).iterdir())
        self.assertIn(f'voice-{self.tracks["en"]}.mp3', files)

    def test_track_of_another_language_is_rejected(self):
        status, reply = self.call('/api/stories/1/exports', self.body('en', self.tracks['ru']))
        self.assertEqual(status, 400)
        self.assertEqual(self.call('/api/stories/1/exports', self.body('de', self.tracks['ru']))[0], 400)


class TwoAccountPublishTests(unittest.TestCase):
    """Публикация: по два аккаунта YouTube и TikTok, у каждого своё описание и свой профиль браузера на ПК."""

    def setUp(self):
        import publish
        import test_publish
        self.publish, self.helpers = publish, test_publish
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__('shutil').rmtree, self.tmp, True)
        for name, value in (('FOLDER', self.tmp / 'publish'), ('SHORTS_MAX', 180.0)):
            patcher = patch.object(publish, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def upload(self, seconds=5):
        video = self.tmp / 'v.mp4'
        self.helpers.make_video(video, seconds)
        with video.open('rb') as stream:
            return self.publish.receive_upload(7, 1, 'v.mp4', video.stat().st_size, stream)['id']

    def login(self, *channels):
        for channel in channels:
            self.publish.set_account(channel, state='ok', account=f'{channel}-acc', checkedAt=1, message='')

    def test_status_has_four_accounts_and_second_accounts_log_in_separately(self):
        status = self.publish.status({'online': True})
        self.assertEqual(status['channels'], ['youtube', 'youtube2', 'tiktok', 'tiktok2'])
        self.assertEqual((status['youtube2']['platform'], status['tiktok2']['platform']), ('youtube', 'tiktok'))
        self.publish.request_command('youtube2', 'login')
        self.publish.request_command('youtube', 'login')  # другой аккаунт — своя команда
        task = self.publish.claim('PC')
        self.assertEqual((task['platform'], task['channel']), ('youtube', 'youtube2'))
        self.publish.command_report(task['id'], {'final': True, 'state': 'ok', 'account': 'English channel'})
        status = self.publish.status({})
        self.assertEqual(status['youtube2']['account'], 'English channel')
        self.assertEqual(status['youtube']['state'], 'none')
        with self.assertRaises(ValueError):
            self.publish.request_command('youtube3', 'login')

    def test_each_account_gets_its_own_description(self):
        self.login('youtube', 'youtube2', 'tiktok', 'tiktok2')
        uid = self.upload()
        job = self.publish.start(7, {'part': 1, 'source': {'uploadId': uid}, 'confirm': 'auto', 'targets': {
            'youtube': {'enabled': True, 'title': 'Стук ночью', 'description': '#история'},
            'youtube2': {'enabled': True, 'title': 'Knock at night', 'description': '#story', 'privacy': 'unlisted'},
            'tiktok': {'enabled': True, 'caption': 'Стук ночью #тикток'},
            'tiktok2': {'enabled': True, 'caption': 'Knock at night #tiktok', 'aigc': False},
            }})
        self.assertEqual(list(job['targets']), ['youtube', 'youtube2', 'tiktok', 'tiktok2'])
        tasks = {}
        for _ in range(4):
            task = self.publish.claim('PC')
            tasks[task['channel']] = task
        self.assertEqual((tasks['youtube']['title'], tasks['youtube2']['title']), ('Стук ночью', 'Knock at night'))
        self.assertIn('#story', tasks['youtube2']['description'])
        self.assertIn('#Shorts', tasks['youtube2']['description'])
        self.assertNotIn('#история', tasks['youtube2']['description'])
        self.assertEqual(tasks['youtube2']['privacy'], 'unlisted')
        self.assertEqual((tasks['tiktok']['caption'], tasks['tiktok2']['caption']), ('Стук ночью #тикток', 'Knock at night #tiktok'))
        self.assertEqual((tasks['tiktok2']['platform'], tasks['tiktok2']['aigc'], tasks['tiktok2']['account']), ('tiktok', False, 'tiktok2-acc'))
        self.assertTrue(tasks['tiktok2']['source']['path'].endswith('/tiktok2/video'))
        self.publish.agent_done(job['id'], 'youtube2', {'url': 'https://www.youtube.com/shorts/abc', 'account': 'English channel'})
        self.publish.agent_fail(job['id'], 'tiktok2', {'reason': 'login', 'message': 'нет входа'})
        saved = self.publish.read_job(job['id'])
        self.assertEqual(saved['targets']['youtube2']['status'], 'done')
        self.assertIn('TikTok 2', saved['targets']['tiktok2']['message'])
        self.assertEqual(self.publish.status({})['tiktok2']['state'], 'expired')
        self.assertEqual(self.publish.status({})['tiktok']['state'], 'ok')

    def test_second_account_needs_its_own_login_and_title(self):
        self.login('youtube')
        uid = self.upload()
        with self.assertRaisesRegex(ValueError, 'YouTube 2'):
            self.publish.start(7, {'source': {'uploadId': uid}, 'targets': {'youtube2': {'enabled': True, 'title': 'T'}}})
        self.login('youtube2')
        with self.assertRaisesRegex(ValueError, 'YouTube 2: укажите название'):
            self.publish.start(7, {'source': {'uploadId': uid}, 'targets': {'youtube2': {'enabled': True}}})
        with self.assertRaises(ValueError):
            self.publish.start(7, {'source': {'uploadId': uid}, 'targets': {'vk': {'enabled': True}}})

    def test_agent_keeps_a_browser_profile_per_account(self):
        import publish_agent as agent
        config = {'profiles': str(self.tmp / 'profiles')}
        agent.profile_dir('youtube', config).mkdir(parents=True)
        # Профиль первого аккаунта есть, второго — нет: второй аккаунт ещё не входил.
        self.assertEqual(agent.check('youtube', config, profile='youtube2')['state'], 'none')
        self.assertEqual(agent.logout('youtube', config, 'youtube2')['state'], 'none')
        self.assertTrue(agent.profile_dir('youtube', config).exists())
        agent.profile_dir('youtube2', config).mkdir(parents=True)
        self.assertEqual(agent.logout('youtube', config, 'youtube2')['state'], 'none')
        self.assertFalse(agent.profile_dir('youtube2', config).exists())
        self.assertTrue(agent.profile_dir('youtube', config).exists())


if __name__ == '__main__':
    unittest.main()
