import os
import tempfile
import unittest
import wave
from pathlib import Path

import audio_ai
import audio_render


class SoundContractTests(unittest.TestCase):
    def test_validation_preserves_noise_seed(self):
        event = {'id': 421, 'time': 0, 'duration': .5, 'volume': .7,
                 'layers': [{'source': 'noise', 'duration': .5}]}
        self.assertEqual(audio_ai.validate({'effects': [event]}, 1)['effects'][0]['id'], 421)

    @unittest.skipUnless(os.environ.get('RUN_VIDEO_EXPORT_TESTS') == '1', 'Requires Chromium')
    def test_browser_synthesis_stereo_and_deterministic(self):
        event = {'id': 421, 'time': .1, 'duration': .3, 'volume': .8,
                 'layers': [{'source': 'noise', 'duration': .3, 'pan': -.7,
                             'gain': .7, 'attack': .001, 'release': .2, 'lowpass': 8000}]}
        with tempfile.TemporaryDirectory() as tmp:
            files = [Path(tmp) / f'{i}.wav' for i in range(2)]
            for path in files:
                self.assertEqual(audio_render.render_browser_effects([event], .5, path), 'web-audio-v1')
            self.assertEqual(files[0].read_bytes(), files[1].read_bytes())
            with wave.open(str(files[0])) as f:
                self.assertEqual(f.getnchannels(), 2)
                self.assertEqual(f.getnframes(), 22050)
                import numpy as np
                samples = np.frombuffer(f.readframes(22050), dtype='<i2').reshape(-1, 2)
                self.assertGreater(abs(samples).max(), 1000)
                self.assertGreater(abs(samples[:, 0]).sum(), abs(samples[:, 1]).sum() * 2)
                self.assertEqual(abs(samples[:4000]).max(), 0)
