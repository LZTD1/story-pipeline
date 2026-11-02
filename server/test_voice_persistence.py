import tempfile
import unittest
from pathlib import Path

import app


class VoicePersistenceTests(unittest.TestCase):
    def test_default_voices_seed_only_on_new_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'story.db'
            store = app.Store(path)
            defaults = store.q('SELECT id FROM voices ORDER BY id')
            self.assertGreater(len(defaults), 0)
            deleted = defaults[0]['id']
            store.x('DELETE FROM voices WHERE id=?', (deleted,))
            store.conn.close()

            reopened = app.Store(path)
            self.assertIsNone(reopened.one('SELECT id FROM voices WHERE id=?', (deleted,)))
            reopened.x('DELETE FROM voices')
            reopened.conn.close()

            empty = app.Store(path)
            self.assertEqual(empty.q('SELECT id FROM voices'), [])
            empty.conn.close()
