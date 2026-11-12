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
        job = {'id': 'details', 'status': 'queued', 'styleNotes': 'Красная куртка', 'motionStyle': 'pixel', 'detailLevel': 'high'}
        row = {'settings_json': json.dumps({'visualStyleData': {'palette': {'bg': '#102030', 'accent': '#FA0'}},
                                            'animationCast': {'hero': {'name': 'Герой', 'look': {'skin': '#e2b08e'}, 'parts': [2]},
                                                              'guest': {'name': 'Гость', 'look': {}, 'parts': [1]}}})}
        with patch.object(app, 'ANIMATION_JOBS', {'details': job}), \
                patch.object(app, 'persist_job'), patch.object(app, 'story_row', return_value=row), \
                patch.object(app, 'get_settings', return_value={'partDurationSec': 60, 'animModel': 'test'}), \
                patch.object(app, 'latest_final', return_value={'body': 'Сценарий'}), \
                patch.object(app, 'call_sonnet', side_effect=RuntimeError('stop before generation')):
            scene_pipeline.run(app, 1, 1, 'Общий свет', 'Акцент на двери', 'details')
        brief = job['input']['brief']
        self.assertIn('ТЕХНИКА ОТРИСОВКИ: Пиксель-арт. УРОВЕНЬ ПРОРАБОТКИ: высокий.', brief)
        self.assertIn('держись его мира, света и характера):\nОбщий свет', brief)
        self.assertIn('сценарий и реплики не меняются):\nАкцент на двери', brief)
        self.assertIn('не готовый стиль; недостающее реши сам):\nКрасная куртка', brief)
        # Палитра выбранного стиля и персонажи других частей попадают в бриф; персонаж только этой части — нет.
        self.assertIn('"bg": "#102030"', brief)
        self.assertIn('"accent": "#ffaa00"', brief)
        self.assertIn('"id": "hero"', brief)
        self.assertNotIn('"id": "guest"', brief)
        self.assertEqual(job['input']['script'], 'Сценарий')

    def style_handler(self, body):
        handler = self.handler('')
        handler.body_json.return_value = body
        return handler

    def test_style_variants_use_wishes_script_and_saved_style(self):
        option = {'name': 'Медный вечер', 'tagline': 'Тёплый свет на холодном дворе', 'mainColor': {'name': 'медь', 'hex': '#C97B3A'},
                  'mood': ['тихо', 'тревожно'], 'valueKey': 'dark', 'anchor': 'медальон', 'signature': 'свет из окна',
                  'palette': [{'role': 'bg', 'name': 'ночная синь', 'hex': '#141a3a', 'use': 'небо'},
                              {'role': 'accent', 'name': 'медь', 'hex': '#c97b3a', 'use': 'медальон'}],
                  'light': 'Окно слева', 'characters': 'Крестьянин в рубахе'}
        handler = self.style_handler({'part': 1, 'direction': 'Герой в красной куртке', 'variants': True})
        store = MagicMock()
        store.lock = threading.RLock()
        row = {'title': 'История', 'settings_json': json.dumps({'visualStyle': 'Старый стиль'})}
        answer = '```json\n' + json.dumps({'world': 'Деревня', 'options': [option, dict(option, name='Белое утро', valueKey='light')]}, ensure_ascii=False) + '\n```'
        with patch.object(app, 'store', store), patch.object(app, 'story_row', return_value=row), \
                patch.object(app, 'get_settings', return_value={'chatModel': 'test'}), \
                patch.object(app, 'latest_final', return_value={'body': 'Утверждённый сценарий'}), \
                patch.object(app, 'call_terra', return_value=answer) as model:
            handler.api_post('/api/stories/1/anim/style')
        prompt = model.call_args.args[0][0]['content']
        for marker in ('Герой в красной куртке', 'не готовый стиль', 'Старый стиль', 'Утверждённый сценарий', 'Моушн-дизайн'):
            self.assertIn(marker, prompt)
        self.assertNotIn('субтитров', prompt.split('Субтитры и шрифты не описывай')[0])
        result = handler.ok.call_args.args[0]['options']
        self.assertEqual([item['name'] for item in result['options']], ['Медный вечер', 'Белое утро'])
        first = result['options'][0]
        # Палитра всегда полная: пропущенные моделью роли дополняются.
        self.assertEqual([item['role'] for item in first['palette']], ['bg', 'surface', 'primary', 'secondary', 'accent', 'ink', 'shadow', 'highlight'])
        self.assertEqual(first['mainColor'], {'name': 'медь', 'hex': '#c97b3a'})
        self.assertIn('СТИЛЬ «Медный вечер»', first['text'])
        self.assertIn('bg #141a3a «ночная синь» — небо', first['text'])
        saved = json.loads(store.x.call_args.args[1][0])
        self.assertEqual(saved['visualStyle'], 'Старый стиль')        # выбор стиля — отдельное действие автора
        self.assertEqual(len(saved['styleOptions']['options']), 2)

    def test_choosing_variant_saves_text_and_palette(self):
        option = app.style_design.parse_options(json.dumps({'world': 'Мир', 'options': [
            {'name': 'Первый', 'palette': {'bg': '#000000', 'highlight': '#ffffff'}},
            {'name': 'Второй', 'palette': {'bg': '#f4efe4', 'primary': '#3a7bd5'}}]}))
        store = MagicMock()
        store.lock = threading.RLock()
        row = {'title': 'История', 'settings_json': json.dumps({'visualStyle': 'Старый', 'styleOptions': option})}
        handler = self.style_handler({'selectOption': 1})
        with patch.object(app, 'store', store), patch.object(app, 'story_row', return_value=row), \
                patch.object(app, 'get_settings', return_value={}):
            handler.api_post('/api/stories/1/anim/style')
        saved = json.loads(store.x.call_args.args[1][0])
        self.assertIn('СТИЛЬ «Второй»', saved['visualStyle'])
        self.assertEqual(saved['visualStyleData']['palette']['primary'], '#3a7bd5')
        self.assertEqual(saved['styleOptions']['selected'], 1)
        handler = self.style_handler({'selectOption': 7})
        with patch.object(app, 'store', store), patch.object(app, 'story_row', return_value=row), \
                patch.object(app, 'get_settings', return_value={}):
            handler.api_post('/api/stories/1/anim/style')
        self.assertEqual(handler.fail.call_args.args[0], 400)
