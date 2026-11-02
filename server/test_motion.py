import json
import unittest

import motion


class MotionTests(unittest.TestCase):
    def test_catalog_and_briefs_cover_all_uploaded_styles(self):
        self.assertEqual(len(motion.catalog()), 1)
        for style in motion.catalog():
            self.assertTrue(style['description'])
            for depth in motion.depths():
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
