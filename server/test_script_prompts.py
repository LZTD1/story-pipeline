import unittest

import app
import prompts


class ScriptPromptTests(unittest.TestCase):
    def settings(self, **values):
        return dict(app.DEFAULT_SETTINGS, **values)

    def build(self, part, **values):
        settings = self.settings(**values)
        return app.build_script_part_prompt(settings, 'Починить старые часы', part,
                                            'Маша заметила, что часы отстают ровно на семь минут.' if part > 1 else '')

    def test_regular_story_uses_grounded_hook_and_narration_rules(self):
        prompt = self.build(1)

        self.assertIn('короткого конкретного и правдивого утверждения', prompt)
        self.assertIn('не начинай общим «Что бы вы сделали?»', prompt)
        self.assertIn('не обещай кликбейтно', prompt)
        self.assertIn('цель или вопрос, действия, конкретное препятствие или выбор и последствия', prompt)
        self.assertIn('Без Markdown, списков, нумерации', prompt)
        self.assertIn('Титры: Часть 2 — короткая интрига', prompt)
        self.assertNotIn('мистической истории', prompt)

    def test_middle_part_advances_events_and_final_part_resolves_them(self):
        middle = self.build(2)
        final = self.build(3)

        self.assertIn('Продолжай с последнего события', middle)
        self.assertIn('конкретный новый факт, поворот или последствие', middle)
        self.assertIn('не обещанием будущей тайны', middle)
        self.assertIn('Маша заметила, что часы отстают ровно на семь минут.', middle)
        self.assertIn('Разреши центральную цель, вопрос или конфликт', final)
        self.assertIn('ясный завершённый итог', final)
        self.assertIn('Титры: Конец', final)

    def test_both_first_part_goals_reveal_a_consequential_fact_before_the_opening(self):
        story = self.build(1)
        profile = self.build(1, contentProfile={'category': 'adventure'})
        education = self.build(1, contentProfile={'category': 'education'})
        middle_profile = self.build(2, contentProfile={'category': 'adventure'})

        self.assertIn('До финального выбора раскрой конкретный поворот или последствие', story)
        self.assertIn('Не обрывай часть на нераскрытом письме или общем обещании будущей тайны.', story)
        self.assertIn('Первая же фраза ставит зрителя в необычную ситуацию из темы', profile)
        self.assertIn('а не на общем обещании, что скоро всё изменится', profile)
        self.assertIn('Рассказчик находится внутри истории', profile)
        self.assertNotIn('обозначай допущения', profile)
        self.assertNotIn('правдивого утверждения', profile)
        self.assertIn('неожиданный достоверный факт', education)
        self.assertIn('Продолжай ровно с последнего события', middle_profile)
        self.assertIn('а не обещанием будущей тайны', middle_profile)

    def test_profile_preserves_education_tone_and_explain_delivery(self):
        profile = {'category': 'education', 'tone': 'serious', 'delivery': 'explain',
                   'topic': 'Почему небо голубое'}
        prompt = self.build(1, contentProfile=profile)

        self.assertIn('Категория: 🧠 Познавательное объяснение', prompt)
        self.assertIn('Тон: Серьёзный', prompt)
        self.assertIn('Подача: Объяснение явления', prompt)
        self.assertIn('Не выдумывай факты', prompt)
        self.assertIn('через понятные шаги и примеры к выводу', prompt)
        self.assertIn('Почему небо голубое', prompt)

    def test_kind_and_comedy_profiles_retain_their_genre(self):
        kind = self.build(3, contentProfile={'category': 'kind', 'tone': 'warm', 'delivery': 'hero'})
        comedy = self.build(3, contentProfile={'category': 'comedy', 'tone': 'funny', 'delivery': 'hero'})

        self.assertIn('Тон: Тёплый', kind)
        self.assertIn('Без внезапного мрачного финала.', kind)
        self.assertIn('Тон: Смешной', comedy)
        self.assertIn('Не подменяй юмор трагедией.', comedy)
        self.assertIn('не превращай добрую или смешную историю в хоррор', comedy)

    def test_interactive_part_three_keeps_viewer_choice_open(self):
        profile = {'category': 'interactive'}
        prompt = self.build(3, contentProfile=profile,
                            interactiveFeedback=[{'text': 'Проверить часы у мастера'}])
        first = self.build(1, contentProfile=profile)

        self.assertIn('Проверить часы у мастера', prompt)
        self.assertIn('Что делать дальше?', prompt)
        self.assertIn('комментариях', prompt)
        self.assertIn('Не решай следующий выбор', prompt)
        self.assertIn('оставь открытый финал даже в части 3', prompt)
        self.assertIn('Титры: Конец', prompt)
        self.assertIn('Не решай следующий выбор и его последствия за зрителей', first)
        self.assertNotIn('До финального выбора раскрой конкретный поворот', first)

    def test_refinement_can_restructure_but_preserves_continuity_and_credits(self):
        prompt = prompts.render('scriptRefinePrompt', self.settings(), instruction='Ускорь начало',
                                body='Факт: часы отстают.\nТитры: Часть 2 — короткая интрига')

        self.assertIn('По умолчанию сохраняй подтверждённые факты реального мира', prompt)
        self.assertIn('персонажей и их отношения, хронологию и причинно-следственные связи', prompt)
        self.assertIn('Если автор явно просит изменить вымышленное событие или сюжет, выполни это', prompt)
        self.assertIn('не придумывай реальные сведения', prompt)
        self.assertIn('Структуру можно перестроить', prompt)
        self.assertIn('Не считай порядок и формулировки исходника обязательными.', prompt)
        self.assertIn('Последнюю строку титров из исходника сохрани буквально', prompt)
        self.assertNotIn('сохранив смысл, структуру', prompt)

    def test_refinement_allows_an_author_requested_fictional_plot_change(self):
        prompt = prompts.render('scriptRefinePrompt', self.settings(),
                                instruction='Замени кражу на добровольную передачу ключа',
                                body='Герой украл ключ.\nТитры: Часть 2 — короткая интрига')

        self.assertIn('Инструкция автора: Замени кражу на добровольную передачу ключа', prompt)
        self.assertIn('изменить вымышленное событие или сюжет, выполни это', prompt)
        self.assertIn('согласованно перестрой связанные сцены и последствия', prompt)

    def test_author_prompt_overrides_remain_in_effect(self):
        settings = self.settings(scriptPartPrompt='CUSTOM PART {part}: {topic} / {part_goal} / {ending}',
                                 scriptPartGoal2='CUSTOM GOAL',
                                 scriptProfilePartPrompt='CUSTOM PROFILE {part}: {profile} / {part_goal}',
                                 scriptProfileGoal1='CUSTOM PROFILE GOAL',
                                 scriptRefinePrompt='CUSTOM EDIT [{instruction}] {body}')
        generated = app.build_script_part_prompt(settings, 'Своя тема', 2, 'Контекст')
        profiled = app.build_script_part_prompt(
            self.settings(**{**settings, 'contentProfile': {'category': 'kind'}}),
            'Своя профильная тема', 1)
        refined = prompts.render('scriptRefinePrompt', settings, instruction='Сжать', body='Текст')

        self.assertEqual(generated, 'CUSTOM PART 2: Своя тема / CUSTOM GOAL / Титры: Часть 3 — короткая интрига')
        self.assertIn('CUSTOM PROFILE 1:', profiled)
        self.assertIn('CUSTOM PROFILE GOAL', profiled)
        self.assertEqual(refined, 'CUSTOM EDIT [Сжать] Текст')

    def test_previous_stock_defaults_migrate_but_author_edits_do_not(self):
        expected_keys = {
            'scriptPartPrompt', 'scriptPartGoal1', 'scriptPartGoal2', 'scriptPartGoal3',
            'scriptProfilePartPrompt', 'scriptProfileGoal1', 'scriptProfileGoal2', 'scriptProfileGoal3',
            'scriptInteractiveGoal', 'scriptRefinePrompt',
            'ideasProfilePrompt', 'scriptDetailsPrompt', 'contentProfilePrompt', 'contentProfileNoTopic',
        } | {prompts.profile_key(category) for category in prompts.PROFILE_INSTRUCTIONS if category != 'interactive'}

        self.assertEqual(set(prompts._LEGACY_DEFAULTS), expected_keys)
        for key, old_defaults in prompts._LEGACY_DEFAULTS.items():
            with self.subTest(key=key):
                old_stock = old_defaults[0]
                self.assertTrue(prompts.is_default(key, old_stock))
                self.assertEqual(prompts.text(key, {key: old_stock}), prompts.DEFAULTS[key])

                custom = old_stock + '\nАвторская правка.'
                self.assertFalse(prompts.is_default(key, custom))
                self.assertEqual(prompts.text(key, {key: custom}), custom)


if __name__ == '__main__':
    unittest.main()
