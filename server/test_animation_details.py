import json
import threading
import unittest
from unittest.mock import MagicMock, patch

import app
import scene_pipeline


class AnimationDetailsTests(unittest.TestCase):
    def handler(self, details):
        handler = object.__new__(app.Handler)
        handler.body_json = MagicMock(return_value={'details': details})
        handler.ok = MagicMock()
        handler.fail = MagicMock()
        return handler

    def test_save_keeps_other_parts_and_settings(self):
        handler = self.handler('Крупный план двери')
        store = MagicMock()
        store.lock = threading.RLock()
        row = {'settings_json': json.dumps({'visualStyle': 'Стиль', 'animationDetails': {'2': 'Другая часть'}})}
        with patch.object(app, 'store', store), patch.object(app, 'story_row', return_value=row), \
                patch.object(app, 'get_settings', return_value={}):
            handler.api_post('/api/stories/1/animation-details/1')
        saved = json.loads(store.x.call_args.args[1][0])
        self.assertEqual(saved['animationDetails'], {'1': 'Крупный план двери', '2': 'Другая часть'})
        self.assertEqual(saved['visualStyle'], 'Стиль')
        handler.ok.assert_called_once()

    def test_invalid_details_are_rejected(self):
        for value in ([], None, 'x' * 8001):
            handler = self.handler(value)
            with patch.object(app, 'story_row', return_value={'id': 1}), \
                    patch.object(app, 'get_settings', return_value={}):
                handler.api_post('/api/stories/1/animation-details/1')
            self.assertEqual(handler.fail.call_args.args[0], 400)

    def test_prompt_separates_style_and_part_wishes(self):
        job = {'id': 'details', 'status': 'queued', 'styleNotes': 'Красная куртка'}
        with patch.object(app, 'ANIMATION_JOBS', {'details': job}), \
                patch.object(app, 'persist_job'), \
                patch.object(app, 'get_settings', return_value={'partDurationSec': 60, 'animModel': 'test'}), \
                patch.object(app, 'latest_final', return_value={'body': 'Сценарий'}), \
                patch.object(app, 'call_sonnet', side_effect=RuntimeError('stop before generation')):
            scene_pipeline.run(app, 1, 1, 'Общий свет', 'Акцент на двери', 'details')
        brief = job['input']['brief']
        self.assertIn('ОБЩИЙ ВИЗУАЛЬНЫЙ СТИЛЬ ИСТОРИИ:\nОбщий свет', brief)
        self.assertIn('без изменения сценария):\nАкцент на двери', brief)
        self.assertIn('не готовый стиль):\nКрасная куртка', brief)
        self.assertEqual(job['input']['script'], 'Сценарий')

    def test_style_wishes_invoke_model_even_with_saved_style(self):
        handler = self.handler('')
        handler.body_json.return_value = {'part': 1, 'direction': 'Герой в красной куртке'}
        store = MagicMock()
        store.lock = threading.RLock()
        row = {'title': 'История', 'settings_json': json.dumps({'visualStyle': 'Старый стиль'})}
        with patch.object(app, 'store', store), patch.object(app, 'story_row', return_value=row), \
                patch.object(app, 'get_settings', return_value={'stylePrompt': 'Создай стиль', 'chatModel': 'test'}), \
                patch.object(app, 'latest_final', return_value={'body': 'Утверждённый сценарий'}), \
                patch.object(app, 'call_terra', return_value='Новый стиль') as model:
            handler.api_post('/api/stories/1/anim/style')
        prompt = model.call_args.args[0][0]['content']
        self.assertIn('Герой в красной куртке', prompt)
        self.assertIn('не готовый стиль', prompt)
        self.assertIn('Старый стиль', prompt)
        self.assertIn('Утверждённый сценарий', prompt)
        self.assertEqual(handler.ok.call_args.args[0]['style'], 'Новый стиль')
