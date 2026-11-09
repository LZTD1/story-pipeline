import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import runtime_dependencies as dependencies


class RuntimeDependencyTests(unittest.TestCase):
    def test_checks_both_executables_when_installed(self):
        with patch.object(dependencies.shutil, 'which', side_effect=lambda tool: '/bin/' + tool), \
                patch.object(dependencies.subprocess, 'run') as run:
            dependencies.ensure_media_tools()
        self.assertEqual([call.args[0] for call in run.call_args_list],
                         [['ffmpeg', '-version'], ['ffprobe', '-version']])

    def test_ffmpeg_alone_is_not_enough(self):
        with patch.object(dependencies.shutil, 'which', side_effect=lambda tool: '/bin/ffmpeg' if tool == 'ffmpeg' else None):
            self.assertEqual(dependencies.missing_media_tools(), ['ffprobe'])

    def test_missing_ffprobe_installs_once_then_checks_both_tools(self):
        with patch.object(dependencies, 'missing_media_tools', side_effect=[['ffprobe'], [], []]), \
                patch.object(dependencies, 'install_media_tools') as install, \
                patch.object(dependencies.subprocess, 'run') as run:
            dependencies.ensure_media_tools()
            dependencies.ensure_media_tools()
        install.assert_called_once_with()
        self.assertEqual(run.call_count, 4)

    def test_install_without_binaries_reports_path_problem(self):
        with patch.object(dependencies, 'missing_media_tools', return_value=['ffprobe']), \
                patch.object(dependencies, 'install_media_tools'), \
                patch.object(dependencies.subprocess, 'run') as run:
            with self.assertRaisesRegex(dependencies.DependencyError, '/usr/bin.*PATH'):
                dependencies.ensure_media_tools()
        run.assert_not_called()

    def test_installer_uses_pinned_signed_official_package_and_isolated_sources(self):
        for architecture, host in (('amd64', 'archive.ubuntu.com/ubuntu'),
                                    ('arm64', 'ports.ubuntu.com/ubuntu-ports')):
            with self.subTest(architecture=architecture), tempfile.TemporaryDirectory() as directory, \
                    patch.object(dependencies.platform, 'freedesktop_os_release',
                                 return_value={'ID': 'ubuntu', 'VERSION_ID': '24.04'}), \
                    patch.object(dependencies.os, 'geteuid', return_value=0), \
                    patch.object(dependencies.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name), \
                    patch.object(dependencies.subprocess, 'check_output', return_value=architecture + '\n'), \
                    patch.object(dependencies.tempfile, 'TemporaryDirectory') as temporary, \
                    patch.object(dependencies.subprocess, 'run') as run:
                temporary.return_value.__enter__.return_value = directory
                dependencies.install_media_tools()
                source = (Path(directory) / 'ubuntu.sources').read_text(encoding='utf-8')
                self.assertIn('https://' + host, source)
                self.assertIn('Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg', source)
                self.assertIn('Suites: noble\n', source)
                update, install = [call.args[0] for call in run.call_args_list]
                self.assertEqual(update[-1], 'update')
                self.assertEqual(install[-6:], ['install', '-y', '--no-install-recommends', '--no-remove', '--reinstall',
                                               'ffmpeg=7:6.1.1-3ubuntu5'])
                self.assertIn('Dir::Etc::sourceparts=-', install)
                self.assertIn(f'Dir::State::lists={directory}/lists', install)
                self.assertTrue((Path(directory) / 'lists' / 'partial').is_dir())
                self.assertEqual(install[0], '/usr/bin/apt-get')
                self.assertEqual(run.call_args.kwargs['env']['DEBIAN_FRONTEND'], 'noninteractive')

    def test_unprivileged_setup_runs_helper_under_noninteractive_sudo(self):
        with patch.object(dependencies.platform, 'freedesktop_os_release',
                          return_value={'ID': 'ubuntu', 'VERSION_ID': '24.04'}), \
                patch.object(dependencies.os, 'geteuid', return_value=1000), \
                patch.object(dependencies.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name), \
                patch.object(dependencies.subprocess, 'run') as run:
            dependencies.install_media_tools()
        run.assert_called_once_with(['/usr/bin/sudo', '-n', dependencies.sys.executable,
                                     str(Path(dependencies.__file__).resolve())], check=True, timeout=1800)

    def test_sudo_denial_is_reported_without_retry(self):
        with patch.object(dependencies.platform, 'freedesktop_os_release',
                          return_value={'ID': 'ubuntu', 'VERSION_ID': '24.04'}), \
                patch.object(dependencies.os, 'geteuid', return_value=1000), \
                patch.object(dependencies.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name), \
                patch.object(dependencies.subprocess, 'run',
                             side_effect=subprocess.CalledProcessError(1, ['sudo', '-n'])) as run:
            with self.assertRaisesRegex(dependencies.DependencyError, 'через sudo без запроса пароля'):
                dependencies.install_media_tools()
            self.assertEqual(run.call_count, 1)

    def test_unsupported_os_never_runs_installer(self):
        for release in ({'ID': 'debian', 'VERSION_ID': '12'}, {'ID': 'ubuntu', 'VERSION_ID': '22.04'}, {}):
            with self.subTest(release=release), \
                    patch.object(dependencies.platform, 'freedesktop_os_release', return_value=release), \
                    patch.object(dependencies.subprocess, 'run') as run:
                with self.assertRaisesRegex(dependencies.DependencyError, 'Ubuntu 24.04'):
                    dependencies.install_media_tools()
                run.assert_not_called()

    def test_install_failure_is_actionable_and_not_ignored(self):
        for error in (subprocess.CalledProcessError(100, ['apt-get', 'update']),
                      subprocess.TimeoutExpired(['apt-get', 'update'], 600)):
            with self.subTest(error=type(error).__name__), \
                    patch.object(dependencies.platform, 'freedesktop_os_release',
                                 return_value={'ID': 'ubuntu', 'VERSION_ID': '24.04'}), \
                    patch.object(dependencies.os, 'geteuid', return_value=0), \
                    patch.object(dependencies.shutil, 'which', return_value='/usr/bin/apt-get'), \
                    patch.object(dependencies.subprocess, 'check_output', return_value='amd64\n'), \
                    patch.object(dependencies.subprocess, 'run', side_effect=error) as run:
                with self.assertRaisesRegex(dependencies.DependencyError, 'Не удалось установить FFmpeg/ffprobe'):
                    dependencies.install_media_tools()
                self.assertEqual(run.call_count, 1)

    def test_missing_privileges_do_not_prompt_or_try_install(self):
        with patch.object(dependencies.platform, 'freedesktop_os_release',
                          return_value={'ID': 'ubuntu', 'VERSION_ID': '24.04'}), \
                patch.object(dependencies.os, 'geteuid', return_value=1000), \
                patch.object(dependencies.shutil, 'which', side_effect=lambda name: '/usr/bin/apt-get' if name == 'apt-get' else None), \
                patch.object(dependencies.subprocess, 'run') as run:
            with self.assertRaisesRegex(dependencies.DependencyError, 'права root'):
                dependencies.install_media_tools()
            run.assert_not_called()

    def test_broken_executable_has_actionable_error(self):
        for error in (FileNotFoundError('loader missing'),
                      subprocess.CalledProcessError(1, ['ffmpeg', '-version']),
                      subprocess.TimeoutExpired(['ffmpeg', '-version'], 15)):
            with self.subTest(error=type(error).__name__), \
                    patch.object(dependencies.shutil, 'which', return_value='/bin/ffmpeg'), \
                    patch.object(dependencies.subprocess, 'run', side_effect=error):
                with self.assertRaisesRegex(dependencies.DependencyError, 'ffmpeg найден, но не запускается'):
                    dependencies.ensure_media_tools()

    def test_server_fails_before_reset_or_database_startup(self):
        with patch('sys.argv', ['app.py', '--reset']), \
                patch.object(dependencies, 'ensure_media_tools', side_effect=dependencies.DependencyError('Нет ffprobe')), \
                patch.object(app.Path, 'unlink') as unlink, \
                patch.object(app, 'Store') as store, \
                patch.object(app, 'ThreadingHTTPServer') as server, \
                patch('sys.stderr') as stderr:
            with self.assertRaises(SystemExit) as error:
                app.main()
        self.assertEqual(error.exception.code, 1)
        unlink.assert_not_called()
        store.assert_not_called()
        server.assert_not_called()
        self.assertIn('Нет ffprobe', ''.join(call.args[0] for call in stderr.write.call_args_list))


if __name__ == '__main__':
    unittest.main()
