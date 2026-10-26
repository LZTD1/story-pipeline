import unittest
import animation_references as references


class AnimationReferenceTests(unittest.TestCase):
    def test_optional(self):
        self.assertEqual(references.prompt(None), '')
        self.assertEqual(references.prompt(''), '')

    def test_visual_only(self):
        text = references.prompt('voice-from-train')
        self.assertIn('Голос из поезда', text)
        self.assertIn('function renderReference', text)
        for forbidden in ('FISH_API_KEY', 'FISH_URL', 'MediaRecorder', 'audioFrame', 'subtitle.innerHTML', 'fetch('):
            self.assertNotIn(forbidden, text)

    def test_unknown_rejected(self):
        with self.assertRaises(ValueError):
            references.prompt('../../story.html')
