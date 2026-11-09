import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import app
import studio


def character():
    return {'shapes': [{'type': 'ellipse', 'x': 0, 'y': 20, 'rx': 20, 'ry': 30, 'fill': '#aabbcc', 'bone': b} for b in studio.BONES]}


def plan():
    return {'assets': [{'id': 'hero', 'kind': 'character', 'name': 'Герой', 'description': 'Человек'},
                       {'id': 'room', 'kind': 'location', 'name': 'Комната', 'description': 'Интерьер'}],
            'scenes': [{'title': 'Одна сцена', 'start': 0, 'end': 60, 'assets': ['hero', 'room'], 'direction': 'Жест'}]}


class StudioTests(unittest.TestCase):
    def test_publish_uses_atomic_animation_version_save(self):
        with tempfile.TemporaryDirectory() as directory:
            store = app.Store(Path(directory) / 'test.db')
            store.x("INSERT INTO stories(created_at,updated_at,title) VALUES ('now','now','Test')")
            project = {
                'assets': [{'id': 'hero', 'approved': 'v1'}],
                'motion': {'assets': {'hero': 'v1'}},
                'script': 'Текст',
                'duration': 60,
            }
            api = MagicMock(store=store)
            api.story_row.return_value = {'id': 1}
            api.split_cues.return_value = ['Текст']
            api.now.return_value = 'now'
            handler = MagicMock()
            with patch.object(studio, 'load', return_value=project), \
                    patch.object(studio.scene_pipeline, 'make_cues', return_value=[]), \
                    patch.object(studio, 'build_html', return_value='<html></html>'):
                studio.post_route(api, handler, '/api/stories/1/studio/1/publish', {})
            self.assertEqual(store.one(
                'SELECT version FROM animations WHERE story_id=1 AND part=1'
            )['version'], 1)
            handler.ok.assert_called_once_with({'id': 1, 'version': 1})
            store.conn.close()

    def test_resume_cancelled_worker_clones_saved_steps(self):
        old = {'id': 'abc', 'storyId': 19, 'part': 1, 'pipeline': 'scenes-v1',
               'status': 'cancelled', 'sceneCodes': ['saved'], 'pendingScenes': {'1': {'repairs': 4}}}
        jobs = {'abc': old}
        handler = MagicMock()
        handler.body_json.return_value = {}
        with patch.object(app, 'ANIMATION_JOBS', jobs), patch.object(app, 'ANIMATION_WORKERS', {'abc'}), \
             patch.object(app, 'get_settings', return_value={}), patch.object(app, 'persist_job'), \
             patch.object(app.threading, 'Thread') as thread:
            app.Handler.api_post(handler, '/api/stories/19/anim/jobs/abc/resume')
            self.assertEqual(old['status'], 'cancelled')
            replacement = next(j for key, j in jobs.items() if key != 'abc')
            self.assertEqual(replacement['sceneCodes'], ['saved'])
            self.assertIsNot(replacement['sceneCodes'], old['sceneCodes'])
            self.assertEqual(replacement['pendingScenes']['1']['repairs'], 0)
            thread.return_value.start.assert_called_once()

    def test_motion_repairs_json_and_reports_scene_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            store = app.Store(Path(directory) / 'test.db')
            sid = store.x("INSERT INTO stories(created_at,updated_at,title) VALUES ('x','x','Test')").lastrowid
            assets = [dict(a, approved='v', versions=[{'id': 'v', 'spec': {'anchors': []}}]) for a in plan()['assets']]
            api = MagicMock(store=store)
            api.now.return_value = '2026-10-23T10:00:00Z'
            api.get_settings.return_value = {'animModel': 'chosen'}
            api.call_sonnet.side_effect = ['{"scenes": [broken',
                '{"scenes":[{"location":"room","actors":[{"asset":"hero","x":270,"y":800,"anchor":"missing","keys":[{"t":0}]}]}]}',
                '{"scenes":[{"location":"room","actors":[]}]}']
            studio.save(api, sid, 1, {'plan': plan(), 'assets': assets})
            store.x('INSERT INTO studio_tasks VALUES (?,?,?)', ('task', sid, '{"status":"queued"}'))
            studio.task(api, sid, 1, 'motion', {}, 'task')
            result = json.loads(store.one('SELECT payload FROM studio_tasks WHERE id=?', ('task',))['payload'])
            self.assertEqual(result['status'], 'done')
            self.assertTrue(result['formatRetry'])
            self.assertTrue(result['validationRetry'])
            self.assertEqual(result['completedScenes'], 1)
            self.assertEqual(len(studio.load(api, sid, 1)['motion']['data']['scenes']), 1)
            store.conn.close()

    def test_prop_anchors_are_local_not_screen_coordinates(self):
        spec = {'shapes': [{'type': 'rect', 'x': -30, 'y': -100, 'w': 60, 'h': 100}],
                'anchors': [{'name': 'handle', 'x': -10, 'y': -120}]}
        studio.validate_asset('prop', spec)
        with self.assertRaisesRegex(ValueError, 'handle'):
            studio.validate_asset('location', spec)
        spec['anchors'][0]['y'] = float('nan')
        with self.assertRaises(ValueError):
            studio.validate_asset('prop', spec)

    def test_complete_rig_and_no_code(self):
        studio.validate_asset('character', character())
        bad = character(); bad['shapes'].pop()
        with self.assertRaises(ValueError): studio.validate_asset('character', bad)
        bad = character(); bad['shapes'][0]['fill'] = 'url(https://bad)'
        with self.assertRaises(ValueError): studio.validate_asset('character', bad)

    def test_plan_requires_location_and_continuous_time(self):
        studio.validate_plan(plan(), 60)
        bad = plan(); bad['scenes'][0]['assets'] = ['hero']
        with self.assertRaises(ValueError): studio.validate_plan(bad, 60)

    def test_saved_asset_repair_does_not_replace_approved(self):
        with tempfile.TemporaryDirectory() as directory:
            store = app.Store(Path(directory) / 'test.db')
            sid = store.x("INSERT INTO stories(created_at,updated_at,title) VALUES ('x','x','Test')").lastrowid
            project = {'plan': plan(), 'assets': [dict(plan()['assets'][0], versions=[{'id': 'original', 'spec': character()}], approved='original')], 'style': ''}
            api = MagicMock(store=store)
            api.get_settings.return_value = {'animModel': 'default'}
            api.call_sonnet.return_value = json.dumps(character())
            api.now.return_value = 'now'
            studio.save(api, sid, 1, project)
            store.x('INSERT INTO studio_tasks VALUES (?,?,?)', ('task', sid, '{"status":"queued"}'))
            studio.task(api, sid, 1, 'repair', {'asset': 'hero', 'version': 'original', 'model': 'chosen'}, 'task')
            saved = studio.load(api, sid, 1)
            self.assertEqual(saved['assets'][0]['approved'], 'original')
            self.assertEqual(len(saved['assets'][0]['versions']), 2)
            self.assertEqual(api.call_sonnet.call_args.kwargs['model'], 'chosen')
            store.conn.close()

    def test_motion_rejects_unknown_bones(self):
        assets = [dict(a, approved='v1', versions=[{'id': 'v1', 'spec': {'anchors': []}}]) for a in plan()['assets']]
        motion = {'scenes': [{'location': 'room', 'actors': [{'asset': 'hero', 'x': 270, 'y': 800, 'keys': [{'t': 0, 'pose': {'head': 20}}]}]}]}
        studio.validate_motion(motion, plan(), assets)
        motion['scenes'][0]['actors'][0]['keys'][0]['pose'] = {'randomHead': 20}
        with self.assertRaises(ValueError): studio.validate_motion(motion, plan(), assets)

    def test_attached_prop_does_not_use_location_anchor(self):
        p = plan()
        p['assets'].append({'id': 'lantern', 'kind': 'prop'})
        p['scenes'][0]['assets'].append('lantern')
        assets = [dict(a, approved='v', versions=[{'id': 'v', 'spec': {'anchors': []}}]) for a in p['assets']]
        motion = {'scenes': [{'location': 'room', 'actors': [
            {'asset': 'hero', 'x': -100, 'y': 800, 'keys': [{'t': 0}]},
            {'asset': 'lantern', 'parent': {'asset': 'hero', 'bone': 'lowerArmR'},
             'anchor': 'grip', 'x': -10, 'y': -20, 'keys': [{'t': 0}]}]}]}
        studio.validate_motion(motion, p, assets)
        del motion['scenes'][0]['actors'][1]['parent']
        with self.assertRaisesRegex(ValueError, 'grip'):
            studio.validate_motion(motion, p, assets)

    def test_standalone_escapes_model_content(self):
        html = studio.build_html({'description': '</script><script>bad()</script>', 'cues': [], 'duration': 60})
        self.assertNotIn('</script><script>bad()', html)
        self.assertIn('STA_SET_SUBTITLES', html)
        self.assertIn('StudioRuntime.render', html)


if __name__ == '__main__':
    unittest.main()
