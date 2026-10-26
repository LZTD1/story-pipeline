#!/usr/bin/env bash
# Запуск конвейера историй.
#   MYPWD='пароль' ./run.sh            — http://localhost:8760/login
#   MYPWD='пароль' ./run.sh --reset    — снести базу и настройки
set -e
cd "$(dirname "$0")"

command -v python3 >/dev/null || { echo "Нужен Python 3.10+"; exit 1; }

: "${CLODEX_API_KEY:?Задайте CLODEX_API_KEY в окружении или вкладке «Настройки»}"
: "${MYPWD:?Задайте MYPWD — без него вход в панель закрыт}"

exec python3 server/app.py "$@"
