"""Звуковые эффекты v2: импорт ответа нейросети, проверка листа, движки ElevenLabs / Freesound / синтез, кэш и сведение."""
import io
import json
import os
import re
import subprocess
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import audio_ai
import sound_fx


def probe(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=sample_rate,channels', '-of', 'json', str(path)],
                         capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    stream = data['streams'][0]
    return float(data['format']['duration']), int(stream['sample_rate']), int(stream['channels'])


def mean_db(path):
    err = subprocess.run(['ffmpeg', '-hide_banner', '-i', str(path), '-af', 'volumedetect', '-f', 'null', '-'],
                         capture_output=True, text=True).stderr
    return float(re.search(r'mean_volume:\s*(-?[\d.]+) dB', err)[1])


class FakeStore:
    def __init__(self, animation):
        self.animation = animation

    def one(self, sql, args):
        aid, sid, part = args
        a = self.animation
        return a if a['id'] == aid and a['story_id'] == sid and a['part'] == part else None


class FakeApi:
    def __init__(self, reply=None):
        self.animation = {'id': 7, 'story_id': 1, 'part': 1,
                          'html': '<script>const TIMINGS = [{"start":0,"end":5},{"start":5,"end":10}];</script>'}
        self.store = FakeStore(self.animation)
        self.reply, self.calls = reply, []
        self.ANIMATION_JOBS = {'a': {'storyId': 1, 'result': {'id': 7}, 'plan': {'scenes': [
            {'start': 0, 'end': 5, 'title': 'Костёр', 'direction': 'Герои у костра в ночном лесу',
             'beats': [{'time': 1.5, 'action': 'подбрасывает ветку'}]},
            {'start': 5, 'end': 10, 'title': 'Дверь', 'direction': 'Старая дверь избушки'}]}}}

    def story_row(self, sid):
        return {'id': sid, 'title': 'Ночной лес', 'settings_json': json.dumps({'visualStyle': 'тёплая акварель'})}

    def latest_final(self, sid, part):
        return {'body': 'Мы развели костёр. Потом скрипнула дверь избушки.'}

    def get_settings(self):
        return {'animModel': 'test-model'}

    def call_sonnet(self, messages, **kw):
        self.calls.append((messages, kw))
        return self.reply


class EngineCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patches = [mock.patch.object(sound_fx, 'AUDIO_ROOT', Path(self.tmp.name)),
                   mock.patch.object(sound_fx, '_loader', lambda: {}),
                   mock.patch.dict(os.environ, {'ELEVENLABS_API_KEY': '', 'FREESOUND_API_KEY': ''})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def effect(self, **kw):
        raw = {'name': 'Треск костра', 'time': 1, 'duration': 2, 'prompt': 'dry wood campfire crackling, close', 'search': 'campfire crackle'}
        raw.update(kw)
        return sound_fx.clean(raw, 120)


class ParseTests(unittest.TestCase):
    def test_export_format_roundtrip(self):
        answer = '''<!-- story-pipeline-sfx {"story": 1} -->
Вот лист эффектов:

# SFX
## SFX 1
- name: Треск костра
- time: 0:01.5
- duration: 6
- kind: ambience
- prompt: dry wood campfire crackling and popping, close, quiet night forest
- search: campfire crackle
- category: fire
- volume: 0.3
- fadeIn: 1
- fadeOut: 1.5
- pan: 0
- cue: c4
- reason: герои греются у костра

## SFX 2
- name: Скрип двери
- time: 7.2
- duration: 1.4
- prompt: old wooden door slowly creaking open, small cabin
- pan: 0.4
'''
        effects, warnings = sound_fx.clean_all(sound_fx.parse(answer), 12)
        self.assertEqual(warnings, [])
        self.assertEqual([e['name'] for e in effects], ['Треск костра', 'Скрип двери'])
        fire, door = effects
        self.assertEqual((fire['time'], fire['duration'], fire['kind'], fire['volume'], fire['cue']), (1.5, 6, 'ambience', .3, 'c4'))
        self.assertEqual((fire['fadeIn'], fire['fadeOut'], fire['category']), (1, 1.5, 'fire'))
        self.assertEqual((door['kind'], door['pan'], door['volume']), ('oneshot', .4, .5))
        self.assertEqual(door['search'], 'old wooden door creaking')  # нет search → ключевые слова из prompt

    def test_json_block_table_and_lines(self):
        block = 'Ответ:\n```json\n{"effects":[{"name":"Шаги","time":"2,5","duration":"1.5 с","prompt":"footsteps on snow"}]}\n```'
        self.assertEqual(sound_fx.parse(block)[0]['time'], '2,5')
        table = '| time | name | duration | prompt |\n|---|---|---|---|\n| 1.5 | Шаги | 2 | footsteps on gravel |\n| 0:04 | Дверь | 1 | door slam |'
        rows = sound_fx.parse(table)
        self.assertEqual([r['name'] for r in rows], ['Шаги', 'Дверь'])
        lines = sound_fx.parse('0:12.4 — Скрип двери (1.5 с): old wooden door creaking open\n3–5 с — Дождь: rain on window')
        effects, _ = sound_fx.clean_all(lines, 30)
        self.assertEqual([(e['time'], e['duration'], e['name']) for e in effects], [(3, 2, 'Дождь'), (12.4, 1.5, 'Скрип двери')])

    def test_russian_keys_and_heading(self):
        text = '### Эффект 1 — Треск костра (0:03)\n- Начало: 0:03\n- Длительность: 6 с\n- Тип: фон\n- Описание: campfire crackling\n- Громкость: 30%\n'
        effect, = sound_fx.clean_all(sound_fx.parse(text), 30)[0]
        self.assertEqual((effect['name'], effect['time'], effect['duration'], effect['kind'], effect['volume']),
                         ('Треск костра', 3, 6, 'ambience', .3))

    def test_empty_or_garbage_rejected(self):
        for text in ('', '   ', 'просто текст без эффектов'):
            with self.assertRaises(ValueError):
                sound_fx.parse(text)


class CleanTests(unittest.TestCase):
    def test_values_clamped_with_warnings(self):
        warnings = []
        e = sound_fx.clean({'name': 'Гул', 'time': '8', 'duration': 40, 'prompt': 'low hum'}, 10, warnings)
        self.assertEqual(e['duration'], 2)  # не дальше конца ролика
        long = sound_fx.clean({'name': 'Удар', 'time': 0, 'duration': 40, 'prompt': 'punch'}, 60, warnings)
        self.assertEqual(long['duration'], 15)
        self.assertTrue(any('сокращена' in w for w in warnings))
        bed = sound_fx.clean({'name': 'Лес', 'time': 5, 'duration': 600, 'kind': 'ambience', 'prompt': 'forest ambience'}, 30)
        self.assertEqual(bed['duration'], 25)
        self.assertAlmostEqual(sound_fx.clean({'time': 1, 'prompt': 'x', 'volume': '-12 dB'}, 10)['volume'], .251, places=3)
        self.assertEqual(sound_fx.clean({'time': 1, 'prompt': 'x', 'pan': 'слева'}, 10)['pan'], -.6)
        with self.assertRaises(ValueError):
            sound_fx.clean({'name': 'Поздно', 'time': 50, 'prompt': 'x'}, 10)
        with self.assertRaises(ValueError):
            sound_fx.clean({'time': 1}, 10)

    def test_untrusted_source_is_sanitized(self):
        good = {'engine': 'freesound', 'key': '0123456789abcdef01234567', 'clip': 'https://evil.example/x.wav', 'gain': 99, 'title': 't'}
        e = sound_fx.clean({'time': 1, 'prompt': 'x', 'source': good}, 10)
        self.assertNotIn('clip', e['source'])
        self.assertEqual(e['source']['gain'], 64)
        for bad in ({'engine': 'evil', 'key': '0123456789abcdef'}, {'engine': 'procedural', 'key': '../../etc/passwd'}):
            self.assertNotIn('source', sound_fx.clean({'time': 1, 'prompt': 'x', 'source': bad}, 10))

    def test_ids_unique_and_limit(self):
        raw = [{'id': 'same', 'time': i % 9, 'prompt': f'click {i}'} for i in range(sound_fx.MAX_EFFECTS + 10)]
        effects, warnings = sound_fx.clean_all(raw, 10)
        self.assertEqual(len(effects), sound_fx.MAX_EFFECTS)
        self.assertEqual(len({e['id'] for e in effects}), len(effects))
        self.assertTrue(any('Оставлены первые' in w for w in warnings))
        self.assertEqual([e['time'] for e in effects], sorted(e['time'] for e in effects))

    def test_time_helpers(self):
        self.assertEqual(sound_fx.seconds('1:02:03'), 3723)
        self.assertEqual(sound_fx.seconds('12,5 с'), 12.5)
        self.assertIsNone(sound_fx.seconds('abc'))
        self.assertEqual(sound_fx.span('12.4–18'), (12.4, 18.0))
        self.assertEqual(sound_fx.span('0:12 → 0:18'), (12.0, 18.0))
        segments = [{'oldStart': 0, 'oldEnd': 5, 'start': 0, 'end': 6}, {'oldStart': 5, 'oldEnd': 10, 'start': 6, 'end': 11}]
        self.assertEqual([sound_fx.forward(t, segments) for t in (2.5, 7.5, 12)], [3.0, 8.5, 13])

    def test_effect_follows_its_cue_after_revoicing(self):
        effects = [sound_fx.clean({'time': 2, 'duration': 1, 'prompt': 'door', 'cue': 'c1'}, 20)]
        sound_fx.anchor(effects, [{'key': 'c1', 'start': 1.5}], 20)
        self.assertEqual(effects[0]['offset'], .5)
        sound_fx.anchor(effects, [{'key': 'c1', 'start': 3.0}], 20)
        self.assertEqual(effects[0]['time'], 3.5)

    def test_v2_detection_and_pan(self):
        self.assertTrue(sound_fx.is_v2({'effectsEngine': 'sfx-v2'}))
        self.assertTrue(sound_fx.is_v2({'effects': [{'time': 1, 'prompt': 'x'}]}))
        self.assertFalse(sound_fx.is_v2({'effects': [{'time': 1, 'duration': 1, 'type': 'hit', 'volume': .4}]}))
        self.assertFalse(sound_fx.is_v2({'effects': [{'time': 1, 'layers': [{}], 'prompt': 'x'}]}))
        self.assertFalse(sound_fx.is_v2({}))
        self.assertIn('c1=0.0000*c1', sound_fx._pan_filter(-1))
        self.assertIn('c0=0.0000*c0', sound_fx._pan_filter(1))


class ExportTaskTests(EngineCase):
    def test_markdown_task_contains_storyboard_cues_and_format(self):
        api = FakeApi()
        data = {'animationId': 7, 'duration': 11, 'effectsLevel': 'high', 'direction': 'больше леса',
                'cues': [{'key': 'c1', 'start': 0.4, 'end': 3, 'text': 'Мы развели | костёр'}],
                'timeMap': [{'oldStart': 0, 'oldEnd': 5, 'start': 0, 'end': 6}, {'oldStart': 5, 'oldEnd': 10, 'start': 6, 'end': 11}]}
        task = sound_fx.export(api, 1, 1, data)
        md = task['markdown']
        self.assertEqual(task['filename'], 'sfx-task-story1-part1.md')
        self.assertTrue(md.startswith('<!-- story-pipeline-sfx '))
        self.assertIn('«Ночной лес»', md)
        self.assertIn('### Сцена 2 · 6–11 с · Дверь', md)  # время по итоговому таймлайну после озвучки
        self.assertIn('- 1.8 с — подбрасывает ветку', md)
        self.assertIn('| c1 | 0.4 | 3 | Мы развели / костёр |', md)
        self.assertIn('Пожелания автора: больше леса', md)
        self.assertIn('## SFX 1', md)
        self.assertIn('подробный foley', md)
        with self.assertRaises(ValueError):
            sound_fx.export(api, 1, 1, dict(data, animationId=99))
        with self.assertRaises(ValueError):
            sound_fx.export(api, 1, 1, dict(data, effectsLevel='extreme'))


class SynthTests(EngineCase):
    def test_every_recipe_renders_requested_length(self):
        ambience = {'fire', 'rain', 'wind', 'water', 'waves', 'crowd', 'train', 'engine', 'electric', 'birds', 'crickets', 'drone', 'room'}
        seen = set()
        for name, title, _, words in sound_fx.RECIPES:
            if name in seen:
                continue
            seen.add(name)
            kind = 'ambience' if name in ambience else 'transition' if name == 'whoosh' else 'oneshot'
            length = 4.0 if kind == 'ambience' else 1.2
            effect = {'prompt': words[0] + ' sound', 'search': words[0], 'name': title, 'kind': kind, 'duration': length, 'variant': 0}
            with self.subTest(recipe=name):
                out = Path(self.tmp.name) / f'{name}.wav'
                meta = sound_fx.synthesize(effect, out)
                self.assertEqual(meta['recipe'], name)
                got, rate, channels = probe(out)
                self.assertAlmostEqual(got, length, delta=.06)
                self.assertEqual((rate, channels), (sound_fx.RATE, 2))
                self.assertGreater(mean_db(out), -70)

    def test_procedural_is_deterministic_per_variant(self):
        effect = self.effect(variant=0)
        a, b = Path(self.tmp.name) / 'a.wav', Path(self.tmp.name) / 'b.wav'
        sound_fx.synthesize(effect, a)
        sound_fx.synthesize(effect, b)
        self.assertEqual(a.read_bytes(), b.read_bytes())
        self.assertNotEqual(sound_fx.cache_key('procedural', effect), sound_fx.cache_key('procedural', dict(effect, variant=1)))


class EngineTests(EngineCase):
    @classmethod
    def setUpClass(cls):
        cls.audio_dir = tempfile.TemporaryDirectory()
        path = Path(cls.audio_dir.name) / 'noise.mp3'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'anoisesrc=d=2.5:c=pink:a=0.3', '-ac', '2',
                        '-c:a', 'libmp3lame', '-b:a', '128k', str(path)], check=True)
        cls.mp3 = path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.audio_dir.cleanup()

    @staticmethod
    def http_error(code, body):
        return urllib.error.HTTPError('https://api.example', code, 'error', {}, io.BytesIO(json.dumps(body).encode()))

    def test_elevenlabs_request_cache_and_reuse(self):
        calls = []

        def http(url, **kw):
            calls.append((url, kw))
            return self.mp3

        effect = self.effect(kind='ambience', duration=45, prompt='quiet night forest ambience, distant owl')
        with mock.patch.object(sound_fx, '_http', http):
            source = sound_fx.ensure(1, 1, effect, 'auto', {'elevenlabs': 'el-key', 'freesound': ''})
            body = json.loads(calls[0][1]['body'])
            self.assertEqual((body['duration_seconds'], body['loop'], body['model_id']), (20.0, True, 'eleven_text_to_sound_v2'))
            self.assertEqual(calls[0][1]['headers']['xi-api-key'], 'el-key')
            self.assertEqual(source['engine'], 'elevenlabs')
            self.assertNotIn('fallback', source)
            folder = sound_fx.cache_dir(1, 1)
            for ext in ('wav', 'mp3', 'json'):
                self.assertTrue((folder / f'{source["key"]}.{ext}').is_file())
            self.assertTrue(sound_fx.CLIP_URL.fullmatch(source['clip']))
            # Громкость, время и фейды не меняют звук — клип берётся из кэша без нового запроса.
            again = sound_fx.ensure(1, 1, dict(effect, volume=.9, time=3, source=source), 'auto', {'elevenlabs': 'el-key', 'freesound': ''})
            self.assertEqual((again['key'], len(calls)), (source['key'], 1))
            sound_fx.ensure(1, 1, dict(effect, prompt='heavy rain on a tin roof', source=source), 'auto', {'elevenlabs': 'el-key', 'freesound': ''})
            self.assertEqual(len(calls), 2)

    def test_elevenlabs_bad_key_falls_back_once(self):
        calls = []

        def http(url, **kw):
            calls.append(url)
            raise self.http_error(401, {'detail': {'status': 'invalid_api_key', 'message': 'Invalid API key'}})

        disabled, k = {}, {'elevenlabs': 'bad', 'freesound': ''}
        with mock.patch.object(sound_fx, '_http', http):
            first = sound_fx.ensure(1, 1, self.effect(), 'elevenlabs', k, disabled)
            second = sound_fx.ensure(1, 1, self.effect(name='Шаги', prompt='footsteps on snow', search='snow footsteps'), 'elevenlabs', k, disabled)
        self.assertEqual(len(calls), 1)  # ключ отключён до конца задачи
        for source in (first, second):
            self.assertEqual(source['engine'], 'procedural')
            self.assertTrue(source['fallback'])
            self.assertIn('invalid_api_key', source['error'])
        self.assertIn('elevenlabs', disabled)

    def test_missing_key_uses_synthesis_with_hint(self):
        source = sound_fx.ensure(1, 1, self.effect(), 'freesound', {'elevenlabs': '', 'freesound': ''})
        self.assertEqual(source['engine'], 'procedural')
        self.assertTrue(source['fallback'])
        self.assertIn('не задан API-ключ', source['error'])
        plain = sound_fx.ensure(1, 1, self.effect(), 'auto', {'elevenlabs': '', 'freesound': ''})
        self.assertNotIn('fallback', plain)

    def test_freesound_prefers_cc0_and_keeps_attribution(self):
        results = [
            {'id': 1, 'name': 'nc fire', 'username': 'a', 'license': 'http://creativecommons.org/licenses/by-nc/3.0/', 'duration': 3,
             'previews': {'preview-hq-mp3': 'https://cdn.freesound.org/previews/1.mp3'}, 'num_downloads': 9000, 'avg_rating': 5},
            {'id': 2, 'name': 'fire by', 'username': 'bob', 'license': 'https://creativecommons.org/licenses/by/4.0/', 'duration': 3,
             'previews': {'preview-hq-mp3': 'https://cdn.freesound.org/previews/2.mp3'}, 'url': 'https://freesound.org/s/2/',
             'num_downloads': 100, 'avg_rating': 4},
            {'id': 3, 'name': 'fire zero', 'username': 'ann', 'license': 'http://creativecommons.org/publicdomain/zero/1.0/', 'duration': 3,
             'previews': {'preview-hq-mp3': 'https://cdn.freesound.org/previews/3.mp3'}, 'url': 'https://freesound.org/s/3/',
             'num_downloads': 100, 'avg_rating': 4},
            {'id': 4, 'name': 'evil', 'username': 'x', 'license': 'http://creativecommons.org/publicdomain/zero/1.0/', 'duration': 3,
             'previews': {'preview-hq-mp3': 'https://evil.example/4.mp3'}, 'num_downloads': 99999, 'avg_rating': 5},
        ]
        fetched = []

        def http(url, **kw):
            if url.startswith(sound_fx.FREESOUND_URL):
                self.assertEqual(kw['headers']['Authorization'], 'Token fs-key')
                self.assertIn('-music', url)
                return json.dumps({'results': results}).encode()
            fetched.append(url)
            return self.mp3

        k = {'elevenlabs': '', 'freesound': 'fs-key'}
        with mock.patch.object(sound_fx, '_http', http):
            zero = sound_fx.ensure(1, 1, self.effect(), 'auto', k)
            by = sound_fx.ensure(1, 1, self.effect(variant=1), 'auto', k)
        self.assertEqual(fetched, ['https://cdn.freesound.org/previews/3.mp3', 'https://cdn.freesound.org/previews/2.mp3'])
        self.assertEqual((zero['license'], zero['author'], zero.get('attribution')), ('CC0', 'ann', None))
        self.assertEqual((by['license'], by['attribution'], by['link']), ('CC BY 4.0', True, 'https://freesound.org/s/2/'))
        credits = sound_fx.credits([{'source': zero}, {'source': by}, {'source': by}])
        self.assertEqual([c['attribution'] for c in credits], [False, True])

    def test_license_and_levels(self):
        self.assertEqual(sound_fx.license_label('http://creativecommons.org/publicdomain/zero/1.0/'), ('CC0', False))
        self.assertEqual(sound_fx.license_label('https://creativecommons.org/licenses/by/3.0/'), ('CC BY 3.0', True))
        self.assertEqual(sound_fx.license_label('Attribution'), ('CC BY 4.0', True))
        for value in ('http://creativecommons.org/licenses/by-nc/3.0/', 'Attribution NonCommercial', 'Sampling+', ''):
            self.assertIsNone(sound_fx.license_label(value))
        self.assertAlmostEqual(sound_fx.mix_gain({'mean': -40, 'peak': -1}, 'ambience'), 10 ** (7 / 20), places=3)
        self.assertAlmostEqual(sound_fx.mix_gain({'mean': -10, 'peak': -1}, 'oneshot'), 10 ** (-6 / 20), places=3)
        self.assertEqual(sound_fx.mix_gain({'mean': -30, 'peak': -1}, 'oneshot'), 1.0)
        self.assertEqual([sound_fx.eleven_length({'kind': 'ambience', 'duration': d}) for d in (3, 12.3, 45)], [5, 13, 20])
        self.assertEqual([sound_fx.eleven_length({'kind': 'oneshot', 'duration': d}) for d in (.2, 1.2, 15)], [.5, 1.5, 15])


class MixTests(EngineCase):
    def test_mix_loops_ambience_and_matches_video_length(self):
        effects, _ = sound_fx.clean_all([
            {'name': 'Дождь', 'time': 0, 'duration': 10, 'kind': 'ambience', 'prompt': 'rain on window', 'volume': .3},
            {'name': 'Дверь', 'time': 4, 'duration': 1, 'prompt': 'door slam', 'pan': .5}], 10)
        warnings = sound_fx.render_effects(1, 1, effects, 'procedural')
        self.assertEqual(warnings, [])
        out = Path(self.tmp.name) / 'effects.wav'
        self.assertEqual(sound_fx.mix(1, 1, effects, 10, out), 2)
        length, rate, channels = probe(out)
        self.assertAlmostEqual(length, 10, delta=.05)
        self.assertEqual((rate, channels), (48000, 2))
        self.assertGreater(mean_db(out), -60)
        silent = Path(self.tmp.name) / 'silent.wav'
        self.assertEqual(sound_fx.mix(1, 1, [], 3, silent), 0)
        self.assertAlmostEqual(probe(silent)[0], 3, delta=.05)

    def test_export_recreates_missing_clips(self):
        project = {'effectsEngine': 'sfx-v2', 'sfxEngine': 'procedural', 'effects': [
            {'name': 'Шаги', 'time': 1, 'duration': 1.5, 'prompt': 'footsteps on gravel', 'cue': 'c1', 'offset': .2},
            {'name': 'Ключи', 'time': 3, 'duration': .8, 'prompt': 'keys jingle',
             'source': {'engine': 'procedural', 'key': 'f' * 24}}]}  # клипа нет в кэше
        out = Path(self.tmp.name) / 'export.wav'
        mixed = sound_fx.mix_for_export(1, 1, project, [{'key': 'c1', 'start': 2.0, 'end': 3}], 6, out)
        self.assertEqual(mixed, 2)
        self.assertAlmostEqual(probe(out)[0], 6, delta=.05)

    def test_video_export_mixes_v2_effects(self):
        import secrets
        import video_export as video
        with mock.patch.object(video, 'FOLDER', Path(self.tmp.name) / 'exports'):
            jid = secrets.token_hex(12)
            video.folder(jid).mkdir(parents=True)
            (video.folder(jid) / 'job.json').write_text(json.dumps({'id': jid, 'status': 'running', 'storyId': 1}))
            project = {'effectsEngine': 'sfx-v2', 'sfxEngine': 'procedural', 'effectsVolume': .5,
                       'effects': [{'name': 'Удар', 'time': .5, 'duration': 1, 'prompt': 'heavy punch impact'}]}
            video.mix_audio(jid, {'duration': 3, 'tracks': [], 'audioProject': project, 'cues': [], 'part': 1})
            mix = video.folder(jid) / 'mix.wav'
            self.assertAlmostEqual(probe(mix)[0], 3, delta=.05)
            self.assertGreater(mean_db(mix), -70)
            self.assertTrue((video.folder(jid) / 'effects.wav').is_file())

    def test_prune_keeps_current_clips(self):
        folder = sound_fx.cache_dir(1, 1)
        folder.mkdir(parents=True)
        for n, key in enumerate(('a' * 16, 'b' * 16, 'c' * 16)):
            for ext in ('wav', 'json'):
                path = folder / f'{key}.{ext}'
                path.write_bytes(b'x' * 600)
                os.utime(path, (time.time() - 1000 + n, time.time() - 1000 + n))
        with mock.patch.object(sound_fx, 'CACHE_LIMIT', 3000):  # 3600 байт → удаляем самые старые до 80 %
            sound_fx.prune_cache(1, 1, {'a' * 16})
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [f'{k}.{e}' for k in ('a' * 16, 'c' * 16) for e in ('json', 'wav')])


class JobTests(EngineCase):
    def wait(self, job):
        for _ in range(600):
            current = audio_ai.JOBS[job['id']]
            if current['status'] not in ('queued', 'running'):
                return current
            time.sleep(.1)
        self.fail('задача не завершилась')

    def test_import_job_builds_clips(self):
        api = FakeApi()
        text = '## SFX 1\n- name: Треск костра\n- time: 0.5\n- duration: 3\n- kind: ambience\n- prompt: campfire crackling\n- cue: c1\n\n' \
               '## SFX 2\n- name: Скрип двери\n- time: 6\n- duration: 1\n- prompt: old door creak\n'
        job = sound_fx.start(api, 1, 1, 'import', {'animationId': 7, 'duration': 10, 'engine': 'procedural', 'text': text,
                                                     'cues': [{'key': 'c1', 'start': 0.2, 'end': 2}]})
        done = self.wait(job)
        self.assertEqual(done['status'], 'done', done.get('message'))
        result = done['result']
        self.assertEqual((result['effectsEngine'], result['sfxEngine'], result['action']), ('sfx-v2', 'procedural', 'import'))
        self.assertEqual([e['source']['engine'] for e in result['effects']], ['procedural', 'procedural'])
        self.assertEqual(result['effects'][0]['offset'], .3)
        self.assertIn('Готово: 2 эффекта', done['message'])
        # Повторная сборка отредактированного листа берёт клипы из кэша.
        edited = [dict(e, volume=.8) for e in result['effects']]
        again = self.wait(sound_fx.start(api, 1, 1, 'render', {'animationId': 7, 'duration': 10, 'engine': 'procedural', 'effects': edited}))
        self.assertEqual([e['source']['key'] for e in again['result']['effects']], [e['source']['key'] for e in result['effects']])

    def test_plan_job_uses_model_reply(self):
        reply = json.dumps({'effects': [{'name': 'Шаги', 'time': 1, 'duration': 1, 'prompt': 'footsteps on snow', 'search': 'snow steps'}]})
        api = FakeApi(reply)
        done = self.wait(sound_fx.start(api, 1, 1, 'plan', {'animationId': 7, 'duration': 10, 'engine': 'procedural', 'effectsLevel': 'low'}))
        self.assertEqual(done['status'], 'done', done.get('message'))
        self.assertEqual((done['result']['model'], done['result']['effectsLevel']), ('test-model', 'low'))
        prompt = api.calls[0][0][0]['content']
        self.assertIn('Данные ролика (JSON)', prompt)
        self.assertIn('Насыщенность низкая', prompt)
        self.assertIn('"title": "Костёр"', prompt)

    def test_bad_requests_rejected_before_job(self):
        api = FakeApi()
        with self.assertRaises(ValueError):
            sound_fx.start(api, 1, 1, 'import', {'animationId': 7, 'duration': 10, 'text': 'нет эффектов'})
        with self.assertRaises(ValueError):
            sound_fx.start(api, 1, 1, 'render', {'animationId': 7, 'duration': 10, 'effects': 'x'})
        with self.assertRaises(ValueError):
            sound_fx.start(api, 1, 1, 'plan', {'animationId': 7, 'duration': 0})
        with self.assertRaises(ValueError):
            sound_fx.start(api, 1, 1, 'delete', {'animationId': 7, 'duration': 10})


class SunoTests(unittest.TestCase):
    def test_music_job_sends_story_context(self):
        import types
        reply = 'Вот настройки: {"style": "warm acoustic folk, calm, 70 BPM, fingerpicked guitar, no drums", "exclude": "heavy drums", "title": "Night Fire"}'
        api = FakeApi(reply)
        api.studio = types.SimpleNamespace(decode=json.loads)
        job = audio_ai.start(api, 1, 1, {'mode': 'music-prompt', 'animationId': 7, 'duration': 10, 'direction': 'спокойно'})
        for _ in range(100):
            if audio_ai.JOBS[job['id']]['status'] not in ('queued', 'running'):
                break
            time.sleep(.05)
        done = audio_ai.JOBS[job['id']]
        self.assertEqual(done['status'], 'done', done.get('message'))
        self.assertEqual(done['result']['suno'], {'style': 'warm acoustic folk, calm, 70 BPM, fingerpicked guitar, instrumental',
                                                  'exclude': 'vocals, choir, spoken word, drums, heavy drums', 'title': 'Night Fire'})
        self.assertEqual(done['result']['musicPrompt'], done['result']['suno']['style'])
        context = json.loads(api.calls[0][0][0]['content'].split('\n\n', 1)[1].rsplit('\n\n', 1)[-1])
        self.assertEqual((context['title'], context['durationSeconds'], context['wishes']), ('Ночной лес', 10, 'спокойно'))
        self.assertEqual((context['visualStyle'], context['scenes']), ('тёплая акварель', ['Костёр', 'Дверь']))
        self.assertIn('скрипнула дверь', context['script'])

    def test_style_is_positive_and_exclude_collects_negatives(self):
        suno = audio_ai.suno_fields({
            'style': '80s synthwave, dreamy, 72 BPM, warm analog pads, driven by soft piano, in the style of Hans Zimmer, '
                     'like Ludovico Einaudi, no drums, without vocals, female vocals, 2:30, 60 seconds, 1960s soul',
            'exclude': 'no heavy drums, bass drops', 'title': '"Quiet Night."'})
        self.assertEqual(suno['style'], '80s synthwave, dreamy, 72 BPM, warm analog pads, driven by soft piano, 1960s soul, instrumental')
        self.assertEqual(suno['exclude'], 'vocals, choir, spoken word, drums, heavy drums, bass drops')
        self.assertEqual(suno['title'], 'Quiet Night')

    def test_plain_text_reply_from_custom_prompt(self):
        import types
        api = FakeApi('Calm cinematic ambient, soft piano, warm strings, 70 BPM, no vocals')
        api.studio = types.SimpleNamespace(decode=json.loads)
        job = audio_ai.start(api, 1, 1, {'mode': 'music-prompt', 'animationId': 7, 'duration': 10})
        for _ in range(100):
            if audio_ai.JOBS[job['id']]['status'] not in ('queued', 'running'):
                break
            time.sleep(.05)
        done = audio_ai.JOBS[job['id']]
        self.assertEqual(done['status'], 'done', done.get('message'))
        self.assertEqual(done['result']['suno']['style'], 'Calm cinematic ambient, soft piano, warm strings, 70 BPM, instrumental')

    def test_limits_and_defaults(self):
        suno = audio_ai.suno_fields({'style': ', '.join(f'texture {i}' for i in range(400))})
        self.assertLessEqual(len(suno['style']), audio_ai.STYLE_LIMIT)
        self.assertEqual(suno['title'], 'Story Theme')
        self.assertTrue(suno['exclude'].startswith('vocals, choir, spoken word'))
        self.assertEqual(audio_ai.suno_fields({'musicPrompt': 'lo-fi, mellow'})['style'], 'lo-fi, mellow, instrumental')
        with self.assertRaises(ValueError):
            audio_ai.suno_fields({'style': 'no drums, vocals'})


if __name__ == '__main__':
    unittest.main()
