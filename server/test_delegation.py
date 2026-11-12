import json
import threading
import unittest
from unittest.mock import MagicMock, patch

import app
import delegation
from test_scene_pipeline import CODE, sample_plan

SETTINGS = {'partDurationSec': 60, 'animModel': 'app-model', 'sceneMaxDurationSec': 15, 'sceneMinCount': 4, 'sceneMaxCount': 12}


class SyncThread:
    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def package(meta, scenes=4, broken=None):
    parts = [meta, '# STORY-PIPELINE-ANIMATION v1', '## PLAN', '```json', json.dumps(sample_plan(), ensure_ascii=False), '```']
    for i in range(1, scenes + 1):
        parts += [f'## SCENE {i}', '```javascript', 'function(g,t,p,env){ return ; ' if i == broken else CODE, '```']
    return '\n'.join(parts)


class DelegationTests(unittest.TestCase):
    def setUp(self):
        self.jobs = {}
        self.store = MagicMock()
        self.store.lock = threading.RLock()
        self.store.one.return_value = {'v': 1}
        self.model = MagicMock(side_effect=AssertionError('модель приложения не должна вызываться'))
        row = {'id': 1, 'title': 'Тест', 'settings_json': json.dumps({'visualStyle': 'Тёплый вечер'})}
        self.patches = [patch.object(app, 'ANIMATION_JOBS', self.jobs), patch.object(app, 'store', self.store),
                        patch.object(app, 'persist_job'), patch.object(app, 'get_settings', return_value=SETTINGS),
                        patch.object(app, 'story_row', return_value=row),
                        patch.object(app, 'latest_final', return_value={'body': 'Первая реплика. Вторая реплика.'}),
                        patch.object(app, 'call_sonnet', self.model),
                        patch.object(delegation.threading, 'Thread', SyncThread)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()

    def meta(self, **extra):
        return delegation.meta_line(1, 1, 'animation-first', {'duration': 60.0}, {}) if not extra else \
            '<!-- story-pipeline-task ' + json.dumps({'v': 1, 'story': 1, 'part': 1, 'workflow': 'animation-first', 'duration': 60, **extra}) + ' -->'

    def test_export_contains_steps_prompts_and_format(self):
        text = delegation.export_task(app, 1, 1, {})
        self.assertTrue(text.startswith('<!-- story-pipeline-task {'))
        for marker in ('## Шаги', '## Системные правила', '## Реплики', '## Шаг 1. Режиссёрский план',
                       '## Шаг 2. Генерация одной сцены', '## Ревью сцены', '## Доработка сцены',
                       '# STORY-PIPELINE-ANIMATION v1', 'Тёплый вечер', 'Первая реплика.', 'env.actor',
                       'сначала анимация', '"cast": [', 'Техника отрисовки: Моушн-дизайн', 'Нарисуй сцену {number}'):
            self.assertIn(marker, text)
        self.assertNotIn('{max_duration}', text.split('## Исправление плана')[0])

    def test_import_builds_animation_without_model(self):
        job = delegation.import_package(app, 1, 1, {'text': package(self.meta())})
        self.assertEqual(job['status'], 'done', job.get('message'))
        self.assertTrue(job['imported'])
        self.assertEqual(len(job['sceneCodes']), 4)
        self.assertTrue(all(step['status'] == 'done' for step in job['steps']))
        self.assertIn('STA_RENDER', job['draftHtml'])
        self.model.assert_not_called()

    def test_import_tolerates_missing_meta_and_outer_fence(self):
        text = '````text\n' + package('') + '\n````'
        job = delegation.import_package(app, 1, 1, {'text': text})
        self.assertEqual(job['status'], 'done', job.get('message'))

    def test_broken_scene_marked_for_resume(self):
        job = delegation.import_package(app, 1, 1, {'text': package(self.meta(), broken=3)})
        self.assertEqual(job['status'], 'error')
        self.assertEqual(job['steps'][3]['status'], 'error')
        self.assertEqual(sorted(job['sceneResults']), ['0', '1', '3'])
        self.assertIn('сцена 3', job['message'])

    def test_wrong_part_and_order_rejected(self):
        with self.assertRaisesRegex(ValueError, 'части 2'):
            delegation.import_package(app, 1, 1, {'text': package(self.meta(part=2))})
        with self.assertRaisesRegex(ValueError, 'сначала озвучка'):
            delegation.import_package(app, 1, 1, {'text': package(self.meta(workflow='voice-first'))})
        with self.assertRaisesRegex(ValueError, 'PLAN'):
            delegation.import_package(app, 1, 1, {'text': delegation.export_task(app, 1, 1, {}).replace('## PLAN', '')})


    def test_voice_first_uses_speech_timeline(self):
        cues = [{'key': 'c1', 'text': 'Первая реплика.', 'start': 0, 'end': 30}, {'key': 'c2', 'text': 'Вторая реплика.', 'start': 30.15, 'end': 59.6}]
        shot = {'cues': cues, 'duration': 60, 'fingerprint': 'speech-v2', 'tracks': []}
        row = {'id': 1, 'title': 'Тест', 'settings_json': json.dumps({'workflowMode': 'voice-first'})}
        with patch.object(app, 'story_row', return_value=row), patch.object(delegation.voice_first, 'snapshot', return_value=shot), \
                patch.object(delegation.voice_first, 'attach'):
            text = delegation.export_task(app, 1, 1, {})
            self.assertIn('"speech": "speech-v2"', text)
            self.assertIn('сначала озвучка', text)
            self.assertIn('ОЗВУЧКА УЖЕ ГОТОВА', text)
            job = delegation.import_package(app, 1, 1, {'text': package(self.meta(workflow='voice-first', speech='speech-v2'))})
            self.assertEqual(job['importWarning'], '')
            self.jobs.clear()
            # Озвучка изменилась после экспорта — импорт не блокируется, только предупреждение.
            stale = delegation.import_package(app, 1, 1, {'text': package(self.meta(workflow='voice-first', speech='speech-v1'))})
            self.assertIn('Озвучка изменилась', stale['importWarning'])
        self.assertEqual(job['status'], 'done', job.get('message'))
        self.assertEqual(job['cues'], cues)

    def test_plan_for_old_speech_duration_is_fitted(self):
        cues = [{'key': 'c1', 'text': 'Первая реплика.', 'start': 0, 'end': 30}, {'key': 'c2', 'text': 'Вторая реплика.', 'start': 30, 'end': 57}]
        shot = {'cues': cues, 'duration': 57.5, 'fingerprint': 'speech-v2', 'tracks': []}
        row = {'id': 1, 'title': 'Тест', 'settings_json': json.dumps({'workflowMode': 'voice-first'})}
        with patch.object(app, 'story_row', return_value=row), patch.object(delegation.voice_first, 'snapshot', return_value=shot), \
                patch.object(delegation.voice_first, 'attach'):
            # План на 60 с (старая озвучка), сейчас озвучка 57.5 с: сцены растягиваются, импорт проходит.
            job = delegation.import_package(app, 1, 1, {'text': package(self.meta(workflow='voice-first', speech='speech-v1'))})
            self.assertEqual(job['plan']['scenes'][-1]['end'], 57.5)
            self.assertIn('растянуты', job['importWarning'])
            self.jobs.clear()
            # Без метки длительности подгонять не к чему — понятная ошибка с точными числами.
            with self.assertRaisesRegex(ValueError, 'позже конца ролика 57.5 с'):
                delegation.import_package(app, 1, 1, {'text': package('')})
        self.assertEqual(job['status'], 'done', job.get('message'))

    def test_plan_errors_name_the_rule(self):
        plan = sample_plan()
        plan['scenes'][-1]['end'] = 60.5
        with self.assertRaisesRegex(ValueError, 'Сцена 4: конец 60.5 с позже конца ролика 60 с'):
            delegation.scene_pipeline.parse_plan(json.dumps(plan), 60)
        plan = sample_plan()
        plan['scenes'][1]['start'] = 14
        with self.assertRaisesRegex(ValueError, 'Сцена 2: начало 14 с не совпадает с концом предыдущей сцены 15 с'):
            delegation.scene_pipeline.parse_plan(json.dumps(plan), 60)

if __name__ == '__main__':
    unittest.main()
