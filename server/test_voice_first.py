import json
import sqlite3
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import voice_first
import scene_pipeline
import app


class SpeechWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(Path(__file__).with_name('schema.sql').read_text())
        self.db.execute("INSERT INTO stories(id,title,settings_json,created_at,updated_at) VALUES (1,'Test','{}','now','now')")
        self.db.execute("INSERT INTO voices(id,name) VALUES ('voice','Narrator')")
        self.store = SimpleNamespace(lock=threading.RLock(), x=self.db.execute,
                                     one=lambda sql, args=(): self.db.execute(sql, args).fetchone(),
                                     q=lambda sql: self.db.execute(sql).fetchall())
        self.api = SimpleNamespace(store=self.store, now=lambda: 'now',
                                   story_row=lambda sid: self.db.execute('SELECT * FROM stories WHERE id=?', (sid,)).fetchone(),
                                   latest_final=lambda sid, part: {'body': 'Первая. Вторая.'},
                                   split_cues=lambda text: ['Первая.', 'Вторая.'],
                                   split_speech_chunk=app.split_speech_chunk,
                                   get_settings=lambda: {'fishModel': 'fish'}, FISH_MODELS=['fish'],
                                   call_fish_tts=Mock(return_value=b'audio'))
        self.handler = SimpleNamespace(ok=lambda value: value)

    def tearDown(self):
        self.db.close()

    def post(self, action, **data):
        return voice_first.post(self.api, self.handler, 1, action, {'part': 1, **data})

    def prepare_audio(self):
        draft = self.post('prepare')['draft']
        self.post('save', cues=draft['cues'], assign={'c1': 'voice', 'c2': 'voice'})
        with patch.object(voice_first, 'duration', return_value=2.5):
            self.post('tts', key='c1')
            self.post('tts', key='c2')

    def test_prepare_without_animation_and_persist_mode(self):
        self.post('workflow', mode='voice-first')
        self.assertEqual(voice_first.settings(self.api, 1)['workflowMode'], 'voice-first')
        self.assertEqual(len(self.post('prepare')['draft']['cues']), 2)
        with self.assertRaises(ValueError):
            voice_first.snapshot(self.api, 1, 1)

    def test_real_durations_and_stale_text(self):
        self.prepare_audio()
        shot = voice_first.snapshot(self.api, 1, 1)
        self.assertEqual(shot['cues'][1]['start'], 2.65)
        self.assertEqual(shot['cues'][1]['end'], 5.15)
        self.assertEqual(shot['duration'], 5.65)
        draft = self.post('prepare')['draft']
        draft['cues'][0]['text'] = 'Изменено'
        self.post('save', cues=draft['cues'], assign=draft['assign'])
        with self.assertRaises(ValueError):
            voice_first.snapshot(self.api, 1, 1)

    def test_reload_rebuilds_lines_from_new_script_and_resets_audio(self):
        self.prepare_audio()
        self.assertFalse(self.post('prepare')['scriptChanged'])
        self.api.latest_final = lambda sid, part: {'body': 'Новая первая. Новая вторая. Третья.'}
        self.api.split_cues = lambda text: ['Новая первая.', 'Новая вторая.', 'Третья.']
        self.assertTrue(self.post('prepare')['scriptChanged'])
        result = self.post('reload')
        self.assertFalse(result['scriptChanged'])
        self.assertEqual([c['text'] for c in result['draft']['cues']], ['Новая первая.', 'Новая вторая.', 'Третья.'])
        self.assertEqual(result['draft']['tracks'], {})
        self.assertEqual(result['draft']['assign'], {'c1': 'voice', 'c2': 'voice', 'c3': 'voice'})
        with self.assertRaises(ValueError):
            voice_first.snapshot(self.api, 1, 1)

    def test_old_draft_without_source_detects_changed_script(self):
        draft = self.post('prepare')['draft']
        state = voice_first.settings(self.api, 1)
        del state['speechDrafts']['1']['source']
        voice_first.save(self.api, 1, state)
        self.assertFalse(self.post('prepare')['scriptChanged'])
        self.api.split_cues = lambda text: ['Совсем другое.']
        self.assertTrue(self.post('prepare')['scriptChanged'])

    def test_snapshot_copies_audio_and_keeps_old_version(self):
        self.prepare_audio()
        shot = voice_first.snapshot(self.api, 1, 1)
        cur = self.db.execute("INSERT INTO animations(story_id,part,version,html,brief,created_at) VALUES (1,1,1,'html','','now')")
        aid = cur.lastrowid
        voice_first.attach(self.api, 1, aid, shot)
        rows = self.db.execute('SELECT * FROM voicetracks WHERE anim_id=?', (aid,)).fetchall()
        self.assertEqual(len(rows), 2)
        state = voice_first.settings(self.api, 1)
        self.assertEqual(state['speechSnapshots'][str(aid)], shot['fingerprint'])
        self.assertEqual(state['voiceAssignments'][str(aid)]['c1'], 'voice')
        self.assertEqual(self.db.execute('SELECT audio FROM voice_audio WHERE track_id=?', (rows[0]['id'],)).fetchone()['audio'], b'audio')

    def test_invalid_model_and_cross_part_audio_rejected(self):
        self.prepare_audio()
        with self.assertRaises(ValueError):
            self.post('tts', key='c1', model='not-fish')
        state = voice_first.settings(self.api, 1)
        state['speechDrafts']['2'] = state['speechDrafts']['1']
        voice_first.save(self.api, 1, state)
        with self.assertRaises(ValueError):
            voice_first.snapshot(self.api, 1, 2)

    def test_long_speech_can_use_more_than_twelve_scenes(self):
        plan = {'concept': 'Idea', 'styleBible': 'Style', 'scenes': [
            {'title': f'Scene {i}', 'direction': 'Act', 'start': i * 15, 'end': (i + 1) * 15}
            for i in range(20)]}
        self.assertEqual(len(scene_pipeline.parse_plan(json.dumps(plan), 300)['scenes']), 20)
        self.assertIn('20–21', scene_pipeline.plan_prompt('Script', 'Brief', 300))

    def test_configurable_scene_limits(self):
        plan = {'concept': 'Idea', 'styleBible': 'Style', 'scenes': [
            {'title': f'Scene {i}', 'direction': 'Act', 'start': i * 20, 'end': (i + 1) * 20}
            for i in range(3)]}
        self.assertEqual(len(scene_pipeline.parse_plan(json.dumps(plan), 60, 20, 2, 6)['scenes']), 3)
        self.assertIn('3–6', scene_pipeline.plan_prompt('Script', 'Brief', 60, 20, 2, 6))
        with self.assertRaises(ValueError):
            scene_pipeline.parse_plan(json.dumps(plan), 60, 15, 2, 6)

    def test_split_script_long_paragraph_without_losing_words(self):
        text = ' '.join(f'слово{i}' for i in range(80))
        chunks = app.split_cues(text)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(' '.join(chunks), text)
        self.assertTrue(all(len(chunk.split()) <= 20 and len(chunk) <= 130 for chunk in chunks))

    def test_long_sentence_stays_whole_within_hard_limit(self):
        text = ('Что вы сделаете, если прямо сейчас моргнете и окажетесь в две тысячи '
                'десятом году и у вас есть ровно тридцать дней, чтобы стать богатым?')
        self.assertEqual(app.split_speech_chunk(text), [text])

    def test_comma_just_after_soft_limit_is_used(self):
        left = [f'с{i}' for i in range(1, 22)]
        left[-1] += ','
        text = ' '.join(left + [f'х{i}' for i in range(1, 15)]) + '?'
        chunks = app.split_speech_chunk(text)
        self.assertEqual(chunks[0], ' '.join(left))
        self.assertEqual(' '.join(chunks), text)

    def test_dash_is_used_as_clause_boundary(self):
        left = [f'с{i}' for i in range(1, 22)]
        text = ' '.join(left + ['—'] + [f'х{i}' for i in range(1, 15)]) + '?'
        chunks = app.split_speech_chunk(text)
        self.assertEqual(chunks[0], ' '.join(left + ['—']))
        self.assertEqual(' '.join(chunks), text)

    def test_conjunction_is_used_without_punctuation(self):
        first = [f'с{i}' for i in range(1, 16)]
        text = ' '.join(first + ['и'] + [f'х{i}' for i in range(1, 16)])
        chunks = app.split_speech_chunk(text)
        self.assertEqual(chunks[0], ' '.join(first))
        self.assertEqual(len(chunks), 2)

    def test_short_tail_is_not_left_as_separate_cue(self):
        words = [f'с{i}' for i in range(1, 27)]
        words[-1] += ','
        text = ' '.join(words + ['хвост?'])
        self.assertEqual(app.split_speech_chunk(text), [text])

    def test_abbreviations_do_not_end_sentence(self):
        self.assertFalse(app._cue_is_sentence_end('г.'))
        self.assertFalse(app._cue_is_sentence_end('т.д.'))
        self.assertTrue(app._cue_is_sentence_end('конец.'))
        self.assertTrue(app._cue_is_sentence_end('«Готово!»'))

    def test_short_sentences_are_packed_together(self):
        text = 'Он вошёл. Она молчала. Свет мигал.'
        self.assertEqual(app.split_speech_chunk(text), [text])

    def test_split_existing_draft_preserves_text_and_unchanged_tracks(self):
        self.prepare_audio()
        draft = self.post('prepare')['draft']
        text = ' '.join(f'слово{i}' for i in range(45))
        draft['cues'][0]['text'] = text
        self.post('save', cues=draft['cues'], assign=draft['assign'])
        result = self.post('split')['draft']
        self.assertEqual(' '.join(c['text'] for c in result['cues'][:-1]), text)
        self.assertTrue(all(len(c['text'].split()) <= 20 for c in result['cues']))
        self.assertEqual(result['assign']['c1_split1'], 'voice')
        self.assertNotIn('c1', result['tracks'])
        self.assertIn('c2', result['tracks'])
