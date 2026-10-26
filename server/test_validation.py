import unittest
from validation import validate_animation, validate_script, validate_style, validate_javascript


class ValidationTests(unittest.TestCase):
    def test_valid_scene(self):
        self.assertEqual(validate_animation('<canvas></canvas><script>window.STA_RENDER=()=>{};</script>', [{'key': 'a', 'start': 0, 'end': 2, 'text': 'Текст'}], 60), [])

    def test_scene_controls_and_external_resources(self):
        errors = validate_animation('<canvas></canvas><button>Play</button><script src="https://cdn.example/a.js"></script>STA_RENDER', [], 60)
        self.assertEqual(len(errors), 3)

    def test_overlap(self):
        cues = [{'key': 'a', 'start': 0, 'end': 3, 'text': 'a'}, {'key': 'b', 'start': 2, 'end': 5, 'text': 'b'}]
        self.assertTrue(validate_animation('<svg/>STA_RENDER', cues, 60))

    def test_javascript_syntax_is_checked_when_requested(self):
        bad = '<canvas></canvas><script>scene({g,t}=>{</script>STA_RENDER'
        self.assertTrue(validate_animation(bad, [{'key': 'a', 'start': 0, 'end': 2, 'text': 'Текст'}], 60, check_js=True))
        self.assertEqual(validate_javascript('<canvas></canvas><script>window.STA_RENDER=()=>{};</script>'), [])

    def test_subtitle_renderer_is_required_for_runtime_contract(self):
        cues = [{'key': 'a', 'start': 0, 'end': 2, 'text': 'Текст'}]
        html = '<canvas></canvas><script>window.STA_RENDER=()=>{}; const CUES=[];</script>'
        self.assertIn('Нет функции отрисовки субтитров', validate_animation(html, cues, 60, check_js=True))

    def test_service_overlay_text_is_rejected(self):
        html = '<canvas></canvas><script>function drawSubs(g,t){g.fillText("анимированная короткая история",1,1)}; window.STA_RENDER=()=>{};</script>'
        cues = [{'key': 'a', 'start': 0, 'end': 2, 'text': 'Текст'}]
        self.assertIn('служебн', validate_animation(html, cues, 60, check_js=True)[0])

    def test_script_and_style(self):
        self.assertEqual(validate_script({n: 'Текст\nТитры: Конец' for n in (1, 2, 3)}, 1, 10), [])
        self.assertTrue(validate_script({1: 'Текст'}, 10, 20))
        self.assertEqual(validate_style('#112233 #445566 #778899 Персонажи. Свет. Камера. Анимация.'), [])


if __name__ == '__main__':
    unittest.main()
