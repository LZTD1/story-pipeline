import unittest
import audio_ai


class AudioContractTests(unittest.TestCase):
    def score(self):
        return {'variants': [{'name': str(i), 'notes': [{'time': 1, 'duration': 2,
                 'frequency': 220, 'volume': .03, 'wave': 'sine'}]} for i in range(3)],
                'effects': [{'time': 5, 'duration': .2, 'type': 'hit', 'volume': .4}]}

    def test_three_variants_and_timed_effects(self):
        result = audio_ai.validate(self.score(), 10)
        self.assertEqual(len(result['variants']), 3)
        self.assertIsNone(result['selected'])
        self.assertEqual(result['effects'][0]['time'], 5)

    def test_reject_unsafe_or_out_of_bounds(self):
        for key, value in [('frequency', float('nan')), ('wave', 'javascript'), ('duration', 20)]:
            score = self.score()
            score['variants'][0]['notes'][0][key] = value
            with self.assertRaises(ValueError):
                audio_ai.validate(score, 10)
