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


if __name__ == '__main__':
    unittest.main()
