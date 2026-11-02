import json
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import speech_speed
import voice_first


def probe(audio):
    with tempfile.NamedTemporaryFile(suffix='.mp3') as file:
        file.write(audio)
        file.flush()
        return float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                              '-of', 'default=nw=1:nk=1', file.name]))


def tone(seconds=3.0):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'tone.mp3'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'sine=frequency=330:duration={seconds}',
                        '-c:a', 'libmp3lame', '-q:a', '4', str(path)], check=True)
        return path.read_bytes()


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'нужен ffmpeg')
class SpeechSpeedTests(unittest.TestCase):
    def setUp(self):
        self.audio = tone()
        self.db = sqlite3.connect(':memory:', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(Path(__file__).with_name('schema.sql').read_text())
        self.db.execute("INSERT INTO stories(id,title,settings_json,created_at,updated_at) VALUES (1,'Test','{}','now','now')")
        self.db.execute("INSERT INTO voices(id,name) VALUES ('voice','Narrator')")
        self.store = SimpleNamespace(lock=threading.RLock(), x=self.db.execute,
                                     one=lambda sql, args=(): self.db.execute(sql, args).fetchone(),
                                     q=lambda sql, args=(): self.db.execute(sql, args).fetchall())
        self.api = SimpleNamespace(store=self.store, now=lambda: 'now',
                                   story_row=lambda sid: self.db.execute('SELECT * FROM stories WHERE id=?', (sid,)).fetchone(),
                                   latest_final=lambda sid, part: {'body': 'Первая. Вторая.'},
                                   split_cues=lambda text: ['Первая.', 'Вторая.'],
                                   get_settings=lambda: {'fishModel': 'fish'}, FISH_MODELS=['fish'],
                                   call_fish_tts=Mock(return_value=self.audio))
        self.handler = SimpleNamespace(ok=lambda value: value)

    def tearDown(self):
        self.db.close()

    def post(self, action, **data):
        return voice_first.post(self.api, self.handler, 1, action, {'part': 1, **data})

    def voice(self):
        draft = self.post('prepare')['draft']
        self.post('save', cues=draft['cues'], assign={'c1': 'voice', 'c2': 'voice'})
        with patch.object(voice_first, 'duration', side_effect=probe):
            self.post('tts', key='c1')
            return self.post('tts', key='c2')['draft']

    def audio_of(self, tid, table='voice_audio'):
        row = self.db.execute(f'SELECT audio FROM {table} WHERE track_id=?', (tid,)).fetchone()
        return bytes(row['audio']) if row else None

    def test_speed_range_and_step(self):
        self.assertEqual(speech_speed.normalize('1.5'), 1.5)
        self.assertEqual(speech_speed.normalize(1.05), 1.05)
        self.assertEqual(speech_speed.normalize('1.35'), 1.35)
        self.assertEqual(speech_speed.normalize(2), 2.0)
        for bad in (0.5, 0.95, 1.03, 2.05, 3, True, None, 'fast', float('nan')):
            with self.assertRaises(ValueError):
                speech_speed.normalize(bad)

    def test_tempo_shortens_without_losing_original(self):
        self.assertEqual(speech_speed.tempo(self.audio, 1), self.audio)
        self.assertAlmostEqual(probe(speech_speed.tempo(self.audio, 2)), probe(self.audio) / 2, delta=0.15)

    def test_draft_speed_retimes_and_restores(self):
        draft = self.voice()
        tid = draft['tracks']['c1']['id']
        base = draft['tracks']['c1']['duration']
        state, applied = speech_speed.change(self.api, 1, {'part': 1, 'speed': 2}, probe)
        self.assertTrue(applied)
        track = state['speechDrafts']['1']['tracks']['c1']
        self.assertAlmostEqual(track['duration'], base / 2, delta=0.15)
        self.assertEqual(self.audio_of(tid, 'voice_audio_original'), self.audio)
        self.assertNotEqual(self.audio_of(tid), self.audio)
        shot = voice_first.snapshot(self.api, 1, 1)
        self.assertAlmostEqual(shot['cues'][1]['start'], track['duration'] + 0.15, delta=0.001)
        state, _ = speech_speed.change(self.api, 1, {'part': 1, 'speed': 1}, probe)
        self.assertEqual(self.audio_of(tid), self.audio)
        self.assertIsNone(self.audio_of(tid, 'voice_audio_original'))
        self.assertAlmostEqual(state['speechDrafts']['1']['tracks']['c1']['duration'], base, delta=0.05)

    def test_new_speech_uses_selected_speed(self):
        self.post('prepare')
        speech_speed.change(self.api, 1, {'part': 1, 'speed': 1.5}, probe)
        draft = self.voice()
        self.assertEqual(draft['speed'], 1.5)
        self.assertAlmostEqual(draft['tracks']['c1']['duration'], probe(self.audio) / 1.5, delta=0.15)
        self.assertEqual(self.audio_of(draft['tracks']['c1']['id'], 'voice_audio_original'), self.audio)

    def test_animation_tracks_and_snapshot_lock(self):
        aid = self.db.execute("INSERT INTO animations(story_id,part,version,html,brief,created_at) VALUES (1,1,1,'html','','now')").lastrowid
        tid = self.db.execute("INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,created_at)"
                              " VALUES (1,1,?,'c1','voice','fish','Первая.','Первая.',1,1,'now')", (aid,)).lastrowid
        self.db.execute('INSERT INTO voice_audio(track_id,audio) VALUES (?,?)', (tid, self.audio))
        state, _ = speech_speed.change(self.api, 1, {'animationId': aid, 'speed': 2}, probe)
        self.assertEqual(state['voiceSpeeds'][str(aid)], 2)
        self.assertAlmostEqual(probe(self.audio_of(tid)), probe(self.audio) / 2, delta=0.15)
        settings = json.loads(self.api.story_row(1)['settings_json'])
        settings['speechSnapshots'] = {str(aid): 'hash'}
        self.db.execute('UPDATE stories SET settings_json=? WHERE id=1', (json.dumps(settings),))
        with self.assertRaises(ValueError):
            speech_speed.change(self.api, 1, {'animationId': aid, 'speed': 1}, probe)


if __name__ == '__main__':
    unittest.main()
