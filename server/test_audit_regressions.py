import json
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import app
import auth


class AuthRegressionTests(unittest.TestCase):
    def test_unicode_password_and_malformed_tokens_are_safe(self):
        with patch.dict(os.environ, {'MYPWD': 'ёж🔐'}):
            self.assertTrue(auth.check_password('ёж🔐'))
            self.assertFalse(auth.check_password('еж🔐'))
            self.assertTrue(auth.check_token(auth.make_token()))
            for token in (
                None,
                17,
                'v1.é.123.é',
                'v1.' + 'a' * 32 + '.not-a-time.' + 'b' * 32,
                'v1.' + 'a' * 32 + '.123.' + 'é' * 32,
                'v1.' + 'a' * 32 + '.123.' + 'b' * 33,
                'v1.' + 'a' * 32 + '.9' * 200 + '.' + 'b' * 32,
            ):
                with self.subTest(token=repr(token)):
                    self.assertFalse(auth.check_token(token))


class AuditRegressionTests(unittest.TestCase):
    def make_store(self, directory):
        store = app.Store(Path(directory) / 'test.db')
        store.x("INSERT INTO stories(created_at,updated_at,title) VALUES ('now','now','test')")
        return store

    def test_script_jobs_restore_to_their_registry_without_duplicate_database_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self.make_store(directory)
            jobs = [
                ('script:running', {'id': 'running', 'storyId': 1, 'status': 'running'}),
                ('script:done', {'id': 'done', 'storyId': 1, 'status': 'done'}),
                ('script:error', {'id': 'error', 'storyId': 1, 'status': 'error'}),
                ('anim-running', {'id': 'anim-running', 'storyId': 1, 'status': 'queued'}),
                ('anim-done', {'id': 'anim-done', 'storyId': 1, 'status': 'done'}),
            ]
            for job_id, job in jobs:
                store.x('INSERT INTO animation_jobs(id,payload) VALUES (?,?)',
                        (job_id, json.dumps(job)))
            with patch.object(app, 'store', store), \
                    patch.dict(app.SCRIPT_JOBS, {}, clear=True), \
                    patch.dict(app.ANIMATION_JOBS, {}, clear=True):
                app.restore_jobs()
                app.restore_jobs()
                self.assertEqual(set(app.SCRIPT_JOBS), {'running', 'done', 'error'})
                self.assertEqual(set(app.ANIMATION_JOBS), {'anim-running', 'anim-done'})
                self.assertEqual(app.SCRIPT_JOBS['running']['status'], 'error')
                self.assertEqual(app.SCRIPT_JOBS['running']['stage'], 'interrupted')
                self.assertEqual(app.SCRIPT_JOBS['done']['status'], 'done')
                self.assertEqual(app.SCRIPT_JOBS['error']['status'], 'error')
                self.assertEqual(app.ANIMATION_JOBS['anim-running']['stage'], 'interrupted')
                self.assertEqual(app.ANIMATION_JOBS['anim-done']['status'], 'done')
                rows = store.q('SELECT id FROM animation_jobs ORDER BY id')
                self.assertEqual({row['id'] for row in rows}, {job_id for job_id, _ in jobs})
            store.conn.close()

    def test_revision_and_animation_versions_are_allocated_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self.make_store(directory)
            original_one = store.one
            barrier = threading.Barrier(2)

            def synchronize_legacy_version_read(sql, args=()):
                result = original_one(sql, args)
                if 'COALESCE(MAX(version)' in sql:
                    barrier.wait(timeout=5)
                return result

            with patch.object(app, 'store', store), \
                    patch.object(store, 'one', side_effect=synchronize_legacy_version_read):
                with ThreadPoolExecutor(max_workers=2) as workers:
                    revisions = list(workers.map(
                        lambda body: app.add_revision(1, 1, body, 'edit'), ('one', 'two')
                    ))
                self.assertEqual(
                    [row['version'] for row in store.q(
                        'SELECT version FROM revisions WHERE story_id=1 AND part=1 ORDER BY version'
                    )],
                    [1, 2],
                )

                barrier.reset()
                with ThreadPoolExecutor(max_workers=2) as workers:
                    list(workers.map(
                        lambda html: store.add_animation(1, 1, html, '', 'now'), ('one', 'two')
                    ))
                self.assertEqual(
                    [row['version'] for row in store.q(
                        'SELECT version FROM animations WHERE story_id=1 AND part=1 ORDER BY version'
                    )],
                    [1, 2],
                )
            store.conn.close()

    def test_final_selection_is_atomic_and_scoped_to_story_and_part(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self.make_store(directory)
            r1 = store.add_revision(1, 1, 'first', 'edit', None, 'now')
            r2 = store.add_revision(1, 1, 'second', 'edit', None, 'now')
            a1, _ = store.add_animation(1, 1, '<html>one</html>', '', 'now')
            a2, _ = store.add_animation(1, 1, '<html>two</html>', '', 'now')
            with ThreadPoolExecutor(max_workers=2) as workers:
                self.assertEqual(
                    set(workers.map(lambda rid: store.set_revision_final(1, 1, rid, 'updated'), (r1, r2))),
                    {True},
                )
            self.assertEqual(store.one(
                'SELECT COUNT(*) AS n FROM revisions WHERE story_id=1 AND part=1 AND is_final=1'
            )['n'], 1)
            self.assertFalse(store.set_revision_final(1, 2, r1, 'updated'))
            with ThreadPoolExecutor(max_workers=2) as workers:
                self.assertEqual(
                    set(workers.map(lambda aid: store.set_animation_final(1, aid), (a1, a2))),
                    {True},
                )
            self.assertEqual(store.one(
                'SELECT COUNT(*) AS n FROM animations WHERE story_id=1 AND part=1 AND is_final=1'
            )['n'], 1)
            self.assertFalse(store.set_animation_final(2, a1))
            store.conn.close()

    def test_existing_duplicate_versions_and_finals_are_repaired_before_indexes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'legacy.db'
            conn = sqlite3.connect(path)
            conn.executescript('''
                CREATE TABLE stories (
                    id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'draft',
                    settings_json TEXT NOT NULL DEFAULT '{}', parts_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE revisions (
                    id INTEGER PRIMARY KEY, story_id INTEGER NOT NULL, part INTEGER NOT NULL,
                    version INTEGER NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL,
                    parent_id INTEGER, is_final INTEGER NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE animations (
                    id INTEGER PRIMARY KEY, story_id INTEGER NOT NULL, part INTEGER NOT NULL,
                    version INTEGER NOT NULL, html TEXT NOT NULL, brief TEXT NOT NULL,
                    is_final INTEGER NOT NULL, created_at TEXT NOT NULL
                );
                INSERT INTO stories(id,created_at,updated_at) VALUES (1,'now','now');
                INSERT INTO revisions VALUES (1,1,1,1,'r1','edit',NULL,1,'now');
                INSERT INTO revisions VALUES (2,1,1,1,'r2','edit',NULL,1,'now');
                INSERT INTO animations VALUES (1,1,1,1,'a1','',1,'now');
                INSERT INTO animations VALUES (2,1,1,1,'a2','',1,'now');
            ''')
            conn.close()
            store = app.Store(path)
            self.assertEqual([row['version'] for row in store.q(
                'SELECT version FROM revisions ORDER BY id')], [1, 2])
            self.assertEqual([row['is_final'] for row in store.q(
                'SELECT is_final FROM revisions ORDER BY id')], [0, 1])
            self.assertEqual([row['version'] for row in store.q(
                'SELECT version FROM animations ORDER BY id')], [1, 2])
            self.assertEqual([row['is_final'] for row in store.q(
                'SELECT is_final FROM animations ORDER BY id')], [0, 1])
            store.conn.close()


if __name__ == '__main__':
    unittest.main()
