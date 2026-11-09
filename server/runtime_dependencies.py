"""Prepare media executables before the server accepts work."""
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


MEDIA_TOOLS = ('ffmpeg', 'ffprobe')
FFMPEG_PACKAGE = 'ffmpeg=7:6.1.1-3ubuntu5'


class DependencyError(RuntimeError):
    pass


def missing_media_tools():
    return [tool for tool in MEDIA_TOOLS if not shutil.which(tool)]


def install_media_tools():
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        release = {}
    if release.get('ID') != 'ubuntu' or release.get('VERSION_ID') != '24.04':
        raise DependencyError('Автоустановка FFmpeg поддерживается на Ubuntu 24.04. '
                              'На этой ОС установите FFmpeg вместе с ffprobe и добавьте их в PATH.')
    apt = shutil.which('apt-get')
    if not apt:
        raise DependencyError('Для автоустановки FFmpeg на Ubuntu 24.04 нужен apt-get.')
    if os.geteuid() != 0:
        sudo = shutil.which('sudo')
        if not sudo:
            raise DependencyError('Для установки FFmpeg нужны права root или sudo без запроса пароля. '
                                  'Администратор может выполнить: sudo python3 server/runtime_dependencies.py')
        try:
            subprocess.run([sudo, '-n', sys.executable, str(Path(__file__).resolve())],
                           check=True, timeout=1800)
        except (OSError, subprocess.SubprocessError) as error:
            raise DependencyError('Не удалось подготовить FFmpeg через sudo без запроса пароля. '
                                  'Администратор может выполнить: sudo python3 server/runtime_dependencies.py') from error
        return

    print('Подготовка сервера: установка FFmpeg и ffprobe из официального репозитория Ubuntu…', flush=True)
    try:
        # Do not use third-party APT sources or change the host's repository configuration.
        with tempfile.TemporaryDirectory(prefix='story-apt-') as folder:
            path = Path(folder)
            path.chmod(0o755)
            (path / 'lists' / 'partial').mkdir(parents=True)
            sources = path / 'ubuntu.sources'
            architecture = subprocess.check_output(['dpkg', '--print-architecture'], encoding='utf-8', timeout=15).strip()
            mirror = ('https://archive.ubuntu.com/ubuntu' if architecture in ('amd64', 'i386')
                      else 'https://ports.ubuntu.com/ubuntu-ports')
            source_text = ('Types: deb\nURIs: ' + mirror + '\nSuites: noble\n'
                           'Components: main universe\n'
                           'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n')
            sources.write_text(source_text, encoding='utf-8')
            sources.chmod(0o644)
            command = [apt, '-o', f'Dir::Etc::sourcelist={sources}',
                                '-o', 'Dir::Etc::sourceparts=-',
                                '-o', f'Dir::State::lists={path / "lists"}',
                                '-o', 'DPkg::Lock::Timeout=120',
                                '-o', 'APT::Update::Error-Mode=any']
            env = dict(os.environ, DEBIAN_FRONTEND='noninteractive')
            subprocess.run(command + ['update'], check=True, timeout=600, env=env)
            subprocess.run(command + ['install', '-y', '--no-install-recommends', '--no-remove', '--reinstall', FFMPEG_PACKAGE],
                           check=True, timeout=900, env=env)
    except (OSError, subprocess.SubprocessError) as error:
        raise DependencyError('Не удалось установить FFmpeg/ffprobe. Проверьте доступ к репозиторию Ubuntu, '
                              'наличие пакета ' + FFMPEG_PACKAGE + ' и права root/sudo без запроса пароля. '
                              'После устранения причины повторите запуск сервера. '
                              f'Причина: {error}') from error


def ensure_media_tools():
    missing = missing_media_tools()
    if missing:
        install_media_tools()
        missing = missing_media_tools()
        if missing:
            raise DependencyError('После установки не найдены ' + ', '.join(missing) +
                                  '. Добавьте /usr/bin в PATH процесса сервера и повторите запуск.')
    for tool in MEDIA_TOOLS:
        try:
            subprocess.run([tool, '-version'], check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=15)
        except (OSError, subprocess.SubprocessError) as error:
            raise DependencyError(f'{tool} найден, но не запускается. Проверьте установку FFmpeg: {error}') from error


if __name__ == '__main__':
    try:
        ensure_media_tools()
    except DependencyError as error:
        raise SystemExit(str(error))
