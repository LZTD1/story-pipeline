import unittest
from unittest.mock import MagicMock, patch

import app


class SinglePartJobTests(unittest.TestCase):
    def test_only_requested_part_is_generated(self):
        job_id = 'test-single-part-4'
        app.SCRIPT_JOBS[job_id] = {
            'id': job_id,
            'targetPart': 4, 'previous': 'Предыдущая часть',
            'details': 'Герой открывает дверь', 'minWords': 80, 'maxWords': 100,
        }
        try:
            with patch.object(app, 'get_settings', return_value=dict(app.DEFAULT_SETTINGS)), \
                 patch.object(app, 'store', MagicMock()), \
                 patch.object(app, 'call_terra', return_value='Сценарий'), \
                 patch.object(app, 'validate_script_part', return_value=[]) as validate, \
                 patch.object(app, 'add_revision', return_value=123) as save:
                app.generate_script_job(1, 'Тема', job_id)
            save.assert_called_once_with(1, 4, 'Сценарий', 'ai')
            validate.assert_called_once_with('Сценарий', 4, 80, 100)
            job = app.SCRIPT_JOBS[job_id]
            self.assertEqual(job['status'], 'done')
            self.assertEqual(job['progress'], {'completed': 1, 'total': 1})
            self.assertIn('Герой открывает дверь', job['prompt'])
        finally:
            app.SCRIPT_JOBS.pop(job_id, None)


if __name__ == '__main__':
    unittest.main()
