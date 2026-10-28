"""Opt-in real Chromium + FFmpeg test: RUN_VIDEO_EXPORT_TESTS=1 python -m unittest ..."""
import json
import math
import os
import secrets
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import video_export as video


@unittest.skipUnless(os.environ.get('RUN_VIDEO_EXPORT_TESTS'), 'requires Chromium and FFmpeg')
class OfflineIntegrationTests(unittest.TestCase):
    def test_real_1080p60_with_audio_and_subtitles(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(video, 'FOLDER', Path(tmp)):
            jid = secrets.token_hex(12)
            target = video.folder(jid)
            target.mkdir()
            (target / 'animation.html').write_text('''<!doctype html><html><head></head><body>
<canvas width="540" height="960"></canvas><script>
const g=document.querySelector('canvas').getContext('2d');
window.STA_RENDER=t=>{g.setTransform(1,0,0,1,0,0);g.fillStyle='#123';g.fillRect(0,0,540,960);
g.fillStyle='red';g.fillRect(30+t*400,300,70,70);};</script></body></html>''')
            with wave.open(str(target / 'voice.wav'), 'wb') as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(48000)
                out.writeframes(b''.join(struct.pack('<h', int(3000 * math.sin(i * 2 * math.pi * 440 / 48000))) for i in range(9600)))
            payload = {'duration': .5, 'tracks': [{'file': 'voice.wav', 'start': .1, 'volume': 1, 'speech': True}],
                       'audioProject': {}, 'timeMap': [], 'cues': [], 'part': 1,
                       'subtitles': {'enabled': True, 'cues': [{'start': 0, 'end': .5, 'text': 'Проверка плавности и качества'}]}}
            (target / 'input.json').write_text(json.dumps(payload))
            (target / 'job.json').write_text(json.dumps({'id': jid, 'status': 'queued', 'storyId': 0,
                                                       'totalFrames': 30, 'completedFrames': 0}))
            with patch.object(video, 'CHUNK', 15):
                video.run(jid)
            job = video.read(jid)
            self.assertEqual(job['status'], 'done', job.get('message'))
            self.assertEqual(job['renderEngine'], 'webcodecs-h264')
            output = Path(tmp) / (jid + '.mp4')
            streams = video.probe(output)['streams']
            self.assertEqual([s['codec_name'] for s in streams], ['h264', 'aac'])
            self.assertEqual((streams[0]['width'], streams[0]['height'], streams[0]['avg_frame_rate']), (1080, 1920, '60/1'))
            hashes = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(output), '-map', '0:v', '-f', 'framemd5', '-']).decode()
            frames = [line.rsplit(',', 1)[1].strip() for line in hashes.splitlines() if not line.startswith('#')]
            self.assertEqual(len(frames), 30)
            self.assertEqual(len(set(frames)), 30, 'Each timestamp must produce a distinct moving frame')
            pcm = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(output), '-map', '0:a', '-f', 's16le', '-'])
            self.assertTrue(any(pcm), 'Encoded audio must not be silent')
