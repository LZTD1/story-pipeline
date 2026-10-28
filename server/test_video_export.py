import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import video_export as video


class VideoExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = patch.object(video, 'FOLDER', Path(self.tmp.name))
        self.directory.start()
        self.addCleanup(self.directory.stop)

    def api(self):
        api = MagicMock()
        api.store.one.return_value = {'html': '<html></html>', 'part': 1}
        return api

    def test_start_snapshots_and_counts_frames(self):
        with patch.object(threading.Thread, 'start'):
            job = video.start(self.api(), 7, {'animationId': 9, 'duration': 1.01, 'cues': []})
        self.assertEqual(job['totalFrames'], 61)
        self.assertEqual((job['width'], job['height'], job['fps']), (1080, 1920, 60))
        self.assertEqual((video.folder(job['id']) / 'animation.html').read_text(), '<html></html>')
        self.assertEqual(video.read(job['id'])['status'], 'queued')

    def test_invalid_timeline_rejected(self):
        for payload in ({'duration': float('nan')}, {'duration': 1, 'timeMap': [{'start': 0}]},
                        {'duration': 1, 'cues': [{'key': 'a', 'text': 'x', 'start': 0, 'end': 2}]}):
            with self.assertRaises(ValueError):
                video.start(self.api(), 7, payload)

    def test_floating_point_retiming_is_not_an_overlap(self):
        payload = {'duration': 2, 'cues': [
            {'key': 'a', 'text': 'a', 'start': 0, 'end': 1.00000000000002},
            {'key': 'b', 'text': 'b', 'start': 1, 'end': 2.00000000000001}],
            'timeMap': [
                {'oldStart': 0, 'oldEnd': 1.00000000000002, 'start': 0, 'end': 1.00000000000002},
                {'oldStart': 1, 'oldEnd': 2, 'start': 1, 'end': 2.00000000000001}]}
        with patch.object(threading.Thread, 'start'):
            job = video.start(self.api(), 7, payload)
        self.assertEqual(job['status'], 'queued')
        payload['cues'][1]['start'] = .99
        with self.assertRaises(ValueError):
            video.start(self.api(), 7, payload)

    def test_restart_preserves_progress(self):
        with patch.object(threading.Thread, 'start'):
            job = video.start(self.api(), 7, {'duration': 10})
        video.update(job['id'], status='running', completedFrames=300)
        video.restore()
        self.assertEqual(video.read(job['id'])['status'], 'interrupted')
        self.assertEqual(video.read(job['id'])['completedFrames'], 300)
        with patch.object(threading.Thread, 'start'):
            video.resume(job['id'])
        self.assertEqual(video.read(job['id'])['status'], 'queued')

    def test_active_cancelled_worker_cannot_resume_yet(self):
        with patch.object(threading.Thread, 'start'):
            job = video.start(self.api(), 7, {'duration': 1})
        video.update(job['id'], status='cancelled')
        with patch.object(video, 'ACTIVE', {job['id']}):
            with self.assertRaises(ValueError):
                video.resume(job['id'])

    def test_path_traversal_rejected(self):
        with self.assertRaises(ValueError):
            video.read('../secrets')
