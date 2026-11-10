import json
import unittest

import motion


class MotionTests(unittest.TestCase):
    def test_catalog_lists_five_techniques_with_previews(self):
        catalog = motion.catalog()
        self.assertEqual([style['id'] for style in catalog], ['vector', 'pixel', 'anime', '3d', 'stickman'])
        for style in catalog:
            self.assertTrue(style['name'] and style['tagline'] and style['description'])
            self.assertEqual(style['preview'], f"/style-previews/{style['id']}.gif")
            # Образец кода нужен модели, а не карточке выбора.
            self.assertNotIn('function(g,t,p,env)', style['description'])
            options = motion.normalize_options({'motionStyle': style['id']})
            self.assertIn(style['name'], motion.style_brief(options))
        self.assertEqual([detail['id'] for detail in motion.details()], ['medium', 'high'])

    def test_options_default_legacy_and_reject_unknown(self):
        default = {'motionStyle': 'vector', 'motionDepth': 'web-vector', 'detailLevel': 'medium'}
        self.assertEqual(motion.normalize_options({}), default)
        self.assertEqual(motion.normalize_options({'motionStyle': None}), default)
        # Задачи и браузеры, сохранённые до появления стилей, продолжают работать.
        self.assertEqual(motion.normalize_options({'motionStyle': 'vector-cinematic', 'motionDepth': '2.5d'}), default)
        self.assertEqual(motion.job_options({'motionStyle': 'paper', 'detailLevel': 'ultra'}), default)
        self.assertEqual(motion.normalize_options({'motionStyle': 'pixel', 'detailLevel': 'high'})['detailLevel'], 'high')
        for data in ({'motionStyle': '../secret'}, {'motionDepth': '3d'}, {'detailLevel': 'ultra'}):
            with self.assertRaises(ValueError):
                motion.normalize_options(data)

    def test_saved_story_choice_fills_missing_request_fields(self):
        saved = {'motionStyle': 'anime', 'detailLevel': 'high'}
        self.assertEqual(motion.resolve_options({}, saved)['motionStyle'], 'anime')
        self.assertEqual(motion.resolve_options({'motionStyle': '3d'}, saved), {'motionStyle': '3d', 'motionDepth': 'web-vector', 'detailLevel': 'high'})
        # Повреждённое сохранённое значение не блокирует генерацию.
        self.assertEqual(motion.resolve_options({}, {'motionStyle': 'broken'})['motionStyle'], 'vector')
        with self.assertRaises(ValueError):
            motion.resolve_options({'motionStyle': 'broken'}, saved)

    def test_system_prompt_describes_engine_contract_per_technique(self):
        for style in motion.STYLE_IDS:
            system = motion.system_prompt({'motionStyle': style})
            for marker in ('function(g,t,p,env)', 'env.lib', 'env.safe.bottom', 'Math.random', 'env.actor', 'Образец сцены'):
                self.assertIn(marker, system, style)
            self.assertIn('УРОВЕНЬ ПРОРАБОТКИ: СРЕДНИЙ', system)
        self.assertIn('180×320', motion.system_prompt({'motionStyle': 'pixel'}))
        self.assertIn('env.stage3d', motion.system_prompt({'motionStyle': '3d'}))
        self.assertNotIn('env.stage3d', motion.system_prompt({'motionStyle': 'vector'}))
        self.assertIn('УРОВЕНЬ ПРОРАБОТКИ: ВЫСОКИЙ', motion.system_prompt({'detailLevel': 'high'}))
        plan = motion.plan_system_prompt({'motionStyle': 'stickman', 'detailLevel': 'high'})
        self.assertIn('СТИКМЕНЫ', plan)
        self.assertIn('УРОВЕНЬ ПРОРАБОТКИ: ВЫСОКИЙ', plan)
        # План не получает справочник кода и образец сцены.
        self.assertNotIn('L.key(', plan)
        self.assertNotIn('Образец сцены', plan)

    def test_review_is_not_visual_verification(self):
        review = motion.parse_review('```json\n' + json.dumps({
            'issues': [], 'summary': 'Checked code', 'visualPlaybackVerified': True,
            'audioListened': True}) + '\n```')
        self.assertFalse(review['visualPlaybackVerified'])
        self.assertFalse(review['audioListened'])
        for value in ('[]', '{}', 'bad JSON', '{"issues":[1],"summary":"bad"}'):
            with self.assertRaises(ValueError):
                motion.parse_review(value)
