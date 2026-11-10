import json
import threading
import unittest
from unittest.mock import MagicMock, patch

import app
import scene_pipeline as pipeline


def sample_plan():
    return {'concept': 'Одна история', 'styleBible': 'Стабильный герой', 'scenes': [
        {'title': f'Шаг {i+1}', 'start': i*15, 'end': (i+1)*15,
         'direction': 'Камера и герой', 'alternatives': ['A', 'B', 'C']} for i in range(4)]}


CODE = """function(g,t,p,env){
var e=Math.sin(t), q=Math.cos(t), lerp=function(a,b,x){return a+(b-a)*x;};
g.fillStyle='#234';g.fillRect(0,0,540,960); g.fillStyle='#456';g.fillRect(20,20,500,300);
g.fillStyle='#789';g.beginPath();g.ellipse(180+e*8,240+q*4,40,70,0,0,Math.PI*2);g.fill();
g.fillStyle='#abc';g.beginPath();g.moveTo(100+t,300);g.lineTo(200+t,340);g.lineTo(140+t,420);g.closePath();g.fill();
g.fillStyle='#def';g.beginPath();g.arc(270+e*5,400+q*3,30,0,Math.PI*2);g.fill();
g.strokeStyle='#fff';g.beginPath();g.moveTo(100+t,100);g.lineTo(220+t,120);g.stroke();
g.save();g.translate(20*e,10*q);g.rotate(e*.1);g.scale(1+q*.02,1+q*.02);g.restore();
}"""
REVIEW = json.dumps({'issues': [], 'summary': 'Проверено по коду'})


class ScenePipelineTests(unittest.TestCase):
    def test_parallel_scenes_keep_context_and_order(self):
        plan = sample_plan()
        job = {'id': 'parallel', 'status': 'queued', 'autoSceneReview': True,
               'input': {'script': 'Текст', 'brief': 'Общий стиль', 'duration': 60, 'model': 'test'},
               'plan': plan, 'cues': pipeline.make_cues(['Текст'], 60),
               'sceneCodes': [CODE], 'sceneReviews': [{'reviewed': True}],
               'steps': [{'title': str(i), 'status': 'pending'} for i in range(7)]}
        barrier = threading.Barrier(3)
        def respond(messages, **kwargs):
            prompt = messages[-1]['content']
            if 'Нарисуй сцену' in prompt:
                number = int(prompt.split('Нарисуй сцену ')[1].split(' ')[0])
                barrier.wait(timeout=5)
                return CODE.replace('var e=', f'/* scene-{number} */var e=')
            self.assertIn('Общий стиль', kwargs['system'])
            self.assertIn('scene-', messages[-2]['content'])
            return REVIEW
        store = MagicMock()
        store.lock = threading.RLock()
        store.one.return_value = {'v': 1}
        with patch.object(app, 'ANIMATION_JOBS', {'parallel': job}), patch.object(app, 'store', store), \
                patch.object(app, 'persist_job'), patch.object(app, 'get_settings', return_value={}), \
                patch.object(app, 'story_row', return_value={'id': 1}), \
                patch.object(app, 'call_sonnet', side_effect=respond):
            app.generate_animation(1, 1, '', '', 'parallel')
        self.assertEqual(job['status'], 'done', job.get('message'))
        for i in range(1, 4):
            self.assertIn(f'scene-{i+1}', job['sceneCodes'][i])
        self.assertEqual(job['pendingScenes'], {})

    def run_last_scene(self, responses, auto_review=True):
        plan = sample_plan()
        job = {'id': 'auto', 'status': 'queued', 'autoSceneReview': auto_review, 'input': {'script': 'Текст', 'brief': 'Стиль',
               'duration': 60, 'model': 'test'}, 'plan': plan,
               'cues': pipeline.make_cues(['Текст'], 60), 'sceneCodes': [CODE]*3,
               'sceneReviews': [{'reviewed': True}]*3, 'steps': [{'title': str(i), 'status': 'pending'} for i in range(7)]}
        store = MagicMock()
        store.lock = threading.RLock()
        store.one.return_value = {'v': 1}
        with patch.object(app, 'ANIMATION_JOBS', {'auto': job}), patch.object(app, 'store', store), \
                patch.object(app, 'persist_job'), patch.object(app, 'get_settings', return_value={}), \
                patch.object(app, 'story_row', return_value={'id': 1}), \
                patch.object(app, 'call_sonnet', side_effect=responses) as model:
            app.generate_animation(1, 1, '', '', 'auto')
        return job, model

    def test_generation_reviews_scene(self):
        job, model = self.run_last_scene([CODE, REVIEW])
        self.assertEqual(job['status'], 'done')
        self.assertTrue(job['sceneReviews'][-1]['reviewed'])
        self.assertEqual(model.call_count, 2)

    def test_generation_without_optional_review(self):
        job, model = self.run_last_scene([CODE], auto_review=False)
        self.assertEqual(job['status'], 'done', job.get('message'))
        self.assertFalse(job['sceneReviews'][-1]['reviewed'])
        self.assertEqual(model.call_count, 1)

    def test_invalid_javascript_is_repaired(self):
        job, model = self.run_last_scene(['function(g){ broken syntax !! }', CODE, REVIEW])
        self.assertEqual(job['status'], 'done')
        self.assertEqual(model.call_count, 3)

    def test_invalid_javascript_is_repaired_without_review(self):
        job, model = self.run_last_scene(['function(g){ broken syntax !! }', CODE], auto_review=False)
        self.assertEqual(job['status'], 'done', job.get('message'))
        self.assertEqual(model.call_count, 2)
        self.assertFalse(job['sceneReviews'][-1]['reviewed'])

    def test_saved_invalid_scene_is_regenerated_on_resume(self):
        plan = sample_plan()
        job = {'id': 'resume-bad', 'status': 'queued', 'autoSceneReview': False,
               'input': {'script': 'Текст', 'brief': 'Стиль', 'duration': 60, 'model': 'test'},
               'plan': plan, 'cues': pipeline.make_cues(['Текст'], 60),
               'sceneCodes': [CODE, CODE, CODE, 'function(g){ let x = 1; let x = 2; }'],
               'sceneReviews': [{'reviewed': True}]*4,
               'steps': [{'title': str(i), 'status': 'pending'} for i in range(7)]}
        store = MagicMock()
        store.lock = threading.RLock()
        store.one.return_value = {'v': 1}
        with patch.object(app, 'ANIMATION_JOBS', {'resume-bad': job}), patch.object(app, 'store', store), \
                patch.object(app, 'persist_job'), patch.object(app, 'get_settings', return_value={}), \
                patch.object(app, 'story_row', return_value={'id': 1}), \
                patch.object(app, 'call_sonnet', side_effect=[CODE]) as model:
            app.generate_animation(1, 1, '', '', 'resume-bad')
        self.assertEqual(job['status'], 'done', job.get('message'))
        self.assertEqual(model.call_count, 1)
        self.assertEqual(job['sceneCodes'], [CODE]*4)

    def test_review_repair_cycle_is_bounded(self):
        bad = json.dumps({'issues': ['Исправить движение'], 'summary': 'Есть замечания'})
        job, model = self.run_last_scene([CODE, bad] * 5)
        self.assertEqual(job['status'], 'error')
        self.assertEqual(model.call_count, 10)
        self.assertEqual(job['pendingScenes']['3']['repairs'], 4)

    def test_review_repair_then_success(self):
        bad = json.dumps({'issues': ['Исправить движение'], 'summary': 'Есть замечания'})
        job, model = self.run_last_scene([CODE, bad, CODE, REVIEW])
        self.assertEqual(job['status'], 'done')
        self.assertEqual(model.call_count, 4)

    def test_plan_timing_validation(self):
        self.assertEqual(len(pipeline.parse_plan(json.dumps(sample_plan()), 60)['scenes']), 4)
        for field, value in [('start', 1), ('end', 16), ('end', float('nan'))]:
            plan = sample_plan()
            plan['scenes'][0][field] = value
            with self.assertRaises(ValueError):
                pipeline.parse_plan(json.dumps(plan), 60)

    def test_missing_comma_between_plan_strings(self):
        plan = sample_plan()
        text = json.dumps(plan, ensure_ascii=False, indent=2)
        broken = text.replace('"B",\n', '"B"\n')
        self.assertEqual(pipeline.parse_plan(broken, 60), plan)
        with self.assertRaises(ValueError):
            pipeline.parse_plan(text[:-10], 60)

    def test_code_validation(self):
        self.assertFalse(pipeline.extract_code(CODE)[1])
        self.assertTrue(pipeline.extract_code('function(g){window.foo=1}')[1])
        self.assertTrue(pipeline.extract_code('function(g){ broken syntax !! }')[1])
        self.assertTrue(any('grabEmpty' in e for e in pipeline.extract_code('function(g,t,p,env){ constgrabEmpty = 1; return grabEmpty; }')[1]))
        self.assertFalse(pipeline.extract_code('function(g,t,p,env){ const grabEmpty = 1; return grabEmpty; }')[1])

    def test_comments_do_not_trigger_forbidden_dependency(self):
        commented = CODE.replace('var e=', '// hero walks past the shop window and Math.random note\nvar e=')
        self.assertFalse(pipeline.extract_code(commented)[1])
        self.assertTrue(pipeline.extract_code(CODE.replace('var e=', 'var e=Math.random(),'))[1])
        self.assertTrue(pipeline.extract_code(CODE.replace('var e=', 'var e=window.innerWidth,'))[1])

    def test_assembly_contract(self):
        cues = pipeline.make_cues(['Одна реплика', 'Вторая реплика'], 60)
        html = pipeline.assemble(sample_plan(), [CODE]*4, cues, 60)
        self.assertEqual(app.validate_animation(html, cues, 60, check_js=True), [])
        self.assertEqual(app.extract_cues(html), cues)
        scenes_only = pipeline.validation_strip(html)
        self.assertNotIn('drawSubs', scenes_only)
        self.assertNotIn('fillText', scenes_only)
        # Движок встроен в ролик и получает технику, уровень, палитру и персонажей плана.
        self.assertIn('data-engine="story-engine-2"', html)
        self.assertIn('SE.start(', html)
        pixel = pipeline.assemble(dict(sample_plan(), palette={'bg': '#102030'}, cast=[{'id': 'hero', 'look': {}}]), [CODE]*4, cues, 60,
                                  {'motionStyle': 'pixel', 'detailLevel': 'high'})
        self.assertIn('"style": "pixel", "detail": "high", "palette": {"bg": "#102030"}', pixel)
        self.assertNotIn('THREE.WebGLRenderer', pixel.replace(' ', ''))
        self.assertIn('WebGLRenderer', pipeline.assemble(sample_plan(), [CODE]*4, cues, 60, {'motionStyle': '3d'}))

    def test_sequential_generation_and_resume(self):
        job_id = 'test-sequential'
        jobs = {job_id: {'id': job_id, 'pipeline': 'scenes-v1', 'status': 'queued', 'autoSceneReview': True,
                         'motionStyle': 'paper', 'motionDepth': '2.5d'}}
        store = MagicMock()
        store.lock = threading.RLock()
        store.one.return_value = {'v': 1}
        store.x.return_value.lastrowid = 20
        with patch.object(app, 'ANIMATION_JOBS', jobs), patch.object(app, 'store', store), \
                patch.object(app, 'persist_job'), \
                 patch.object(app, 'get_settings', return_value={'animModel': 'test-opus', 'partDurationSec': 60, 'sceneConcurrency': 1}), \
                patch.object(app, 'latest_final', return_value={'body': 'Первая реплика. Вторая реплика.'}), \
                patch.object(app, 'story_row', return_value={'id': 1}), \
                  patch.object(app, 'call_sonnet', side_effect=[json.dumps(sample_plan()), CODE, REVIEW,
                             app.UpstreamError(504, 'External timeout')]) as model:
            app.generate_animation(1, 1, '', '', job_id)
            job = jobs[job_id]
            self.assertEqual(job['status'], 'error')
            self.assertEqual(len(job['sceneCodes']), 1)
            self.assertEqual(job['progress'], {'completed': 2, 'total': 7})
            store.x.assert_not_called()
            self.assertEqual(model.call_count, 4)
            # Resume must skip plan and first scene, retaining the same dialogue.
            job['status'] = 'queued'
            model.reset_mock()
            model.side_effect = [CODE, REVIEW]*3
            app.generate_animation(1, 1, '', '', job_id)
            self.assertEqual(job['status'], 'done')
            self.assertEqual(model.call_count, 6)
            self.assertEqual(job['progress'], {'completed': 7, 'total': 7})
            self.assertEqual(len(job['sceneCodes']), 4)
            self.assertEqual(len(job['dialogue']), 18)
            self.assertIn('сцену 2', model.call_args_list[0].args[0][-1]['content'])
            self.assertTrue(all(s['status'] == 'done' for s in job['steps']))
