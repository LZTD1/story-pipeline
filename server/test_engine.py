import json
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import app
import delegation
import engine_runtime
import motion
import scene_pipeline as pipeline
import style_design
from test_scene_pipeline import CODE, sample_plan

EXAMPLES = Path(__file__).with_name('engine') / 'examples'
CONFIG = json.loads((EXAMPLES / 'config.json').read_text('utf-8'))


def plan_for(style, scenes=1, duration=4):
    step = duration / scenes
    return pipeline.parse_plan(json.dumps({
        'concept': 'Идея', 'styleBible': 'Мир', 'palette': CONFIG[style]['palette'], 'cast': CONFIG[style]['cast'],
        'scenes': [{'title': f'Сцена {i + 1}', 'direction': 'Кадр', 'start': i * step, 'end': (i + 1) * step} for i in range(scenes)]}),
        duration, 15, 1, 12)


class EngineTests(unittest.TestCase):
    def test_reference_examples_run_on_the_engine_in_every_technique(self):
        # Образцы из промптов — это и превью стилей, и то, чему учится модель: они обязаны проходить ту же проверку.
        for style in motion.STYLE_IDS:
            with self.subTest(style=style):
                plan = plan_for(style)
                code, errors = pipeline.extract_code((EXAMPLES / f'{style}.js').read_text('utf-8'), pipeline.scene_runtime(plan, 0, {'motionStyle': style}))
                self.assertEqual(errors, [])
                self.assertEqual(pipeline.scene_notes(code, pipeline.scene_runtime(plan, 0, {'motionStyle': style})), [])
                html = pipeline.assemble(plan, [code], [{'key': 'c1', 'start': 0, 'end': 4, 'text': 'Реплика'}], 4, {'motionStyle': style})
                self.assertEqual(app.validate_animation(html, [{'key': 'c1', 'start': 0, 'end': 4, 'text': 'Реплика'}], 4, check_js=True), [])
                self.assertIn(f"story-engine-2/{style}", html)
                self.assertEqual('THREE' in html and 'WebGLRenderer' in html, style == '3d')

    def test_flat_technique_draws_lineless_puppets_and_soft_helpers(self):
        plan = plan_for('flat')
        runtime = pipeline.scene_runtime(plan, 0, {})                 # без выбора автора — стиль по умолчанию
        self.assertEqual(runtime['style'], 'flat')
        scene = """function(g,t,p,env){
          const L = env.lib, pal = env.pal;
          L.sky(g, [pal.bg, pal.highlight]);
          env.extra(1).draw(g, {x: 400, y: 640, h: 180, pose: 'walk', travel: t * 20});
          L.defocus(g, .5);
          const stroke = g.stroke;
          let outlines = 0; g.stroke = function () { if (g.strokeStyle === pal.ink) outlines++; return stroke.call(this); };
          const a = env.actor('hero').draw(g, {x: 200, y: 900, h: 520, pose: ['stand', 'sit', .5], emotion: 'laugh', arm2: [330, 480], tint: t > 3 ? pal.shadow : undefined});
          g.stroke = stroke;
          if (outlines) throw new Error('у куклы появился контур');
          L.icon(g, 'coin', a.hand2.x, a.hand2.y, 40, pal.accent); L.icon(g, 'shield', 60, 60, 30, pal.highlight, pal.ink);
          L.fx.sparkle(g, t, a.hand2.x, a.hand2.y, {n: 5, r: 50});
        }"""
        code, errors = pipeline.extract_code(scene, runtime)
        self.assertEqual(errors, [])
        self.assertEqual(pipeline.scene_notes(code, runtime), [])
        # Неизвестный значок не роняет сцену: рисуется круг, а модель получает список доступных имён.
        notes = ' '.join(pipeline.scene_notes(scene.replace("'coin'", "'ufo'"), runtime))
        self.assertIn('Неизвестный значок «ufo»', notes)
        self.assertIn('heart, star, coin', notes)
        # Та же сцена в векторном стиле обводит героя цветом pal.ink — проверка контура действительно что-то ловит.
        self.assertTrue(any('появился контур' in error for error in pipeline.extract_code(scene, pipeline.scene_runtime(plan, 0, {'motionStyle': 'vector'}))[1]))
        html = pipeline.assemble(plan, [code], [{'key': 'c1', 'start': 0, 'end': 4, 'text': 'Реплика'}], 4, {})
        for marker in ('story-engine-2/flat', 'SE.renderers.flat', 'lib.defocus = defocus', "cfg.style === 'flat' && SE.finish"):
            self.assertIn(marker, html)

    def test_cast_hair_style_reaches_the_renderers_and_easing_ends_exactly(self):
        # Причёска из cast приходит как {style, color}: раньше она терялась, и у всех героев была одна и та же стрижка.
        # Плавность на краях равна ровно 0 и 1: иначе «if (k > 0)» с outBack срабатывало с первого кадра сцены.
        scene = """function(g,t,p,env){
          const L = env.lib; L.sky(g, ['#123456', '#456789']);
          const look = env.actor('hero').look, text = env.actor({id: 'x', look: {hair: 'long #ffffff'}}).look;
          if (look.hair.style !== '%s' || text.hair.style !== 'long' || !text.female) throw new Error('причёска потеряна: ' + look.hair.style + ', ' + text.hair.style);
          for (const name of ['outBack', 'outElastic', 'outBounce', 'inBack', 'inOut']) if (L.between(1, 1, 2, name) !== 0 || L.between(2, 1, 2, name) !== 1 || L.key(0, [[0, 0], [1, 5, name]]) !== 0) throw new Error('плавность на краю: ' + name);
          env.actor('hero').draw(g, {x: 270, y: 800, h: 400}); L.circle(g, 100, 100, 30, '#ffffff');
        }"""
        for style in ('flat', 'vector', 'anime', 'pixel', 'stickman'):
            with self.subTest(style=style):
                plan = plan_for(style)
                hair = CONFIG[style]['cast'][0]['look']['hair']['style']
                self.assertEqual(pipeline.extract_code(scene % hair, pipeline.scene_runtime(plan, 0, {'motionStyle': style}))[1], [])

    def test_trial_run_reports_runtime_defects_with_actionable_text(self):
        plan = plan_for('vector')
        runtime = pipeline.scene_runtime(plan, 0, {})
        cases = {
            'function(g,t,p,env){ const L = env.lib; L.sky(g, ["#123", "#456"]); L.circl(g, 10, 10, 5, "#fff"); }': 'В env.lib нет «circl»',
            'function(g,t,p,env){ const L = env.lib; L.sky(g, ["#123"]); g.beginPath(); g.moveTo(0 / 0, 5); g.lineTo(3, 4); g.stroke(); }': 'Нечисловая координата',
            'function(g,t,p,env){ }': 'Сцена ничего не рисует',
            'function(g,t,p,env){ const L = env.lib; L.sky(g, ["#123"]); const a = null; L.circle(g, a.x, 5, 5, "#fff"); }': 'Ошибка выполнения при t=0.00',
        }
        for code, message in cases.items():
            with self.subTest(message=message):
                errors = pipeline.extract_code(code, runtime)[1]
                self.assertTrue(any(message in error for error in errors), errors)
        # Без условий прогона остаются статические проверки: пустая функция синтаксически корректна.
        self.assertEqual(pipeline.extract_code('function(g,t,p,env){ }')[1], [])
        # Неизвестная поза и персонаж не из cast не блокируют сцену, но попадают в подсказки для исправления.
        soft = 'function(g,t,p,env){ env.lib.sky(g, ["#123", "#456"]); env.actor("ghost").draw(g, {x: 100, y: 500, pose: "levitate", emotion: "zen"}); }'
        code, errors = pipeline.extract_code(soft, runtime)
        self.assertEqual(errors, [])
        notes = ' '.join(pipeline.scene_notes(code, runtime))
        for marker in ('«ghost» нет в cast', 'Неизвестная поза «levitate»', 'Неизвестная эмоция «zen»'):
            self.assertIn(marker, notes)

    def test_plain_undefined_assignment_does_not_block_engine_video(self):
        # Раньше текстовый поиск «= undefined» отклонял готовый ролик на сборке, хотя код корректен.
        plan = plan_for('vector')
        code = 'function(g,t,p,env){ let gesture = undefined; env.lib.sky(g, ["#123", "#456"]); env.lib.circle(g, 100, 100, 40, "#fff"); env.lib.rect(g, 10, 10, 50, 50, 0, "#f00"); env.lib.text(g, String(gesture || "ок"), 20, 300, {}); }'
        self.assertEqual(pipeline.extract_code(code, pipeline.scene_runtime(plan, 0, {}))[1], [])
        cues = [{'key': 'c1', 'start': 0, 'end': 4, 'text': 'Реплика'}]
        self.assertEqual(app.validate_animation(pipeline.assemble(plan, [code], cues, 4), cues, 4, check_js=True), [])
        legacy = '<canvas></canvas><script>const DUR = 4; const CUES = []; let x = undefined; window.STA_RENDER = () => {}; function drawSubs(){ g.fillText("a", 1, 1); }</script>'
        self.assertIn('В коде обнаружено опасное присваивание NaN, Infinity или undefined', app.validate_animation(legacy, cues, 4))

    def test_palette_and_cast_are_normalized(self):
        self.assertEqual(engine_runtime.normalize_palette({'bg': '#ABC', 'accent': 'цвет #FFAA00 тёплый', 'ink': 'red', 'extra': '#000000'}),
                         {'bg': '#aabbcc', 'accent': '#ffaa00'})
        self.assertEqual(engine_runtime.normalize_palette([{'role': 'bg', 'hex': '#101010'}, {'role': 'none', 'hex': '#fff'}]), {'bg': '#101010'})
        cast = engine_runtime.normalize_cast([
            {'id': 'Hero One!', 'name': 'Герой', 'look': {'skin': '#e2b08e', 'hair': {'style': 'messy', 'color': '#333333', 'x': 1}, 'accessories': 'scarf, bag', 'evil': {'a': 1}}},
            {'id': 'hero-one', 'name': 'Дубль'}, 'мусор', {'name': 'Староста', 'skin': '#c58e6e', 'top': 'robe #5b4a6e'}])
        self.assertEqual([member['id'] for member in cast], ['hero-one', 'староста'])
        self.assertEqual(cast[0]['look'], {'skin': '#e2b08e', 'hair': {'style': 'messy', 'color': '#333333'}, 'accessories': ['scarf', 'bag']})
        self.assertEqual(cast[1]['look'], {'skin': '#c58e6e', 'top': 'robe #5b4a6e'})
        self.assertEqual(len(engine_runtime.normalize_cast([{'id': f'a{i}'} for i in range(40)])), engine_runtime.MAX_CAST)

    def test_story_design_overrides_plan_palette_and_keeps_cast_of_other_parts(self):
        settings = {'visualStyleData': {'palette': {'bg': '#102030', 'accent': '#ffaa00'}},
                    'animationCast': {'hero': {'name': 'Герой', 'look': {'skin': '#111111'}, 'parts': [2]},
                                      'guest': {'name': 'Гость', 'look': {'skin': '#222222'}, 'parts': [1]}}}
        store = MagicMock()
        store.lock = threading.RLock()
        with patch.object(app, 'store', store), patch.object(app, 'story_row', return_value={'settings_json': json.dumps(settings)}):
            plan = pipeline.apply_story_design(app, 1, 1, {'palette': {'bg': '#ffffff', 'ink': '#000000'}, 'cast': [
                {'id': 'hero', 'look': {'skin': '#aaaaaa'}}, {'id': 'guest', 'look': {'skin': '#bbbbbb'}}, {'id': 'new', 'look': {}}]})
            # Палитра выбранного автором стиля важнее придуманной планом; недостающие роли остаются от плана.
            self.assertEqual(plan['palette'], {'bg': '#102030', 'ink': '#000000', 'accent': '#ffaa00'})
            looks = {member['id']: member['look'] for member in plan['cast']}
            self.assertEqual(looks['hero'], {'skin': '#111111'})      # герой уже показан в части 2 — внешность та же
            self.assertEqual(looks['guest'], {'skin': '#bbbbbb'})     # гость был только в этой части — перегенерация вправе его изменить
            pipeline.remember_cast(app, 1, 1, plan)
        saved = json.loads(store.x.call_args.args[1][0])['animationCast']
        self.assertEqual(saved['hero']['parts'], [1, 2])
        self.assertEqual(saved['new']['parts'], [1])

    def test_job_list_is_light_and_details_skip_bulk(self):
        job = {'id': 'a1', 'storyId': 1, 'part': 1, 'status': 'done', 'message': 'ok', 'progress': {'completed': 3, 'total': 3},
               'steps': [{'title': 'План', 'status': 'done'}], 'plan': {'scenes': [{}, {}]}, 'sceneResults': {'0': {'code': 'x' * 5000, 'review': {'summary': 's'}}},
               'dialogue': [{'role': 'user', 'content': 'y' * 9000}], 'systemPrompt': 'z' * 9000, 'draftHtml': 'h' * 9000, 'sceneCodes': ['c' * 9000],
               'motionStyle': 'vector-cinematic', 'result': {'id': 5}}
        summary = app.job_summary(job)
        self.assertLess(len(json.dumps(summary)), 600)
        self.assertEqual((summary['sceneCount'], summary['scenesDone'], summary['motionStyle'], summary['detailLevel']), (2, 1, 'vector', 'medium'))
        for heavy in ('dialogue', 'systemPrompt', 'draftHtml', 'sceneCodes', 'sceneResults', 'plan'):
            self.assertNotIn(heavy, summary)
        details = app.job_details(job)
        self.assertEqual(details['dialogue'], job['dialogue'])
        self.assertEqual(details['sceneResults'], {'0': {'review': {'summary': 's'}}})
        self.assertNotIn('draftHtml', details)

    def test_style_options_are_completed_checked_and_rendered_to_text(self):
        with self.assertRaises(ValueError):
            style_design.parse_options('не JSON')
        with self.assertRaises(ValueError):
            style_design.parse_options(json.dumps({'options': [{'tagline': 'без названия'}]}))
        result = style_design.parse_options('Вот варианты:\n' + json.dumps({'world': 'Мир', 'options': [
            {'name': 'Туман', 'palette': {'bg': '#808080', 'primary': '#858585', 'highlight': '#8a8a8a', 'ink': '#7a7a7a'}, 'mood': 'тихо; серо'},
            {'name': 'Ночь', 'valueKey': 'dark', 'mainColor': {'name': 'янтарь', 'hex': '#FFB347'},
             'palette': [{'role': 'bg', 'name': 'ночь', 'hex': '#101018', 'use': 'небо'}, {'role': 'accent', 'name': 'янтарь', 'hex': '#ffb347'}]},
            {'name': 'Три'}, {'name': 'Четыре'}]}, ensure_ascii=False))
        self.assertEqual([option['name'] for option in result['options']], ['Туман', 'Ночь', 'Три'])     # не больше трёх карточек
        fog, night = result['options'][:2]
        self.assertEqual(len(fog['palette']), 8)
        self.assertTrue(fog['warnings'])                       # серое на сером: автор увидит предупреждение о читаемости
        self.assertEqual(fog['mood'], ['тихо', 'серо'])
        self.assertEqual(night['warnings'], [])
        self.assertEqual(night['mainColor'], {'name': 'янтарь', 'hex': '#ffb347'})
        self.assertIn('bg #101018 «ночь» — небо', night['text'])
        self.assertNotIn('убтитр', night['text'])              # стиль субтитров в визуальный стиль больше не входит
        data = style_design.style_data(night)
        self.assertEqual(data['palette']['accent'], '#ffb347')
        self.assertEqual(set(data['palette']), set(engine_runtime.ROLES))

    def test_import_keeps_the_technique_the_package_was_written_for(self):
        jobs = {}
        store = MagicMock()
        store.lock = threading.RLock()
        store.one.return_value = {'v': 1}
        row = {'id': 1, 'title': 'Тест', 'settings_json': json.dumps({'motionStyle': 'anime', 'detailLevel': 'high'})}
        settings = {'partDurationSec': 60, 'animModel': 'app-model', 'sceneMaxDurationSec': 15, 'sceneMinCount': 4, 'sceneMaxCount': 12}

        class Sync:
            def __init__(self, target, args=(), daemon=None):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        with patch.object(app, 'ANIMATION_JOBS', jobs), patch.object(app, 'store', store), patch.object(app, 'persist_job'), \
                patch.object(app, 'get_settings', return_value=settings), patch.object(app, 'story_row', return_value=row), \
                patch.object(app, 'latest_final', return_value={'body': 'Первая реплика. Вторая реплика.\n\nТитры: Конец'}), \
                patch.object(app, 'call_sonnet', side_effect=AssertionError('модель не нужна')), patch.object(delegation.threading, 'Thread', Sync):
            text = delegation.export_task(app, 1, 1, {})
            # Экспорт берёт технику и уровень из проекта; служебная строка титров в план не попадает.
            self.assertIn('"style": "anime", "detail": "high"', text)
            self.assertIn('ТЕХНИКА: АНИМЕ', text)
            self.assertIn('УРОВЕНЬ ПРОРАБОТКИ: ВЫСОКИЙ', text)
            self.assertNotIn('Титры: Конец', text)
            meta = '<!-- story-pipeline-task ' + json.dumps({'v': 2, 'story': 1, 'part': 1, 'workflow': 'animation-first', 'duration': 60, 'style': 'pixel', 'detail': 'medium'}) + ' -->'
            package = '\n'.join([meta, '## PLAN', '```json', json.dumps(sample_plan(), ensure_ascii=False), '```']
                                + [part for i in range(1, 5) for part in (f'## SCENE {i}', '```javascript', CODE, '```')])
            job = delegation.import_package(app, 1, 1, {'text': package})
        self.assertEqual(job['status'], 'done', job.get('message'))
        self.assertEqual((job['motionStyle'], job['detailLevel']), ('pixel', 'medium'))
        self.assertIn('story-engine-2/pixel', job['draftHtml'])


if __name__ == '__main__':
    unittest.main()
