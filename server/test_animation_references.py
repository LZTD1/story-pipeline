import unittest
import animation_references as references


class AnimationReferenceTests(unittest.TestCase):
    def test_optional(self):
        self.assertEqual(references.prompt(None), '')
        self.assertEqual(references.prompt(''), '')

    def test_legacy_reference_is_accepted_but_adds_nothing(self):
        # Старый референс рисовал людей вручную и спорил с движком персонажей; сохранённый выбор не ломает запуск.
        self.assertEqual(references.normalize('voice-from-train'), '')
        self.assertEqual(references.prompt('voice-from-train'), '')

    def test_unknown_rejected(self):
        with self.assertRaises(ValueError):
            references.prompt('../../story.html')
