import json
import threading
import unittest
from unittest.mock import MagicMock, patch

import app
import motion


class MotionTests(unittest.TestCase):
    def test_catalog_and_briefs_cover_all_uploaded_styles(self):
        self.assertEqual(len(motion.catalog()), 1)
        for style in motion.catalog():
            self.assertTrue(style['description'])
            for depth in motion.DEPTHS:
                options = motion.normalize_options({'motionStyle': style['id'], 'motionDepth': depth})
                self.assertIn(style['description'], motion.style_brief(options))

    def test_options_default_and_reject_unknown(self):
        self.assertEqual(motion.normalize_options({}), {'motionStyle': 'vector-cinematic', 'motionDepth': 'web-vector'})
        for data in ({'motionStyle': '../secret'}, {'motionDepth': '3d'}, {'motionStyle': None}):
            with self.assertRaises(ValueError):
                motion.normalize_options(data)

    def test_adaptation_overrides_archive_defaults(self):
        system = motion.system_prompt()
        self.assertIn('540×960', system)
        self.assertIn('60 fps браузерного экспорта', system)
        self.assertIn('Дополнение автора для выбранной части', system)
        self.assertIn('не выдумывай просмотр'.lower(), system.lower())
        self.assertIn('STA_RENDER', system)

    def test_review_is_not_visual_verification(self):
        review = motion.parse_review('```json\n' + json.dumps({
            'issues': [], 'summary': 'Checked code', 'visualPlaybackVerified': True,
            'audioListened': True}) + '\n```')
        self.assertFalse(review['visualPlaybackVerified'])
        self.assertFalse(review['audioListened'])
        for value in ('[]', '{}', 'bad JSON', '{"issues":[1],"summary":"bad"}'):
            with self.assertRaises(ValueError):
                motion.parse_review(value)


class MotionPipelineTests(unittest.TestCase):
    def run_pipeline(self, responses, validations=None):
        job_id = 'unit-test-motion'
        jobs = {job_id: {'id': job_id, 'status': 'queued', 'motionStyle': 'paper', 'motionDepth': '2.5d'}}
        store = MagicMock()
        store.lock = threading.RLock()
        store.one.return_value = {'v': 2}
        store.x.return_value.lastrowid = 999
        with patch.object(app, 'ANIMATION_JOBS', jobs), patch.object(app, 'store', store), \
                patch.object(app, 'persist_job'), \
                patch.object(app, 'get_settings', return_value={'animModel': 'test-opus', 'partDurationSec': 60}), \
                patch.object(app, 'latest_final', return_value={'body': 'Сценарий'}), \
                patch.object(app, 'story_row', return_value={'id': 1}), \
                patch.object(app, 'build_svg_prompt', return_value='PLAYER CONTRACT'), \
                patch.object(app, 'ensure_html', side_effect=lambda value: value), \
                patch.object(app, 'extract_cues', return_value=[]), \
                patch.object(app, 'validate_animation', side_effect=validations or [[]]), \
                patch.object(app, 'call_sonnet', side_effect=responses) as model:
            app.generate_animation_legacy(1, 1, 'Авторский свет', '', job_id)
        return jobs[job_id], model, store

    def test_plan_draft_review_save(self):
        review = json.dumps({'issues': [], 'summary': 'OK'})
        job, model, store = self.run_pipeline(['План', '<html>draft</html>', review])
        self.assertEqual(job['status'], 'done')
        self.assertEqual(model.call_count, 3)
        self.assertEqual(job['storyboard'], 'План')
        self.assertFalse(job['review']['visualPlaybackVerified'])
        for call in model.call_args_list:
            self.assertEqual(call.kwargs['model'], 'test-opus')
            self.assertEqual(call.kwargs['timeout'], 1440)
            self.assertEqual(call.kwargs['max_tokens'], 64000)
            self.assertIn('АДАПТАЦИЯ', call.kwargs['system'])
        self.assertIn('Кинематографичный векторный Web 2D', job['prompt'])
        self.assertIn('План', job['prompt'])
        self.assertEqual(job['result']['version'], 2)
        self.assertTrue(store.x.called)

    def test_repair_and_second_review(self):
        bad = json.dumps({'issues': ['10–12: исправить переход'], 'summary': 'Есть дефект'})
        good = json.dumps({'issues': [], 'summary': 'Исправлено'})
        job, model, _ = self.run_pipeline(['План', 'draft', bad, 'fixed', good], [[], []])
        self.assertEqual(job['status'], 'done')
        self.assertEqual(model.call_count, 5)
        self.assertIn('исправить переход', job['repairPrompt'])
        self.assertTrue(job['initialReview']['issues'])
        self.assertFalse(job['review']['issues'])

    def test_unfixed_issues_are_not_saved(self):
        bad = json.dumps({'issues': ['Дефект'], 'summary': 'Не исправлено'})
        job, _, store = self.run_pipeline(['План', 'draft', bad, 'fixed', bad], [[], []])
        self.assertEqual(job['status'], 'error')
        store.x.assert_not_called()

    def test_invalid_review_does_not_save(self):
        job, _, store = self.run_pipeline(['План', 'draft', 'not json'])
        self.assertEqual(job['status'], 'error')
        store.x.assert_not_called()
