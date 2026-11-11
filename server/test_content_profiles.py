import unittest
import app
import content_profiles


class ContentProfileTests(unittest.TestCase):
    def test_categories_are_valid(self):
        for key in content_profiles.CATEGORIES:
            self.assertEqual(content_profiles.normalize({'category': key})['category'], key)
        with self.assertRaises(ValueError):
            content_profiles.normalize({'category': 'unknown'})

    def test_selected_profile_replaces_horror_template(self):
        s = dict(app.DEFAULT_SETTINGS, contentProfile={'category': 'whatif', 'topic': 'Остановка времени на секунду'})
        for prompt in [app.build_ideas_prompt(s), app.build_script_part_prompt(s, 'Время', 2, 'Контекст')]:
            self.assertIn('Остановка времени', prompt)
            self.assertNotIn('мистической истории', prompt)
            self.assertNotIn('смертельно опасное действие', prompt)

    def test_delivery_sets_narration_person_for_ideas(self):
        s = dict(app.DEFAULT_SETTINGS, contentProfile={'category': 'fantasy', 'delivery': 'me'})
        prompt = app.build_ideas_prompt(s)
        self.assertIn('Подача: От первого лица', prompt)
        self.assertIn('со слова «Я»', prompt)
        self.assertIn('#1. Текст идеи', prompt)
        self.assertNotIn('предложи разные темы', prompt)

    def test_interactive_endings_and_viewer_choice(self):
        s = dict(app.DEFAULT_SETTINGS, contentProfile={'category': 'interactive'},
                 interactiveFeedback=[{'text': 'Открыть синюю дверь'}])
        for part in (1, 2, 3):
            prompt = app.build_script_part_prompt(s, 'Дверь', part, 'Герой нашёл ключ')
            self.assertIn('Что делать дальше?', prompt)
            self.assertIn('комментариях', prompt)
            self.assertIn('Открыть синюю дверь', prompt)
            self.assertIn('Герой нашёл ключ', prompt)
            self.assertIn('оставь открытый финал', prompt)
        self.assertEqual(content_profiles.validate_interactive('Что делать дальше? Напишите в комментариях.\nТитры: Конец'), [])
        self.assertTrue(content_profiles.validate_interactive('Герой ушёл.\nТитры: Что дальше? Комментарии'))


if __name__ == '__main__':
    unittest.main()
