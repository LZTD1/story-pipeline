"""Локальный сервер конвейера коротких атмосферных историй.

Без внешних зависимостей: только стандартная библиотека Python 3.10+.
Хранилище — SQLite (server/story.db), промпты и ключи — в server/settings.json.

Запуск:  python3 server/app.py [--port 8760] [--reset]
Открыть: http://localhost:8760
"""
from __future__ import annotations

import argparse
import copy
from contextlib import contextmanager
import json
import mimetypes
import os
import re
import shutil
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import subprocess
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import auth
import prompts
import motion
import scene_pipeline
import voice_first
import animation_references
import delegation
import speech_speed
import studio
import audio_ai
import sound_fx
import video_export
import agent_hub
import publish
import warmup
import browser_runtime
import server_browser
import captcha_service
import content_profiles
import runtime_dependencies
import style_design
import engine_runtime
import sys
from validation import validate_script, validate_animation, validate_style, strip_engine

ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT / "server"
WEB_DIR = ROOT / "web"
mimetypes.add_type('font/woff', '.woff')
DB_PATH = SERVER_DIR / "story.db"
SCHEMA_PATH = SERVER_DIR / "schema.sql"
SETTINGS_PATH = SERVER_DIR / "settings.json"

CLODEX_BASE = "https://clodex.xyz/v1"
# Без своего User-Agent urllib представляется «Python-urllib/3.x», а такие запросы часто блокирует защита сайта
# (Cloudflare): curl и браузер проходят, а приложение получает отказ. Поэтому запросы к провайдерам идут с обычным заголовком.
HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) StoryPipeline/1.0", "Accept": "application/json"}
FISH_TTS_URL = "https://api.fish.audio/v1/tts"

# Fish Audio: платные модели идут первыми, s2.1-pro-free — рабочая по умолчанию.
FISH_MODELS = ["s2.1-pro-free", "s2.1-pro", "s2-pro", "s1"]

DEFAULT_VOICES = [
    ("cc4f2b3b8e2e4ceca4ac7ce19859a1f7", "Диктор — нейтральный (без мистики)", "мужской", "диктор"),
    ("ad345871bcbd4ab0af5f3af9940287d2", "Игровой диктор", "мужской", "диктор"),
    ("af5a794626ce47988446235baed3b0af", "Мужской герой", "мужской", "герой"),
    ("9b9bf923f0824c8ba6f92553f33d2169", "Женский герой", "женский", "герой"),
    ("be241b39602049c4bea976fb6a353e9a", "Мужской диктор", "мужской", "диктор"),
    ("d47c1d717ae94a5297f1a8dc9c2631aa", "Мужской 2", "мужской", "второй"),
    ("b8eb94494a8f4f698201f5d14f70f535", "Женский 2", "женский", "второй"),
]

# Категория «English»: те же голоса Fish Audio (модели S1/S2 многоязычные) под своими ID, чтобы
# английские и русские реплики можно было озвучивать разными голосами. Свой голос — кнопкой «Добавить голос».
LANGUAGES = ('ru', 'en')
LANGUAGE_NAMES = {'ru': 'Русский', 'en': 'English'}
DEFAULT_VOICES_EN = [
    ("en_cc4f2b3b8e2e4ceca4ac7ce19859a1f7", "Narrator — neutral", "мужской", "диктор"),
    ("en_af5a794626ce47988446235baed3b0af", "Male hero", "мужской", "герой"),
    ("en_9b9bf923f0824c8ba6f92553f33d2169", "Female hero", "женский", "герой"),
    ("en_be241b39602049c4bea976fb6a353e9a", "Male narrator", "мужской", "диктор"),
    ("en_d47c1d717ae94a5297f1a8dc9c2631aa", "Male 2", "мужской", "второй"),
    ("en_b8eb94494a8f4f698201f5d14f70f535", "Female 2", "женский", "второй"),
]


def voice_lang(value) -> str:
    """Язык из запроса: 'ru' (по умолчанию) или 'en'."""
    if value in (None, ''):
        return 'ru'
    if value not in LANGUAGES:
        raise ValueError('Неизвестный язык: ожидается ru или en')
    return value


def lang_key(item, lang: str) -> str:
    """Ключ словарей настроек истории (cueTexts, voiceAssignments, speechDrafts…): русский — как раньше, английский — «id:en»."""
    return str(item) if lang == 'ru' else f'{item}:{lang}'


# Все промпты моделей живут в server/prompts.py и редактируются из вкладки «Настройки».


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Настройки
# --------------------------------------------------------------------------- #
DEFAULT_SETTINGS = {
    "clodexApiKey": "",
    # Звуковые эффекты: Freesound (бесплатный ключ); без ключа — встроенный синтез.
    "freesoundApiKey": "",
    "fishApiKey": "",
    "telegramBotToken": "",
    "telegramUserId": "",
    "captchaPublicUrl": "",
    "chatModel": "gpt-5.6-terra",
    "animModel": "claude-sonnet-5-5",
    "fishModel": "s2.1-pro-free",
    "episodes": 3,
    "partsPerEpisode": 3,
    "partDurationSec": 60,
    "sceneMaxDurationSec": 15,
    "sceneMinCount": 4,
    "sceneMaxCount": 12,
    "scenePlanAttempts": 2,
    "minWords": 120,
    "maxWords": 180,
    "ideaCount": 10,
    "genre": "выживания, мистики или триллера",
    "temperature": 0.95,
    "maxTokensScript": 4000,
    "maxTokensIdeas": 4000,
    "autoVoiceAssign": True,
    "stressMarks": True,
    "ttsConcurrency": 3,
    "ttsAttempts": 3,
    "targetSpeed": 1.0,
    "styleDirection": "",
    "canvasWidth": 540,
    "canvasHeight": 960,
}
# Промпты: ключи настроек = ключи prompts.PROMPTS, значения по умолчанию — стандартные тексты.
DEFAULT_SETTINGS.update(prompts.defaults())
# Ключи никогда не уходят в браузер: только признак «задан».
SECRET_SETTINGS = ("clodexApiKey", "fishApiKey", "freesoundApiKey", "telegramBotToken")


# Поля блока «Анимация · ограничения и повторы»: диапазон и подпись для сообщений об ошибке.
SCENE_LIMITS = {
    'sceneMaxDurationSec': (3, 120, 'Максимум секунд на сцену'),
    'sceneMinCount': (1, 100, 'Минимум сцен'),
    'sceneMaxCount': (1, 200, 'Обычный максимум сцен'),
    'scenePlanAttempts': (1, 5, 'Попыток исправления плана'),
}


def _limit_int(value):
    """Целое число из значения настройки: 15, 15.0 и "15" → 15; дроби, пустота и текст → None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str) and re.fullmatch(r'\s*\d+(?:\.0+)?\s*', value):
        return int(float(value))
    return None


def _sanitize_scene_limits(data: dict) -> None:
    """Старое или испорченное значение в settings.json не должно блокировать сохранение любых настроек."""
    for key, (lo, hi, _label) in SCENE_LIMITS.items():
        value = _limit_int(data.get(key))
        data[key] = value if value is not None and lo <= value <= hi else DEFAULT_SETTINGS[key]
    if data['sceneMinCount'] > data['sceneMaxCount']:
        data['sceneMinCount'], data['sceneMaxCount'] = DEFAULT_SETTINGS['sceneMinCount'], DEFAULT_SETTINGS['sceneMaxCount']


def load_settings() -> dict:
    data = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            data.update(json.loads(SETTINGS_PATH.read_text("utf-8")))
        except json.JSONDecodeError:
            pass
    data.pop("elevenLabsApiKey", None)  # ElevenLabs удалён: старый ключ из settings.json не используется
    _sanitize_scene_limits(data)
    for env_key, field in (("CLODEX_API_KEY", "clodexApiKey"), ("API_FISH", "fishApiKey"),
                           ("FREESOUND_API_KEY", "freesoundApiKey"), ("TELEGRAM_BOT_TOKEN", "telegramBotToken"),
                           ("TELEGRAM_USER_ID", "telegramUserId"), ("CAPTCHA_PUBLIC_URL", "captchaPublicUrl")):
        if not data.get(field) and os.environ.get(env_key):
            data[field] = os.environ[env_key]
    return data


_settings_lock = threading.Lock()
_settings_cache: dict = {}


def get_settings() -> dict:
    with _settings_lock:
        if not _settings_cache:
            _settings_cache.update(load_settings())
        return dict(_settings_cache)


# Позднее связывание: тесты и рабочий код подменяют get_settings, промпты читают актуальные настройки.
prompts.configure(lambda: get_settings())
sound_fx.configure(lambda: get_settings())
captcha_service.configure(lambda: get_settings())


def stored_settings(values: dict) -> dict:
    """Промпты, совпадающие со стандартными, не сохраняются: обновления текстов по умолчанию доходят до пользователя."""
    return {k: values[k] for k in DEFAULT_SETTINGS
            if k in values and not (k in prompts.DEFAULTS and prompts.is_default(k, values[k]))}


def save_settings(patch: dict) -> dict:
    global _settings_cache
    with _settings_lock:
        _settings_cache.update(load_settings())
        for k, v in patch.items():
            if k in DEFAULT_SETTINGS:
                _settings_cache[k] = prompts.DEFAULTS[k] if k in prompts.DEFAULTS and prompts.is_default(k, v) else v
        data = {k: _settings_cache[k] for k in DEFAULT_SETTINGS}
        SETTINGS_PATH.write_text(json.dumps(stored_settings(data), ensure_ascii=False, indent=2), "utf-8")
        if os.name == 'posix':
            SETTINGS_PATH.chmod(0o600)
        return dict(data)


# --------------------------------------------------------------------------- #
# SQLite
# --------------------------------------------------------------------------- #
class Store:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        is_new = self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='voices'").fetchone() is None
        self._repair_versioned_rows()
        self.conn.executescript(SCHEMA_PATH.read_text("utf-8"))
        self._migrate()
        self.conn.commit()
        if is_new:
            self._seed()
        self._seed_languages()

    def _migrate(self) -> None:
        """Колонки, добавленные после первой версии схемы: старая база дополняется без потери данных."""
        added = {
            'voices': (('lang', "TEXT NOT NULL DEFAULT 'ru'"), ('ref', "TEXT NOT NULL DEFAULT ''")),
            'voicetracks': (('lang', "TEXT NOT NULL DEFAULT 'ru'"),),
        }
        for table, columns in added.items():
            have = {row['name'] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, decl in columns:
                if name not in have:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    def _seed_languages(self) -> None:
        """Категория «English» появляется один раз; удалённые пользователем голоса не возвращаются."""
        if self.conn.execute("SELECT 1 FROM settings WHERE key='voicesEnSeeded'").fetchone():
            return
        start = self.conn.execute("SELECT COALESCE(MAX(pos),0)+1 AS p FROM voices").fetchone()['p']
        for pos, (vid, name, gender, role) in enumerate(DEFAULT_VOICES_EN, start):
            self.conn.execute(
                "INSERT OR IGNORE INTO voices(id,name,gender,role,builtin,pos,lang,ref) VALUES (?,?,?,?,1,?,'en',?)",
                (vid, name, gender, role, pos, vid.removeprefix('en_')),
            )
        self.conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('voicesEnSeeded','1')")
        self.conn.commit()

    def _repair_versioned_rows(self) -> None:
        """Normalize rows written before version/final uniqueness was enforced."""
        for table in ('revisions', 'animations'):
            exists = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not exists:
                continue
            groups = self.conn.execute(
                f"SELECT story_id,part FROM {table} GROUP BY story_id,part "
                "HAVING COUNT(*) > COUNT(DISTINCT version)"
            ).fetchall()
            for group in groups:
                rows = self.conn.execute(
                    f"SELECT id FROM {table} WHERE story_id=? AND part=? ORDER BY version,id",
                    (group['story_id'], group['part']),
                ).fetchall()
                for version, row in enumerate(rows, 1):
                    self.conn.execute(f"UPDATE {table} SET version=? WHERE id=?", (version, row['id']))

            duplicate_finals = self.conn.execute(
                f"SELECT story_id,part FROM {table} WHERE is_final=1 "
                "GROUP BY story_id,part HAVING COUNT(*) > 1"
            ).fetchall()
            for group in duplicate_finals:
                rows = self.conn.execute(
                    f"SELECT id FROM {table} WHERE story_id=? AND part=? AND is_final=1 "
                    "ORDER BY version DESC,id DESC",
                    (group['story_id'], group['part']),
                ).fetchall()
                self.conn.executemany(
                    f"UPDATE {table} SET is_final=0 WHERE id=?",
                    ((row['id'],) for row in rows[1:]),
                )
        self.conn.commit()

    def _seed(self) -> None:
        for pos, (vid, name, gender, role) in enumerate(DEFAULT_VOICES):
            self.conn.execute(
                "INSERT OR IGNORE INTO voices(id,name,gender,role,builtin,pos) VALUES (?,?,?,?,1,?)",
                (vid, name, gender, role, pos),
            )
        self.conn.commit()

    def q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute(sql, args).fetchone()

    def x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    @contextmanager
    def transaction(self):
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.rollback()
                raise
            else:
                self.conn.commit()

    def add_revision(self, story_id: int, part: int, body: str, source: str,
                     parent_id: int | None, created_at: str, update_story_at: str | None = None) -> int:
        with self.transaction() as conn:
            version = conn.execute(
                "SELECT COALESCE(MAX(version),0)+1 AS v FROM revisions WHERE story_id=? AND part=?",
                (story_id, part),
            ).fetchone()['v']
            cur = conn.execute(
                "INSERT INTO revisions(story_id,part,version,body,source,parent_id,is_final,created_at) "
                "VALUES (?,?,?,?,?,?,0,?)",
                (story_id, part, version, body, source, parent_id, created_at),
            )
            if update_story_at is not None:
                conn.execute(
                    "UPDATE stories SET updated_at=?,status='scripted' WHERE id=?",
                    (update_story_at, story_id),
                )
            return cur.lastrowid

    def add_animation(self, story_id: int, part: int, html: str, brief: str, created_at: str):
        with self.transaction() as conn:
            version = conn.execute(
                "SELECT COALESCE(MAX(version),0)+1 AS v FROM animations WHERE story_id=? AND part=?",
                (story_id, part),
            ).fetchone()['v']
            cur = conn.execute(
                "INSERT INTO animations(story_id,part,version,html,brief,is_final,created_at) "
                "VALUES (?,?,?,?,?,0,?)",
                (story_id, part, version, html, brief, created_at),
            )
            return cur.lastrowid, version

    def set_revision_final(self, story_id: int, part: int, revision_id: int, updated_at: str) -> bool:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT id FROM revisions WHERE id=? AND story_id=? AND part=?",
                (revision_id, story_id, part),
            ).fetchone()
            if not row:
                return False
            conn.execute("UPDATE revisions SET is_final=0 WHERE story_id=? AND part=?", (story_id, part))
            conn.execute("UPDATE revisions SET is_final=1 WHERE id=?", (revision_id,))
            conn.execute(
                "UPDATE stories SET updated_at=?,status='scripted' WHERE id=?", (updated_at, story_id)
            )
            return True

    def set_animation_final(self, story_id: int, animation_id: int) -> bool:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT part FROM animations WHERE id=? AND story_id=?", (animation_id, story_id)
            ).fetchone()
            if not row:
                return False
            conn.execute(
                "UPDATE animations SET is_final=0 WHERE story_id=? AND part=?",
                (story_id, row['part']),
            )
            conn.execute("UPDATE animations SET is_final=1 WHERE id=?", (animation_id,))
            return True


store: Store | None = None


# --------------------------------------------------------------------------- #
# HTTP-клиент к нейросетям
# --------------------------------------------------------------------------- #
class UpstreamError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def provider_error_text(detail: str) -> str:
    """Короткое описание ответа провайдера с ошибкой: JSON, HTML-страница защиты сайта или просто текст."""
    text = (detail or '').strip()
    try:
        payload = json.loads(text)
        err = payload.get('error')
        message = err.get('message') if isinstance(err, dict) else (err or payload.get('message') or payload.get('detail'))
        if message:
            text = str(message)
    except (ValueError, AttributeError):
        title = re.search(r'<title[^>]*>(.*?)</title>', text, re.I | re.S)
        if title:
            text = 'страница защиты сайта: ' + title.group(1)
        text = re.sub(r'<[^>]+>', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()[:300]


def _post(url: str, headers: dict, body: dict, timeout: int = 300) -> dict:
    started = time.monotonic()
    headers = {**HTTP_HEADERS, **headers}
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            print(f'[{now()}] provider response: endpoint={url.rsplit("/", 1)[-1]} '
                  f'status={resp.status} seconds={time.monotonic() - started:.1f}', flush=True)
            return payload
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:2000]
        elapsed = time.monotonic() - started
        print(f'[{now()}] provider error: endpoint={url.rsplit("/", 1)[-1]} '
              f'status={e.code} seconds={elapsed:.1f} detail={detail[:500]}', flush=True)
        if e.code == 504:
            request_id = ''
            try:
                payload = json.loads(detail)
                request_id = str(payload.get('request_id') or '')[:150]
            except (ValueError, AttributeError):
                pass
            raise UpstreamError(504,
                'Шлюз провайдера прервал ожидание модели (HTTP 504). '
                'Это внешний таймаут, не лимит токенов и не таймаут сайта. '
                'Увеличение времени ожидания на сайте его не устраняет. '
                'Автоматический повтор не запущен, чтобы не дублировать платный запрос.'
                + (f' ID запроса: {request_id}' if request_id else '')) from e
        raise UpstreamError(e.code, f"HTTP {e.code}: {detail}") from e
    except TimeoutError as e:
        raise UpstreamError(
            504,
            f"Провайдер не прислал ответ за {timeout} с. Уменьшите объём HTML или повторите генерацию.",
        ) from e
    except Exception as e:  # сеть, таймаут
        raise UpstreamError(502, f"{type(e).__name__}: {e}") from e


def fresh_generation_messages(messages: list[dict]) -> list[dict]:
    """Новый вход модели на каждом запуске без изменения сохранённого промпта."""
    result = [dict(message) for message in messages]
    for message in reversed(result):
        if message.get('role') == 'user' and isinstance(message.get('content'), str):
            message['content'] += '\n\n' + prompts.render('freshGenerationPrompt', id=secrets.token_hex(16))
            break
    return result


def call_terra(messages: list[dict], *, temperature: float, max_tokens: int, system: str = "", model: str = "") -> str:
    s = get_settings()
    if model:
        s = dict(s, chatModel=model)
    if 'claude' in s['chatModel'].lower():
        return call_sonnet(messages, max_tokens=max_tokens, system=system, model=s['chatModel'], timeout=1440)
    messages = fresh_generation_messages(messages)
    key = s["clodexApiKey"]
    if not key:
        raise UpstreamError(401, "Не задан CLODEX_API_KEY («Настройки» → «Сервис» или переменная окружения)")
    msgs = ([{"role": "system", "content": system}] if system else []) + messages
    data = _post(
        f"{CLODEX_BASE}/chat/completions",
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Cache-Control": "no-cache, no-store"},
        {
            "model": s["chatModel"],
            "messages": msgs,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }, timeout=1440
    )
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise UpstreamError(502, f"Неожиданный ответ модели: {str(data)[:500]}")


def anthropic_text(data: dict, model: str, max_tokens: int) -> str:
    """Extract final text; log response metadata without thinking/signatures."""
    parts = data.get('content') or []
    blocks = [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []
    text = ''.join(p['text'] for p in blocks
                   if p.get('type') == 'text' and isinstance(p.get('text'), str))
    reason = data.get('stop_reason')
    if not text.strip() or reason == 'max_tokens':
        usage = data.get('usage') or {}
        diagnostic = {
            'requested_model': model, 'response_model': data.get('model'),
            'stop_reason': reason, 'max_tokens': max_tokens,
            'block_types': [p.get('type', 'unknown') for p in blocks],
            'text_chars': len(text),
            'usage': {k: usage.get(k) for k in ('input_tokens', 'output_tokens')}
                     if isinstance(usage, dict) else {},
        }
        print(f'[{now()}] model response: {json.dumps(diagnostic, ensure_ascii=False)}', flush=True)
        if reason == 'max_tokens':
            raise UpstreamError(502, 'Ответ модели достиг установленного лимита токенов '
                                f'({max_tokens}) и может быть обрезан. '
                                + ('Готового текста нет.' if not text.strip() else 'Полный результат не получен.'))
        if any(p.get('type') in ('thinking', 'redacted_thinking') for p in blocks):
            raise UpstreamError(502, 'Провайдер вернул служебные блоки размышления без готового текста. '
                                f'Причина остановки: {reason or "не указана"}. Повторите запрос.')
        if not text.strip():
            raise UpstreamError(502, 'Провайдер вернул ответ без готового текста. '
                                f'Причина остановки: {reason or "не указана"}. Повторите запрос.')
    return text


def call_sonnet(messages: list[dict], *, max_tokens: int, system: str = "", model: str = "", timeout: int = 300) -> str:
    """Anthropic Messages API — claude-sonnet-5-5 доступен только через него."""
    s = get_settings()
    messages = fresh_generation_messages(messages)
    model = model or s['animModel']
    key = s["clodexApiKey"]
    if not key:
        raise UpstreamError(401, "Не задан CLODEX_API_KEY")
    if 'claude' not in model.lower():
        data = _post(f'{CLODEX_BASE}/chat/completions',
                     {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json', 'Cache-Control': 'no-cache, no-store'},
                     {'model': model, 'messages': ([{'role': 'system', 'content': system}] if system else []) + messages,
                      'max_tokens': max_tokens}, timeout=timeout)
        text = data.get('choices', [{}])[0].get('message', {}).get('content')
        if not isinstance(text, str) or not text.strip():
            raise UpstreamError(502, 'Модель вернула пустой текст')
        return text
    msgs = ([{"role": "system", "content": system}] if system else []) + messages
    data = _post(
        f"{CLODEX_BASE}/messages",
        {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "Cache-Control": "no-cache, no-store",
            "Content-Type": "application/json",
        },
        {"model": model, "max_tokens": max_tokens, "messages": messages, **({"system": system} if system else {})},
        timeout=timeout,
    )
    return anthropic_text(data, model, max_tokens)


def voice_reference(voice_id: str) -> str:
    """Fish Audio reference_id голоса: у английских копий встроенных голосов он задан в колонке ref."""
    if store is None:
        return voice_id
    try:
        row = store.one("SELECT ref FROM voices WHERE id=?", (voice_id,))
    except sqlite3.Error:
        return voice_id
    return (row['ref'] or voice_id) if row else voice_id


def call_fish_tts(text: str, voice_id: str, model: str) -> bytes:
    s = get_settings()
    key = s["fishApiKey"]
    if not key:
        raise UpstreamError(401, "Не задан API_FISH («Настройки» → «Озвучка» или переменная окружения)")
    body = {"text": text, "reference_id": voice_reference(voice_id), "format": "mp3"}
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "model": model or s["fishModel"],
    }
    req = urllib.request.Request(FISH_TTS_URL, data=json.dumps(body).encode(), headers={**HTTP_HEADERS, **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        raise UpstreamError(e.code, f"Fish Audio HTTP {e.code}: {e.read().decode('utf-8','replace')[:500]}") from e
    except Exception as e:
        raise UpstreamError(502, f"Fish Audio: {type(e).__name__}: {e}") from e


# --------------------------------------------------------------------------- #
# Разбор ответа terra: 3 части + кулдауны
# --------------------------------------------------------------------------- #
CREDITS_RE = re.compile(r"«([^»]+)»")
REPLICA_RE = re.compile(r"^[—–\-]\s*(.+)$")


def split_cues(script: str) -> list[str]:
    """Split paragraphs into short speech chunks, preferring sentence boundaries."""
    out: list[str] = []
    for block in re.split(r"\n\s*\n", script.replace("\r\n", "\n")):
        b = " ".join(block.split())
        if not b or b.lower().startswith("титры:"):
            continue
        out.extend(split_speech_chunk(b))
    return out


# Нарезка реплик: мягкий предел — обычная длина, жёсткий — допустимый
# перебор ради целого предложения, максимум — крайний случай без пунктуации.
MIN_CUE_WORDS = 5
SOFT_CUE_WORDS = 20
SOFT_CUE_CHARS = 130
HARD_CUE_WORDS = 26
HARD_CUE_CHARS = 175
MAX_CUE_WORDS = 30
MAX_CUE_CHARS = 200

_SENTENCE_END_RE = re.compile(r'[.!?…][»”"\')\]]*$')
_CLAUSE_END_RE = re.compile(r'[,;:—–][»”"\')\]]*$')
_CUE_EDGES = '«»“”"\'()[]'
_CUE_ABBREVIATIONS = frozenset({
    'т.д.', 'т.п.', 'т.е.', 'т.к.', 'т.ч.', 'др.', 'пр.', 'см.', 'г.', 'гг.',
    'в.', 'вв.', 'ул.', 'им.', 'рис.', 'стр.', 'напр.', 'тов.', 'руб.',
    'млн.', 'млрд.', 'тыс.', 'проф.', 'акад.', 'англ.', 'рус.', 'лат.',
})
_CUE_CONJUNCTIONS = frozenset({
    'и', 'а', 'но', 'что', 'чтобы', 'если', 'когда', 'как', 'или', 'либо',
    'зато', 'хотя', 'поэтому', 'потому', 'причём', 'причем', 'пока',
})


def _cue_core(word: str) -> str:
    return word.strip(_CUE_EDGES).lower()


def _cue_is_sentence_end(word: str) -> bool:
    if not _SENTENCE_END_RE.search(word):
        return False
    core = _cue_core(word)
    # «1941 г.», «и т.д.» и инициалы не завершают предложение.
    return core not in _CUE_ABBREVIATIONS and not re.fullmatch(r'[а-яёa-z]\.', core)


def _cue_fits(words: list[str], max_words: int, max_chars: int) -> bool:
    return len(words) <= max_words and len(' '.join(words)) <= max_chars


def _cue_max_fit(words: list[str], max_words: int, max_chars: int) -> int:
    chars = 0
    best = 0
    for i, word in enumerate(words):
        chars += len(word) + (1 if i else 0)
        if i + 1 > max_words or chars > max_chars:
            break
        best = i + 1
    return best


def _cue_sentences(words: list[str]) -> list[list[str]]:
    out, start = [], 0
    for i, word in enumerate(words):
        if _cue_is_sentence_end(word):
            out.append(words[start:i + 1])
            start = i + 1
    if start < len(words):
        out.append(words[start:])
    return out


def _cue_is_conjunction(words: list[str], i: int) -> bool:
    core = _cue_core(words[i])
    if core not in _CUE_CONJUNCTIONS:
        return False
    previous = _cue_core(words[i - 1])
    if core == 'что' and previous in {'потому', 'то', 'всё', 'все'}:
        return False
    return not (core == 'как' and previous == 'так')


def _cue_cut(words: list[str], soft_words: int, soft_chars: int):
    """Вернуть число слов в левой части или None, если резать не нужно."""
    n = len(words)
    soft_end = _cue_max_fit(words, soft_words, soft_chars)
    hard_end = _cue_max_fit(words, HARD_CUE_WORDS, HARD_CUE_CHARS)
    min_words = min(MIN_CUE_WORDS, max(1, n - 1))

    def usable(k: int) -> bool:
        return min_words <= k <= hard_end and n - k >= min_words

    sentence = [i + 1 for i, word in enumerate(words) if _cue_is_sentence_end(word)]
    clause = [i + 1 for i, word in enumerate(words) if _CLAUSE_END_RE.search(word)]
    conjunction = [i for i in range(1, n) if _cue_is_conjunction(words, i)]

    # Сначала договариваем клаузу или предложение чуть за мягким пределом:
    # лучше лёгкий перебор, чем разрыв посреди фразы.
    for pool in (sentence, clause):
        after = [k for k in pool if k > soft_end and usable(k)]
        if after:
            return min(after)
    for pool in (sentence, clause):
        before = [k for k in pool if k <= soft_end and usable(k)]
        if before:
            return max(before)
    after = [k for k in conjunction if k > soft_end and usable(k)]
    if after:
        return min(after)
    before = [k for k in conjunction if k <= soft_end and usable(k)]
    if before:
        return max(before)
    # Длинное предложение без пунктуации: до абсолютного предела терпим
    # перебор, дальше режем по слову и не оставляем огрызок.
    if n <= MAX_CUE_WORDS and len(' '.join(words)) <= MAX_CUE_CHARS:
        return None
    k = min(max(soft_end, min_words), n - min_words)
    return k if 0 < k < n else None


def _cue_split_long(words: list[str], soft_words: int, soft_chars: int) -> list[list[str]]:
    if _cue_fits(words, HARD_CUE_WORDS, HARD_CUE_CHARS):
        return [words]
    cut = _cue_cut(words, soft_words, soft_chars)
    if not cut or cut <= 0 or cut >= len(words):
        return [words]
    return [words[:cut]] + _cue_split_long(words[cut:], soft_words, soft_chars)


def split_speech_chunk(text: str, max_words: int = SOFT_CUE_WORDS,
                       max_chars: int = SOFT_CUE_CHARS) -> list[str]:
    """Split text into speech cues without cutting inside a sentence.

    Whole sentences are packed while they fit the soft limit. A sentence a
    little longer survives whole up to the hard limit; only truly long
    sentences are cut at punctuation, then at conjunctions, and hard-cut as a
    last resort. Actual duration still depends on the selected voice.
    """
    words = text.split()
    if not words:
        return []
    chunks: list[str] = []
    pack: list[str] = []

    def flush() -> None:
        if pack:
            chunks.append(' '.join(pack))
            pack.clear()

    for sentence in _cue_sentences(words):
        if _cue_fits(sentence, max_words, max_chars):
            if pack and not _cue_fits(pack + sentence, max_words, max_chars):
                flush()
            pack.extend(sentence)
        elif _cue_fits(sentence, HARD_CUE_WORDS, HARD_CUE_CHARS):
            flush()
            chunks.append(' '.join(sentence))
        else:
            flush()
            pieces = _cue_split_long(sentence, max_words, max_chars)
            chunks.extend(' '.join(piece) for piece in pieces[:-1])
            pack[:] = pieces[-1]
    flush()
    return chunks


def cue_is_speech(cue: str) -> bool:
    """Есть ли в реплике прямая речь."""
    return bool(CREDITS_RE.search(cue)) or bool(REPLICA_RE.match(cue))


def extract_cues(html: str) -> list[dict]:
    """Вытащить из HTML-анимации массив CUES: [{key, start, end, text}].

    Берём последнее присваивание `CUES = [`, а не первое вхождение слова —
    иначе попадём в `CUES.length` внутри цикла отрисовки.
    """
    defs = list(re.finditer(r"\b(?:const|let|var)?\s*CUES\s*=\s*\[", html))
    if not defs:
        return []
    start = defs[-1].end() - 1
    depth, end = 0, None
    for j in range(start, len(html)):
        if html[j] == "[":
            depth += 1
        elif html[j] == "]":
            depth -= 1
            if depth == 0:
                end = j
                break
    if end is None:
        return []
    raw = html[start : end + 1]
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [{'key': str(c['key']), 'start': float(c['start']), 'end': float(c['end']), 'text': str(c['text'])} for c in parsed]
    except (ValueError, TypeError, KeyError):
        pass
    raw = re.sub(r'''["'](key|start|end|text)["']\s*:''', r'\1:', raw)
    out = []
    for m in re.finditer(
        r"\{\s*key\s*:\s*['\"]([^'\"]+)['\"]\s*,\s*start\s*:\s*([\d.]+)\s*,\s*end\s*:\s*([\d.]+)\s*,\s*text\s*:\s*(['\"])(.+?)\4",
        raw,
        re.S,
    ):
        out.append(
            {"key": m.group(1), "start": float(m.group(2)), "end": float(m.group(3)), "text": m.group(5)}
        )
    return out


def split_script(text: str) -> dict[int, str]:
    """Разделить сценарий на Часть 1/2/3 по заголовкам «Часть N»."""
    text = text.replace("\r\n", "\n").strip()
    parts: dict[int, str] = {}
    marks = list(re.finditer(r"(?im)^\s*(?:#{1,4}\s*)?(?:\*\*)?Часть\s*([123])(?:\*\*)?\s*$", text))
    if not marks:
        marks = list(re.finditer(r"(?i)Часть\s*([123])\b", text))
    if not marks:
        return {1: text}
    for idx, m in enumerate(marks):
        num = int(m.group(1))
        body = text[m.end() : marks[idx + 1].start() if idx + 1 < len(marks) else len(text)]
        body = body.strip().strip("—–-:").strip()
        if body:
            parts[num] = body
    return parts or {1: text}


def strip_fences(text: str) -> str:
    t = text.strip()
    fence = re.match(r"^```(?:html|json)?\s*\n(.*)\n```\s*$", t, re.S)
    if fence:
        return fence.group(1)
    return t


def ensure_html(text: str) -> str:
    html = strip_fences(text)
    if not re.search(r"<html|<body|<svg", html, re.I):
        html = "<!doctype html><html><head><meta charset='utf-8'></head><body>\n" + html
    return html


# --------------------------------------------------------------------------- #
# Бизнес-логика
# --------------------------------------------------------------------------- #
def story_row(sid: int) -> sqlite3.Row | None:
    return store.one("SELECT * FROM stories WHERE id=?", (sid,))


def story_payload(row: sqlite3.Row) -> dict:
    sid = row["id"]
    ideas = store.q("SELECT * FROM ideas WHERE story_id=? ORDER BY pos", (sid,))
    revs = store.q("SELECT * FROM revisions WHERE story_id=? ORDER BY part, version", (sid,))
    anims = store.q("SELECT id,part,version,is_final,created_at,brief FROM animations WHERE story_id=? ORDER BY part,version", (sid,))
    vt = store.q("SELECT * FROM voicetracks WHERE story_id=? ORDER BY part,id", (sid,))
    by_part: dict[str, list] = {}
    for r in revs:
        by_part.setdefault(str(r["part"]), []).append(
            {
                "id": r["id"],
                "version": r["version"],
                "body": r["body"],
                "source": r["source"],
                "isFinal": bool(r["is_final"]),
                "createdAt": r["created_at"],
                "wordCount": len(r["body"].split()),
            }
        )
    anim_full = [
        {
            "id": a["id"],
            "part": a["part"],
            "version": a["version"],
            "isFinal": bool(a["is_final"]),
            "createdAt": a["created_at"],
            "brief": a["brief"],
        }
        for a in anims
    ]
    for a in anim_full:
        a["hasAudio"] = any(t["anim_id"] == a["id"] and t["ok"] for t in vt)
    settings = json.loads(row['settings_json'])
    return {
        "id": sid,
        "title": row["title"],
        "visualStyle": settings.get('visualStyle', ''),
        "visualStyleData": settings.get('visualStyleData'),
        "styleOptions": settings.get('styleOptions'),
        "motionStyle": motion.story_options(settings, bool(anim_full))['motionStyle'],
        "detailLevel": motion.story_options(settings, bool(anim_full))['detailLevel'],
        "contentProfile": settings.get('contentProfile'),
        "scriptDetails": settings.get('scriptDetails', ''),
        "animationDetails": settings.get('animationDetails', {}),
        "audioProjects": settings.get('audioProjects', {}),
        "voiceAssignments": settings.get('voiceAssignments', {}),
        "cueTexts": settings.get('cueTexts', {}),
        "workflowMode": settings.get('workflowMode', 'animation-first'),
        # Языки озвучки и субтитров: галочки «Русский» / «English» на шаге «Озвучка».
        "speechLanguages": voice_first.languages(settings),
        "speechDrafts": settings.get('speechDrafts', {}),
        "voiceSpeeds": settings.get('voiceSpeeds', {}),
        "speechSnapshots": settings.get('speechSnapshots', {}),
        # Новая озвучка, перенесённая в уже собранный ролик: тайминги реплик и карта времени.
        "speechTimelines": settings.get('speechTimelines', {}),
        "speechSyncErrors": settings.get('speechSyncErrors', {}),
        "cueSpeech": settings.get('cueSpeech', {}),
        "speechOutdated": [a['id'] for a in anim_full
                           if settings.get('speechSnapshots', {}).get(str(a['id'])) and
                           settings['speechSnapshots'][str(a['id'])] != voice_first.fingerprint(
                               settings.get('speechDrafts', {}).get(str(a['part']), {}))],
        # То же для английской озвучки: {"en": [id ролика, …]}.
        "speechOutdatedByLang": {lang: [a['id'] for a in anim_full
                                        if settings.get('speechSnapshots', {}).get(lang_key(a['id'], lang)) and
                                        settings['speechSnapshots'][lang_key(a['id'], lang)] != voice_first.fingerprint(
                                            settings.get('speechDrafts', {}).get(lang_key(a['part'], lang), {}))]
                                 for lang in LANGUAGES if lang != 'ru'},
        "interactiveFeedback": settings.get('interactiveFeedback', [])[-50:],
        "status": row["status"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "ideas": [dict(i) for i in ideas],
        "revisions": by_part,
        "animations": anim_full,
        "voiceTracks": [
            {
                "id": t["id"],
                "part": t["part"],
                "animId": t["anim_id"],
                "cueKey": t["cue_key"],
                "voiceId": t["voice_id"],
                "model": t["model"],
                "stressed": t["stressed"],
                "bytes": t["bytes"],
                "ok": bool(t["ok"]),
                "error": t["error"],
                "lang": t["lang"],
            }
            for t in vt
        ],
    }


def latest_final(story_id: int, part: int) -> sqlite3.Row | None:
    return store.one(
        "SELECT * FROM revisions WHERE story_id=? AND part=? AND is_final=1", (story_id, part)
    )


def add_revision(story_id: int, part: int, body: str, source: str,
                 parent_id: int | None = None, update_story_at: str | None = None) -> int:
    return store.add_revision(story_id, part, body, source, parent_id, now(), update_story_at)


SCRIPT_JOBS = {}
SCRIPT_JOB_LOCK = threading.RLock()


def persist_script_job(job):
    store.x('INSERT OR REPLACE INTO animation_jobs(id,payload) VALUES (?,?)',
            ('script:' + job['id'], json.dumps(job, ensure_ascii=False)))


def generate_script_job(sid, topic, job_id):
    def update(**values):
        with SCRIPT_JOB_LOCK:
            job = SCRIPT_JOBS[job_id]
            job.update(values, updatedAt=now())
            persist_script_job(job)
    try:
        s = get_settings()
        s = dict(s, chatModel=SCRIPT_JOBS[job_id].get('model') or s['chatModel'])
        profile = SCRIPT_JOBS[job_id].get('contentProfile')
        if profile:
            s = dict(s, contentProfile=profile)
        s['interactiveFeedback'] = SCRIPT_JOBS[job_id].get('interactiveFeedback', [])
        parts, previous = {}, SCRIPT_JOBS[job_id].get('previous', '')
        target_part = SCRIPT_JOBS[job_id].get('targetPart')
        requested = [target_part] if target_part else [1, 2, 3]
        for key in ('minWords', 'maxWords'):
            s[key] = SCRIPT_JOBS[job_id].get(key, s[key])
        update(status='running', stage='part', message=f'Пишем часть {requested[0]}', progress={'completed': 0, 'total': len(requested)})
        for part in requested:
            if target_part and part != target_part:
                continue
            feedback = ''
            for attempt in range(1, 4):
                prompt = build_script_part_prompt(s, topic, part, previous)
                details = SCRIPT_JOBS[job_id].get('details', '')
                if details:
                    prompt += '\n\n' + prompts.render('scriptDetailsPrompt', s, details=details)
                if feedback:
                    prompt += '\n' + prompts.render('scriptRetryPrompt', s, errors=feedback)
                update(part=part, attempt=attempt, prompt=prompt,
                       message=f'Пишем часть {part} · попытка {attempt}/3')
                started = time.monotonic()
                text = call_terra([{'role': 'user', 'content': prompt}],
                                  temperature=s['temperature'],
                                  max_tokens=max(int(s['maxTokensScript']), 2500), model=s['chatModel'])
                candidate = text.strip()
                errors = validate_script_part(candidate, part, int(s['minWords']), int(s['maxWords']))
                if (profile or {}).get('category') == 'interactive':
                    errors += content_profiles.validate_interactive(candidate)
                print(f'[{now()}] script job={job_id} part={part} attempt={attempt} '
                      f'seconds={time.monotonic()-started:.1f} words={len(candidate.split())} valid={not errors}', flush=True)
                if not errors:
                    break
                feedback = '; '.join(errors)
            else:
                raise ValueError('Проверка сценария: ' + feedback)
            parts[part] = candidate
            previous = (previous + '\n' + candidate)[-3500:]
            update(parts=parts, completedPart=part, progress={'completed': len(parts), 'total': len(requested)},
                   message=f'Часть {part} готова.')
        errors = [] if target_part else validate_script(parts, int(s['minWords']), int(s['maxWords']))
        if errors:
            raise ValueError('Проверка сценария: ' + '; '.join(errors))
        created = {num: add_revision(sid, num, body, 'ai') for num, body in parts.items()}
        store.x("UPDATE stories SET updated_at=?, status=? WHERE id=?", (now(), 'scripted', sid))
        update(status='done', stage='done', message='Продолжение готово.' if target_part else 'Сценарий на 3 части готов.', result={'parts': created})
    except Exception as error:
        update(status='error', stage='error', message=str(error)[:1000])


ANIMATION_JOBS = {}
ANIMATION_JOB_LOCK = threading.RLock()
ANIMATION_WORKERS = set()


def persist_job(job):
    store.x('INSERT OR REPLACE INTO animation_jobs(id,payload) VALUES (?,?)', (job['id'], json.dumps(job, ensure_ascii=False)))


# Поля задачи анимации, которые нужны списку и индикатору прогресса. Диалог с моделью, промпты,
# код сцен и собранный HTML весят мегабайты: они отдаются только по запросу одной задачи.
JOB_SUMMARY_FIELDS = ('id', 'storyId', 'part', 'status', 'stage', 'message', 'startedAt', 'updatedAt', 'pipeline', 'progress',
                      'steps', 'result', 'importWarning', 'imported', 'motionStyle', 'detailLevel', 'generationModel', 'model',
                      'currentStep', 'failedStage', 'resumedFrom', 'review')
JOB_DETAIL_SKIP = ('draftHtml', 'sceneCodes', 'sceneReviews', 'input', 'speechSnapshot', 'cues', 'pendingScenes', 'pendingScene')


def job_summary(job: dict) -> dict:
    out = {key: job[key] for key in JOB_SUMMARY_FIELDS if key in job}
    out.update(motion.job_options(job))
    out['sceneCount'] = len((job.get('plan') or {}).get('scenes') or [])
    out['scenesDone'] = len(job.get('sceneResults') or {})
    return out


def job_details(job: dict) -> dict:
    out = {key: value for key, value in job.items() if key not in JOB_DETAIL_SKIP}
    out['sceneResults'] = {key: {'review': (value or {}).get('review')} for key, value in (job.get('sceneResults') or {}).items()}
    return out


def story_settings(sid: int) -> dict:
    row = story_row(sid)
    try:
        return json.loads(row['settings_json']) if row else {}
    except json.JSONDecodeError:
        return {}


def save_story_settings(sid: int, patch) -> dict:
    """Изменить настройки истории под блокировкой: patch — словарь или функция от текущих настроек."""
    with store.lock:
        settings = story_settings(sid)
        if callable(patch):
            patch(settings)
        else:
            settings.update(patch)
        store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
        return settings


def restore_jobs():
    restored_scripts, restored_animations = {}, {}
    for row in store.q('SELECT id,payload FROM animation_jobs'):
        job = json.loads(row['payload'])
        if row['id'].startswith('script:'):
            job_id = row['id'][len('script:'):]
            if not job_id:
                continue
            job['id'] = job_id
            if job['status'] in ('queued', 'running'):
                job.update(status='error', stage='interrupted', message='Сервер был перезапущен. Повторите генерацию.')
                persist_script_job(job)
            restored_scripts[job_id] = job
            continue
        job_id = row['id']
        job['id'] = job_id
        if job['status'] in ('queued', 'running'):
            job.update(status='error', stage='interrupted', message='Сервер был перезапущен. Повторите генерацию.')
            persist_job(job)
        restored_animations[job_id] = job
    with SCRIPT_JOB_LOCK:
        SCRIPT_JOBS.update(restored_scripts)
    with ANIMATION_JOB_LOCK:
        ANIMATION_JOBS.update(restored_animations)


def generate_animation(sid, part, style, extra, job_id):
    with ANIMATION_JOB_LOCK:
        if job_id in ANIMATION_WORKERS:
            return
        ANIMATION_WORKERS.add(job_id)
    try:
        return scene_pipeline.run(sys.modules[__name__], sid, part, style, extra, job_id)
    finally:
        with ANIMATION_JOB_LOCK:
            ANIMATION_WORKERS.discard(job_id)


def build_ideas_prompt(s: dict) -> str:
    n = int(s["ideaCount"])
    if s.get('contentProfile'):
        return prompts.render('ideasProfilePrompt', s, profile=content_profiles.prompt(s['contentProfile']), count=n)
    return (
        prompts.render('ideasPrompt', s, count=n, genre=s["genre"], episodes=s["episodes"], duration=s["partDurationSec"]).strip()
        + "\n\n" + prompts.render('ideasFormatPrompt', s, count=n).strip()
    )


def build_script_part_prompt(s: dict, topic: str, part: int, previous: str = '') -> str:
    """Short per-part request: avoids making the provider plan three long parts at once."""
    previous_context = previous[-3500:] if previous else '(это первая часть)'
    ending = 'Титры: Конец' if part == 3 else f'Титры: Часть {part + 1} — короткая интрига'
    interactive = (s.get('contentProfile') or {}).get('category') == 'interactive'
    feedback = s.get('interactiveFeedback') or []
    values = {'part': part, 'topic': topic, 'min_words': s["minWords"], 'max_words': s["maxWords"],
              'previous': previous_context, 'ending': ending}
    if s.get('contentProfile'):
        answers = '\n'.join('- ' + str(x.get('text', ''))[:2000] for x in feedback[-10:])
        goal = ('scriptInteractiveGoal' if interactive else 'scriptProfileGoal1' if part == 1
                else 'scriptProfileGoal3' if part == 3 else 'scriptProfileGoal2')
        return prompts.render(
            'scriptProfilePartPrompt', s, profile=content_profiles.prompt(s['contentProfile']),
            part_goal=prompts.text(goal, s),
            interactive=('\n' + prompts.text('scriptInteractiveQuestion', s)) if interactive else '',
            viewer_answers=('\n' + prompts.render('scriptViewerAnswersPrompt', s, answers=answers))
            if interactive and feedback else '',
            **values)
    goal = 'scriptPartGoal1' if part == 1 else 'scriptPartGoal2' if part == 2 else 'scriptPartGoal3'
    return prompts.render('scriptPartPrompt', s, part_goal=prompts.text(goal, s), **values)


def validate_script_part(text: str, part: int, minimum: int, maximum: int) -> list[str]:
    errors = []
    words = len(text.split())
    if not minimum <= words <= maximum:
        errors.append(f'Часть {part}: {words} слов, нужно {minimum}–{maximum}')
    ending = 'Титры: Конец' if part == 3 else f'Титры: Часть {part + 1} — короткая интрига'
    if not re.search(r'^\s*' + re.escape(ending) + r'\s*$', text, re.M | re.I):
        errors.append(f'Часть {part}: последняя строка должна быть «{ending}»')
    return errors


def build_voice_director_prompt(s: dict, script: str, voices: list[sqlite3.Row], cues: list[str]) -> str:
    numbered = "\n".join(f"{i}. {c}" for i, c in enumerate(cues, 1))
    vlist = "\n".join(
        f'  {v["id"]} — {v["name"]} ({v["role"]}, {v["gender"]})' for v in voices
    )
    return (
        prompts.render('voiceDirectorPrompt', s, voices=vlist)
        + "\n\n" + prompts.render('voiceDirectorDataPrompt', s, voices=vlist, cues=numbered)
    )


def plain_stress(text: str) -> str:
    """«прЫгал кАк» → «прыгал как»: ударения прописными нужны голосу, но не переводчику и не субтитрам."""
    return re.sub(r'\b[А-Яа-яЁё]+\b', lambda m: m[0][0] + m[0][1:].lower() if any(ch.islower() for ch in m[0]) else m[0], text)


def parse_translation(txt: str, count: int) -> list[str]:
    match = re.search(r"\[[\s\S]*\]", txt or '')
    if not match:
        raise UpstreamError(502, 'Модель не вернула перевод реплик. Повторите перевод.')
    try:
        items = json.loads(match.group(0))
    except json.JSONDecodeError as error:
        raise UpstreamError(502, f'Перевод реплик не разобран: {error}. Повторите перевод.') from error
    out: list[str | None] = [None] * count
    for index, item in enumerate(items if isinstance(items, list) else []):
        if isinstance(item, str) and len(items) == count:
            out[index] = item
        elif isinstance(item, dict) and isinstance(item.get('text'), str):
            n = item.get('n', index + 1)
            if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= count:
                out[n - 1] = item['text']
    if any(not (text or '').strip() for text in out):
        raise UpstreamError(502, 'Модель перевела не все реплики. Повторите перевод.')
    return [re.sub(r'\s+', ' ', text).strip() for text in out]


def translate_cues(texts: list[str], *, title: str = '', model: str = '', settings: dict | None = None) -> list[str]:
    """Перевод реплик с русского на английский для озвучки и субтитров: одна реплика — один перевод."""
    s = settings or get_settings()
    out: list[str] = []
    for start in range(0, len(texts), 40):
        chunk = texts[start:start + 40]
        payload = json.dumps([{'n': i, 'text': plain_stress(t)} for i, t in enumerate(chunk, 1)], ensure_ascii=False)
        txt = call_terra([{"role": "user", "content": prompts.render('translateCuesPrompt', s, title=title, cues=payload)}],
                         temperature=0.3, max_tokens=8000, model=model or s['chatModel'])
        out.extend(parse_translation(txt, len(chunk)))
    return out


def auto_assign_voices(script: str, voices: list[sqlite3.Row]) -> list[dict]:
    """Распределить реплики по голосам без участия модели."""
    if not voices:
        return []
    narrators = [v for v in voices if v["role"] == "диктор"] or voices[:1]
    heroes = [v for v in voices if v["role"] == "герой"] or voices
    others = [v for v in voices if v["role"] == "второй"] or voices

    cues = split_cues(script)
    if not cues:
        return []

    hero_i = 0
    out: list[dict] = []
    for cue in cues:
        if cue_is_speech(cue):
            # прямая речь: чередуем героя и «второго», чтобы герой не звучал монотонно
            pool = [heroes[hero_i % len(heroes)], others[hero_i % len(others)]]
            voice = pool[hero_i % len(pool)]
            hero_i += 1
        else:
            voice = narrators[len(out) % len(narrators)]
        out.append({"cue": len(out) + 1, "voice": voice["id"]})
    return out


# --------------------------------------------------------------------------- #
# HTTP-роуты
# --------------------------------------------------------------------------- #
# Шаг 10 «Публикация»: обработчики publish_* вызываются только для этих путей
PUBLISH_PATH = re.compile(r"^/api/(?:publish/|stories/\d+/publish(?:/|$))")


class Handler(BaseHTTPRequestHandler):
    server_version = "StoryPipeline/1.0"

    def log_message(self, fmt, *args):
        message = re.sub(r'/captcha/[a-f0-9]{64}', '/captcha/[private]', fmt % args)
        print(f"[{self.log_date_time_string()}] {message}")

    # --- утилиты ответов ---------------------------------------------------- #
    def json_out(self, code: int, payload, ctype="application/json; charset=utf-8", cookies=()):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if not isinstance(payload, bytes) else payload
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if ctype.startswith("text/html") and urlparse(self.path).path.startswith("/api/"):
            self.send_header("Content-Security-Policy", "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; media-src data: blob:; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if urlparse(self.path).path.startswith('/captcha/'):
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; img-src data:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for c in cookies:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def ok(self, payload, cookies=()):
        self.json_out(200, payload, cookies=cookies)

    def fail(self, code: int, message: str):
        self.json_out(code, {"error": message})

    def body_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    def raw_body(self, limit=500 * 1024 * 1024) -> bytes:
        n = int(self.headers.get('Content-Length') or 0)
        if n <= 0 or n > limit:
            raise ValueError('Некорректный размер файла экспорта')
        return self.rfile.read(n)

    # --- авторизация -------------------------------------------------------- #
    @property
    def authed(self) -> bool:
        return auth.check_token(auth.read_cookie(self.headers.get("Cookie")))

    def is_https(self) -> bool:
        """За TLS-прокси (nginx/Caddy) — по заголовку; напрямую сервер работает по http."""
        return self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() == "https"

    def denied(self, path: str):
        """API-пути получают 401, страницы — редирект на /login."""
        if path.startswith("/api/"):
            return self.json_out(401, {"error": "Требуется вход"})
        self.send_response(302)
        # Глубокая ссылка (/p/3/voice?part=2) переживает вход: login.html вернёт на неё.
        back = urlparse(self.path)
        target = "/login"
        if self.APP_ROUTE.fullmatch(back.path):
            target += "?next=" + quote(back.path + (f"?{back.query}" if back.query else ""), safe="")
        self.send_header("Location", target)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # --- маршрутизация ------------------------------------------------------ #
    # Статика страницы входа должна быть доступна до авторизации.
    PUBLIC_PATHS = ("/login", "/styles.css", "/favicon.ico", "/api/login", "/api/logout")
    # Адреса страниц приложения (History API): все отдают index.html, роутинг — в браузере.
    APP_ROUTE = re.compile(r"/(?:projects|settings(?:/[a-z-]+)?|p/\d+(?:/[a-z-]+)?)/?")
    # /api/agent/* работают по ключу компьютера, кроме этих двух — их вызывает страница приложения.
    AGENT_SESSION_PATHS = ("/api/agent/status", "/api/agent/token")

    def agent_allowed(self, session_ok=False) -> bool:
        return agent_hub.check(self.headers.get("Authorization")) or (session_ok and self.authed)

    def agent_origin(self) -> str:
        """Адрес сервера для agent.json: из ?server= (его подставляет страница), иначе из заголовка Host."""
        given = parse_qs(urlparse(self.path).query).get("server", [""])[0].strip().rstrip("/")
        if re.fullmatch(r"https?://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?", given):
            return given
        return f"{'https' if self.is_https() else 'http'}://{self.headers.get('Host') or 'localhost:8760'}"

    def agent_get(self, path: str):
        if path == "/api/agent/package":
            if not self.agent_allowed(session_ok=True):
                return self.fail(401, "Нужен ключ компьютера")
            body = agent_hub.package(self.agent_origin())
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="story-studio-agent.zip"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        if not self.agent_allowed():
            return self.fail(401, "Нужен ключ компьютера")
        clip = re.fullmatch(r"/api/agent/publish/([a-f0-9]{24})/(youtube2?|tiktok2?)/video", path)
        if clip:
            agent_hub.touch()
            try:
                source = publish.agent_video(clip[1], clip[2])
            except (FileNotFoundError, OSError, ValueError):
                return self.fail(404, "Ролик для публикации не найден")
            return self.send_publish_file(source, "video/mp4")
        bundle = re.fullmatch(r"/api/agent/jobs/([a-f0-9]{24})/bundle", path)
        if bundle:
            try:
                return self.json_out(200, agent_hub.bundle(bundle[1]), "application/zip")
            except FileNotFoundError:
                return self.fail(404, "Задание не найдено")
            except LookupError as error:
                return self.fail(409, str(error))
        return self.fail(404, "Неизвестный маршрут")

    def agent_publish_post(self, path: str):
        """Отчёты агента о входе/проверке сессии и о публикации через браузер на ПК."""
        agent_hub.touch()
        data = self.body_json()
        command = re.fullmatch(r"/api/agent/publish/command/([a-f0-9]{16})", path)
        try:
            if command:
                return self.ok(publish.command_report(command[1], data))
            action = re.fullmatch(r"/api/agent/publish/([a-f0-9]{24})/(youtube2?|tiktok2?)/(progress|done|fail)", path)
            if not action:
                return self.fail(404, "Неизвестный маршрут")
            jid, platform, name = action.groups()
            if name == "progress":
                return self.ok(publish.agent_progress(jid, platform, data))
            if name == "done":
                return self.ok(publish.agent_done(jid, platform, data))
            return self.ok(publish.agent_fail(jid, platform, data))
        except (FileNotFoundError, ValueError):
            return self.fail(404, "Публикация или команда уже не актуальна")

    def send_publish_file(self, source, ctype: str):
        size = source.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        with source.open("rb") as handle:
            shutil.copyfileobj(handle, self.wfile, 1024 * 1024)

    def agent_post(self, path: str):
        if not self.agent_allowed():
            return self.fail(401, "Нужен ключ компьютера")
        heat = re.fullmatch(r"/api/agent/warmup/([a-f0-9]{24})/(progress|done|fail)", path)
        if heat:
            # Отчёты агента о прогреве TikTok: статистика, «пора остановиться», итог.
            agent_hub.touch()
            data = self.body_json()
            try:
                if heat[2] == 'progress':
                    return self.ok(warmup.progress(heat[1], data))
                return self.ok(warmup.finish(heat[1], data, failed=heat[2] == 'fail'))
            except FileNotFoundError:
                return self.fail(404, 'Сеанс прогрева не найден')
        if path == "/api/agent/heartbeat":
            data = self.body_json()
            reply = agent_hub.heartbeat(data)
            features = data.get("features") if isinstance(data.get("features"), list) else []
            # Свободный агент актуальной версии берёт команду входа/проверки или публикацию.
            if (reply.get("ok") and not reply.get("job") and not data.get("busy") and "publish" in features
                    and data.get("version") == reply.get("agentVersion")):
                reply["publish"] = publish.claim(str(data.get("name") or "ПК")[:80])
            return self.ok(reply)
        if path.startswith("/api/agent/publish/"):
            return self.agent_publish_post(path)
        action = re.fullmatch(r"/api/agent/jobs/([a-f0-9]{24})/(progress|done|result|fail)", path)
        if not action:
            return self.fail(404, "Неизвестный маршрут")
        jid, name = action.groups()
        try:
            if name == "progress":
                return self.ok(agent_hub.progress(jid, self.body_json()))
            if name == "fail":
                return self.ok(agent_hub.fail(jid, self.body_json()))
            if name == "done":
                # Готовый MP4 остаётся на ПК: агент присылает только путь и размер.
                return self.ok(agent_hub.complete(jid, self.body_json()))
            # Старый агент до самообновления: поток читается и отбрасывается, на диск не пишется.
            return self.ok(agent_hub.receive(jid, int(self.headers.get("Content-Length") or 0), self.rfile))
        except FileNotFoundError:
            return self.fail(404, "Задание не найдено")
        except LookupError as error:
            return self.fail(409, str(error))
        except (ValueError, RuntimeError, subprocess.SubprocessError) as error:
            return self.fail(422, "Видео с компьютера не прошло проверку: " + str(error)[:800])

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if not auth.get_password():
                return self.fail(503, "Пароль MYPWD не задан на сервере")
            if path == "/login":
                return self.static("login.html")
            if path.startswith('/captcha/'):
                return self.captcha_route(path)
            if path.startswith("/api/agent/") and path not in self.AGENT_SESSION_PATHS:
                return self.agent_get(path)
            if not self.authed and path not in self.PUBLIC_PATHS:
                return self.denied(path)
            if path.startswith("/api/"):
                return self.api_get(path)
            return self.static(path)
        except Exception as e:  # noqa: BLE001
            self.fail(500, f"{type(e).__name__}: {e}")

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if not auth.get_password():
                return self.fail(503, "Пароль MYPWD не задан на сервере")
            if path.startswith('/captcha/'):
                return self.captcha_route(path)
            if path.startswith("/api/agent/") and path not in self.AGENT_SESSION_PATHS:
                return self.agent_post(path)
            if not self.authed and path not in self.PUBLIC_PATHS:
                return self.denied(path)
            return self.api_post(path)
        except UpstreamError as e:
            # 401 провайдера (нет или неверный ключ) — не выход из приложения: браузер на 401 уводит на страницу входа.
            self.fail(400 if e.status == 401 else e.status, e.message)
        except Exception as e:  # noqa: BLE001
            self.fail(500, f"{type(e).__name__}: {e}")

    def do_DELETE(self):
        path = urlparse(self.path).path
        try:
            if not auth.get_password():
                return self.fail(503, "Пароль MYPWD не задан на сервере")
            if not self.authed:
                return self.denied(path)
            m = re.fullmatch(r"/api/voices/([A-Za-z0-9_-]+)", path)
            if m:
                store.x("DELETE FROM voices WHERE id=?", (m.group(1),))
                return self.ok({"ok": True})
            return self.fail(404, "Неизвестный маршрут")
        except Exception as e:  # noqa: BLE001
            self.fail(500, f"{type(e).__name__}: {e}")

    def do_PUT(self):
        return self.do_POST()

    def captcha_route(self, path):
        match = captcha_service.ROUTE.fullmatch(path)
        if not match:
            return self.fail(404, 'Страница проверки не найдена')
        suffix = match[2] or ''
        method = 'GET' if self.command == 'HEAD' else self.command
        if (method == 'GET' and suffix not in ('', '/', '/state')) or (method == 'POST' and suffix not in ('/input', '/refresh')) or method not in ('GET', 'POST'):
            return self.fail(405, 'Метод не поддерживается')
        body = None
        if method == 'POST':
            if not self.headers.get('Origin') or not self.headers.get('Content-Type', '').startswith('application/json'):
                return self.fail(403, 'Запрос запрещён')
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                return self.fail(400, 'Неверный размер запроса')
            if not 0 <= length <= 4096:
                return self.fail(413, 'Запрос слишком большой')
            body = self.rfile.read(length)
        query = urlparse(self.path).query
        if query and suffix == '/state':
            version = parse_qs(query).get('version', [''])[0]
            if re.fullmatch(r'[a-f0-9]{64}', version):
                suffix += '?version=' + version
        code, ctype, result = captcha_service.proxy(match[1], suffix, method, body, self.headers.get('Origin'))
        return self.json_out(code, result, ctype)

    # --- статика ------------------------------------------------------------ #
    def static(self, path: str):
        rel = "index.html" if path in ("/", "") or self.APP_ROUTE.fullmatch(path) else path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            return self.fail(404, "Не найдено")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        self.json_out(200, target.read_bytes(), ctype)

    # --- GET API ------------------------------------------------------------ #
    def export_file(self, target, ctype='video/mp4', cache=None, filename=None):
        """Отдаёт файл (с поддержкой Range). True — файл целиком передан одним ответом без Range."""
        size = target.stat().st_size
        start, end = 0, size - 1
        partial = self.headers.get('Range')
        if partial:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', partial)
            if not match or not any(match.groups()):
                return self.fail(416, 'Некорректный диапазон файла')
            if match[1]:
                start = int(match[1])
                end = min(end, int(match[2])) if match[2] else end
            else:
                start = max(0, size - int(match[2]))
            if start > end or start >= size:
                return self.fail(416, 'Диапазон вне файла')
        self.send_response(206 if partial else 200)
        self.send_header('Content-Type', ctype)
        self.send_header('Accept-Ranges', 'bytes')
        if cache:
            self.send_header('Cache-Control', cache)
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.send_header('Content-Length', str(end - start + 1))
        if partial:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        if self.command == 'HEAD':
            return False
        try:
            with target.open('rb') as file:
                file.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = file.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return False
        return not partial and not remaining

    # --- браузер на сервере и на ПК: зависимости -------------------------------- #
    @staticmethod
    def safe_ensure():
        try:
            browser_runtime.ensure(force=True, want_chrome=True)
        except browser_runtime.DependencyMissing:
            pass

    def runtime_state(self) -> dict:
        agent = agent_hub.status()
        return {'server': {**browser_runtime.summary(), 'ffmpeg': bool(shutil.which('ffmpeg') and shutil.which('ffprobe')),
                           'runner': server_browser.status()},
                'pc': {'online': agent['online'], 'name': (agent.get('info') or {}).get('name') or '',
                       'deps': (agent.get('info') or {}).get('deps')}}

    # --- публикация (шаг 10, необязательный) -------------------------------- #
    def publish_agent_state(self) -> dict:
        state = agent_hub.status()
        return {"online": state["online"], "name": (state.get("info") or {}).get("name") or "",
                "supportsPublish": state.get("supportsPublish")}

    def publish_get(self, path: str) -> bool:
        query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        if path == "/api/publish/status":
            self.ok(publish.status(self.publish_agent_state()))
            return True
        shot = re.fullmatch(r"/api/stories/(\d+)/publish/([a-f0-9]{24})/(youtube2?|tiktok2?)/screenshot", path)
        if shot:
            try:
                self.send_publish_file(publish.screenshot_path(int(shot[1]), shot[2], shot[3]), "image/jpeg")
            except (FileNotFoundError, OSError, ValueError):
                self.fail(404, "Снимок не найден")
            return True
        jobs = re.fullmatch(r"/api/stories/(\d+)/publish", path)
        if jobs:
            sid = int(jobs[1])
            if not story_row(sid):
                self.fail(404, "История не найдена")
                return True
            part = int(query["part"]) if (query.get("part") or "").isdigit() else None
            self.ok({"jobs": publish.list_jobs(sid, part), "shortsMaxSeconds": publish.SHORTS_MAX})
            return True
        job = re.fullmatch(r"/api/stories/(\d+)/publish/([a-f0-9]{24})", path)
        if job:
            try:
                found = publish.read_job(job[2])
            except (OSError, ValueError):
                found = None
            if not found or found["storyId"] != int(job[1]):
                self.fail(404, "Публикация не найдена")
            else:
                self.ok(found)
            return True
        return False

    def publish_upload(self, path: str) -> bool:
        """MP4 с компьютера (сборка «Мой ПК» или уже скачанный ролик): пишется на диск потоком."""
        upload = re.fullmatch(r"/api/stories/(\d+)/publish/upload", path)
        if not upload:
            return False
        sid = int(upload[1])
        query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        if not story_row(sid):
            self.fail(404, "История не найдена")
            return True
        part = int(query["part"]) if (query.get("part") or "").isdigit() else 1
        try:
            meta = publish.receive_upload(sid, part, query.get("name") or "video.mp4",
                                          int(self.headers.get("Content-Length") or 0), self.rfile)
            self.ok(meta)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            self.fail(400, "Не удалось загрузить видео: " + str(error)[:500])
        return True

    def publish_post(self, path: str, data: dict) -> bool:
        command = re.fullmatch(r"/api/publish/(youtube2?|tiktok2?)/(login|check|logout|transfer)", path)
        if command:
            # where: «pc» — браузер на ПК (агент), «server» — браузер сервера (сессия перенесена с ПК).
            where = data.get("where") if data.get("where") in publish.WHERE else "pc"
            agent = self.publish_agent_state()
            if where == "pc" and not agent["online"]:
                self.fail(409, "Компьютер не в сети: запустите агента («Настройки» → «Компьютер»)"
                          + (" — сессия переносится с ПК на сервер один раз" if command[2] == "transfer" else ""))
                return True
            try:
                publish.request_command(command[1], command[2], where=where)
            except ValueError as error:
                self.fail(409, str(error))
                return True
            self.ok(publish.status(agent))
            return True
        start = re.fullmatch(r"/api/stories/(\d+)/publish", path)
        if start:
            sid = int(start[1])
            if not story_row(sid):
                self.fail(404, "История не найдена")
                return True
            try:
                self.json_out(202, publish.start(sid, data))
            except (ValueError, TypeError, publish.PublishError) as error:
                self.fail(400, str(error))
            return True
        stop = re.fullmatch(r"/api/stories/(\d+)/publish/([a-f0-9]{24})/cancel", path)
        if stop:
            try:
                self.ok(publish.cancel(int(stop[1]), stop[2]))
            except (FileNotFoundError, ValueError):
                self.fail(404, "Публикация не найдена")
            return True
        retry = re.fullmatch(r"/api/stories/(\d+)/publish/([a-f0-9]{24})/retry", path)
        if retry:
            try:
                self.ok(publish.retry(int(retry[1]), retry[2]))
            except FileNotFoundError:
                self.fail(404, "Публикация не найдена")
            except ValueError as error:
                self.fail(409, str(error))
            return True
        return False

    def api_get(self, path: str):
        if PUBLISH_PATH.match(path) and self.publish_get(path):
            return
        if path == '/api/warmup':
            return self.ok(warmup.status(self.publish_agent_state()))
        if path == '/api/runtime':
            return self.ok(self.runtime_state())
        export_job = re.fullmatch(r'/api/stories/(\d+)/exports/([a-f0-9]{24})', path)
        if export_job:
            try:
                job = agent_hub.expire(video_export.read(export_job[2]))
            except FileNotFoundError:
                return self.fail(404, 'Экспорт не найден')
            if job['storyId'] != int(export_job[1]):
                return self.fail(404, 'Экспорт не найден')
            return self.ok(job)
        if path == '/api/agent/status':
            return self.ok(agent_hub.status())
        audio_file = re.fullmatch(r'/api/stories/(\d+)/audio-files/(\d+)/(\d+)/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+\.(?:wav|mp3))', path)
        if audio_file:
            sid, owner, part, job_id, filename = audio_file.groups()
            target = ROOT / 'server' / 'generated_audio' / owner / part / job_id / filename
            if sid != owner or not 1 <= int(part) <= 1000 or not story_row(int(sid)) or not target.is_file():
                return self.fail(404, 'Аудиофайл не найден')
            # Every audio job/upload has its own random folder, so the file never
            # changes: the browser may cache it instead of re-downloading ~35 MB WAV.
            ctype = 'audio/mpeg' if filename.endswith('.mp3') else 'audio/wav'
            return self.export_file(target, ctype, 'private, max-age=31536000, immutable')
        export_file = re.fullmatch(r'/api/exports/([a-f0-9]{24})\.mp4', path)
        if export_file:
            # MP4 серверной сборки временный: после полного скачивания он удаляется с сервера.
            jid = export_file[1]
            try:
                job = video_export.read(jid)
            except (OSError, ValueError):
                job = None
            target = video_export.result_path(jid)
            if not job or not job.get('url') or not target.is_file():
                return self.fail(410, 'Видео уже скачано и удалено с сервера. Соберите его заново.')
            if self.export_file(target, 'video/mp4', 'no-store', job.get('filename') or f'{jid}.mp4'):
                video_export.downloaded(jid)
            return
        audio_job = re.fullmatch(r'/api/stories/(\d+)/audio-jobs/([a-f0-9]+)', path)
        if audio_job:
            job = audio_ai.JOBS.get(audio_job[2])
            if not job or job['storyId'] != int(audio_job[1]):
                return self.fail(404, 'Задача аудио не найдена; после перезапуска повторите генерацию')
            return self.ok(dict(job))
        if '/studio' in path:
            return studio.get_route(sys.modules[__name__], self, path)
        if path == '/api/motion/styles':
            return self.ok({'styles': motion.catalog(), 'details': motion.details(), 'depths': motion.depths(),
                            'defaultStyle': motion.DEFAULT_STYLE, 'defaultDetail': motion.DEFAULT_DETAIL, 'version': motion.ENGINE_VERSION})
        if path == '/api/prompts':
            return self.ok(prompts.meta())
        if path == '/api/prompts/defaults':
            return self.ok(prompts.defaults())
        if path == '/api/models':
            s = get_settings()
            if not s['clodexApiKey']:
                return self.fail(400, 'Сначала задайте CLODEX API ключ в настройках')
            req = urllib.request.Request(f'{CLODEX_BASE}/models', headers={**HTTP_HEADERS, 'Authorization': 'Bearer ' + s['clodexApiKey']})
            try:
                with urllib.request.urlopen(req, timeout=30) as response:
                    payload = json.load(response)
                rows = payload.get('data', []) if isinstance(payload, dict) else payload
                ids = sorted({'claude-sonnet-5-5', 'claude-opus-5-5'} | {r['id'] for r in rows if isinstance(r, dict) and isinstance(r.get('id'), str)})
                return self.ok({'models': ids, 'current': [s['chatModel'], s['animModel']]})
            except urllib.error.HTTPError as e:
                detail = provider_error_text(e.read().decode('utf-8', 'replace'))
                print(f'[{now()}] CLODEX /models: HTTP {e.code} {detail}', flush=True)
                return self.fail(502, f'CLODEX не отдал список моделей: HTTP {e.code}. {detail}'.strip())
            except Exception as e:
                print(f'[{now()}] CLODEX /models: {type(e).__name__}: {e}', flush=True)
                return self.fail(502, f'Не удалось связаться с CLODEX: {type(e).__name__}: {e}')
        m = re.fullmatch(r"/api/stories/(\d+)/anim/jobs", path)
        if m:
            with ANIMATION_JOB_LOCK:
                jobs = [job_summary(j) for j in ANIMATION_JOBS.values() if j["storyId"] == int(m.group(1))]
            return self.ok(jobs)
        m = re.fullmatch(r"/api/stories/(\d+)/anim/jobs/([a-f0-9]+)", path)
        if m:
            with ANIMATION_JOB_LOCK:
                job = ANIMATION_JOBS.get(m.group(2))
                if not job or job.get('storyId') != int(m.group(1)):
                    return self.fail(404, 'Задача не найдена')
                return self.ok(job_details(job))
        m = re.fullmatch(r"/api/stories/(\d+)/anim/jobs/([a-f0-9]+)/preview", path)
        if m:
            with ANIMATION_JOB_LOCK:
                job = ANIMATION_JOBS.get(m.group(2))
                if not job or job.get('storyId') != int(m.group(1)):
                    return self.fail(404, 'Задача не найдена')
                plan, results, cues = job.get('plan'), job.get('sceneResults', {}), job.get('cues', [])
                if not plan or not results:
                    return self.fail(409, 'Готовых сцен для предпросмотра пока нет')
                html = scene_pipeline.assemble_preview(plan, results, cues, job['input']['duration'], job)
            return self.json_out(200, html.encode('utf-8'), 'text/html; charset=utf-8')
        m = re.fullmatch(r"/api/stories/(\d+)/script/jobs", path)
        if m:
            with SCRIPT_JOB_LOCK:
                jobs = [dict(j) for j in SCRIPT_JOBS.values() if j.get('storyId') == int(m.group(1))]
            return self.ok({'jobs': jobs})
        if path == "/api/health":
            return self.ok({"ok": True, "time": now()})
        if path == "/api/session":
            return self.ok({"authed": self.authed})
        if path == "/api/settings":
            s = get_settings()
            # ключи никогда не уходят в браузер — только признак наличия
            s["clodexKeySet"] = bool(s.get("clodexApiKey"))
            s["fishKeySet"] = bool(s.get("fishApiKey"))
            s["freesoundKeySet"] = bool(s.get("freesoundApiKey"))
            s["telegramTokenSet"] = bool(s.get("telegramBotToken"))
            for secret in SECRET_SETTINGS:
                s.pop(secret, None)
            s["fishModels"] = FISH_MODELS
            return self.ok(s)
        if path == "/api/voices":
            rows = store.q("SELECT * FROM voices ORDER BY pos, name")
            lang = parse_qs(urlparse(self.path).query).get('lang', [''])[0]
            return self.ok([dict(r) for r in rows if not lang or r['lang'] == lang])

        if path == "/api/stories":
            rows = store.q("SELECT id,title,status,settings_json,created_at,updated_at FROM stories ORDER BY updated_at DESC")
            videos: dict = {}
            for job in agent_hub.jobs():
                # Видео готово, даже если MP4 уже скачан с сервера или хранится только на ПК.
                if job.get('status') == 'done':
                    videos.setdefault(job.get('storyId'), set()).add(job.get('part') or 0)
            out = []
            for r in rows:
                try:
                    story_settings = json.loads(r["settings_json"] or "{}")
                except json.JSONDecodeError:
                    story_settings = {}
                final = latest_final(r["id"], 1)
                anim = store.one(
                    "SELECT id FROM animations WHERE story_id=? AND is_final=1 ORDER BY version DESC LIMIT 1",
                    (r["id"],),
                )
                out.append(
                    {
                        "id": r["id"],
                        "title": r["title"],
                        "status": r["status"],
                        "createdAt": r["created_at"],
                        "updatedAt": r["updated_at"],
                        "hasScript": bool(store.one('SELECT id FROM revisions WHERE story_id=?', (r['id'],))),
                        "hasAnimation": bool(store.one('SELECT id FROM animations WHERE story_id=?', (r['id'],))),
                        "scriptParts": [p['part'] for p in store.q('SELECT DISTINCT part FROM revisions WHERE story_id=? ORDER BY part', (r['id'],))],
                        "animationParts": [p['part'] for p in store.q('SELECT DISTINCT part FROM animations WHERE story_id=? ORDER BY part', (r['id'],))],
                        "hasVoice": bool(store.one('SELECT id FROM voicetracks WHERE story_id=? AND ok=1', (r['id'],))),
                        "words": len(final["body"].split()) if final else 0,
                        "finalParts": [p['part'] for p in store.q('SELECT DISTINCT part FROM revisions WHERE story_id=? AND is_final=1 ORDER BY part', (r['id'],))],
                        "voiceParts": sorted({p['part'] for p in store.q('SELECT DISTINCT part FROM voicetracks WHERE story_id=? AND ok=1', (r['id'],))}
                                             | {int(k) for k, d in (story_settings.get('speechDrafts') or {}).items() if str(k).isdigit() and isinstance(d, dict) and d.get('tracks')}),
                        "videoParts": sorted(videos.get(r['id'], set())),
                        "hasStyle": bool(story_settings.get('visualStyle')),
                        "hasIdea": bool(store.one('SELECT id FROM ideas WHERE story_id=? AND chosen=1', (r['id'],))),
                        "workflowMode": story_settings.get('workflowMode', 'animation-first'),
                    }
                )
            return self.ok(out)
        m = re.fullmatch(r"/api/stories/(\d+)", path)
        if m:
            row = story_row(int(m.group(1)))
            if not row:
                return self.fail(404, "История не найдена")
            return self.ok(story_payload(row))
        m = re.fullmatch(r"/api/stories/(\d+)/animations/(\d+)", path)
        if m:
            r = store.one("SELECT html FROM animations WHERE id=? AND story_id=?", (int(m.group(2)), int(m.group(1))))
            if not r:
                return self.fail(404, "Анимация не найдена")
            return self.json_out(200, r["html"].encode("utf-8"), "text/html; charset=utf-8")

        m = re.fullmatch(r"/api/stories/(\d+)/voices/audio/(\d+)", path)
        if m:
            r = store.one("SELECT * FROM voicetracks WHERE id=?", (int(m.group(2)),))
            if not r:
                return self.fail(404, "Трек не найден")
            if r["ok"]:
                return self.json_out(200, self.tts_audio(r), "audio/mpeg")
            return self.fail(409, r["error"] or "Аудио не сгенерировано")

        return self.fail(404, "Неизвестный маршрут")

    # --- POST API ----------------------------------------------------------- #
    def api_post(self, path: str):
        s = get_settings()
        music_upload = re.fullmatch(r'/api/stories/(\d+)/music-upload/(\d+)', path)
        if music_upload:
            sid, part = map(int, music_upload.groups())
            if not story_row(sid) or not 1 <= part <= 1000:
                return self.fail(404, 'История или часть не найдена')
            folder = ROOT / 'server' / 'generated_audio' / str(sid) / str(part) / secrets.token_hex(12)
            folder.mkdir(parents=True)
            source, target = folder / 'preview.mp3', folder / 'music.wav'
            keep_preview = False
            try:
                source.write_bytes(self.raw_body(limit=50 * 1024 * 1024))
                info = video_export.probe(source)
                if not any(stream.get('codec_name') == 'mp3' for stream in info.get('streams', [])):
                    raise ValueError('Загрузите MP3-файл')
                duration = float(info['format']['duration'])
                if not 1 <= duration <= 3600:
                    raise ValueError('Музыка должна быть от 1 секунды до 1 часа')
                subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(source), '-vn', '-ar', '48000', '-ac', '2', str(target)], check=True, capture_output=True, timeout=120)
                base = f'/api/stories/{sid}/audio-files/{sid}/{part}/{folder.name}'
                # WAV is used by the video export; the browser preview loads the
                # original MP3, which is ~8 times smaller and starts much sooner.
                variant = {'id': secrets.token_hex(8), 'name': 'Загруженная музыка', 'audioUrl': f'{base}/music.wav', 'previewUrl': f'{base}/preview.mp3', 'source': 'upload', 'duration': duration}
                keep_preview = True
                return self.ok({'variant': variant})
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                return self.fail(400, 'Не удалось загрузить музыку: ' + str(error)[:500])
            finally:
                if not keep_preview:
                    source.unlink(missing_ok=True)
        publishing = bool(PUBLISH_PATH.match(path))
        if publishing and self.publish_upload(path):
            return
        data = self.body_json()
        if publishing and self.publish_post(path, data):
            return
        if path == '/api/runtime/browser':
            # «Проверить и установить»: Playwright, Chromium (и Google Chrome для прогрева) на сервере — в фоне.
            if browser_runtime.snapshot()['status'] not in ('checking', 'installing'):
                threading.Thread(target=lambda: self.safe_ensure(), daemon=True).start()
                time.sleep(0.3)
            return self.ok(self.runtime_state())
        heat = re.fullmatch(r'/api/warmup/(tiktok2?)(?:/(start|stop))?', path)
        if heat:
            # Прогрев TikTok («Настройки»): сохранить настройки аккаунта, запустить или остановить сеанс.
            try:
                if heat[2] == 'start':
                    warmup.start(heat[1])
                elif heat[2] == 'stop':
                    warmup.stop(heat[1])
                else:
                    warmup.set_config(heat[1], data.get('config'))
            except ValueError as error:
                return self.fail(400, str(error))
            return self.ok(warmup.status(self.publish_agent_state()))
        export_start = re.fullmatch(r'/api/stories/(\d+)/exports', path)
        if export_start:
            try:
                return self.json_out(202, video_export.start(sys.modules[__name__], int(export_start[1]), data))
            except (ValueError, TypeError) as error:
                return self.fail(400, str(error))
        export_action = re.fullmatch(r'/api/stories/(\d+)/exports/([a-f0-9]{24})/(cancel|resume)', path)
        if export_action:
            try:
                job = video_export.read(export_action[2])
                if job['storyId'] != int(export_action[1]):
                    return self.fail(404, 'Экспорт не найден')
                if export_action[3] == 'resume':
                    return self.ok(video_export.resume(job['id'], data.get('target')))
                if job['status'] != 'done':
                    job = video_export.update(job['id'], status='cancelled', message='Сборка отменена. Можно продолжить с места остановки.')
                return self.ok(job)
            except FileNotFoundError:
                return self.fail(404, 'Экспорт не найден')
            except ValueError as error:
                return self.fail(409, str(error))
        if path == '/api/agent/token':
            return self.ok({'token': agent_hub.token(create=True, regenerate=bool(data.get('regenerate')))})
        details_match = re.fullmatch(r'/api/stories/(\d+)/animation-details/(\d+)', path)
        if details_match:
            sid, part = map(int, details_match.groups())
            if not story_row(sid) or not 1 <= part <= 1000:
                return self.fail(404, 'История или часть не найдена')
            details = data.get('details', '')
            if not isinstance(details, str) or len(details) > 8000:
                return self.fail(400, 'Дополнение должно быть текстом до 8000 символов')
            with store.lock:
                settings = json.loads(story_row(sid)['settings_json'])
                settings.setdefault('animationDetails', {})[str(part)] = details
                store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
            return self.ok({'details': details})
        speech_match = re.fullmatch(r'/api/stories/(\d+)/speech/(workflow|languages|prepare|save|tts|split|reload|reset|sync|translate)', path)
        if speech_match:
            try:
                return voice_first.post(sys.modules[__name__], self, int(speech_match[1]), speech_match[2], data)
            except (ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
                return self.fail(400, str(error))
        speed_match = re.fullmatch(r'/api/stories/(\d+)/voice-speed', path)
        if speed_match:
            try:
                state, applied = speech_speed.change(sys.modules[__name__], int(speed_match[1]), data, voice_first.duration)
            except (ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
                return self.fail(400, str(error))
            lang = voice_first.check_lang(data.get('lang'))
            draft = state.get('speechDrafts', {}).get(lang_key(data.get('part'), lang), {}) if data.get('animationId') is None else None
            synced = None
            if draft is not None and applied:
                # Скорость озвучки части изменилась: собранные под неё ролики подстраиваются сами.
                try:
                    synced = voice_first.sync(sys.modules[__name__], int(speed_match[1]), int(data['part']), lang=lang)
                except (ValueError, TypeError, KeyError) as error:
                    synced = {'synced': [], 'errors': {}, 'outdated': [], 'error': str(error)}
            return self.ok({'applied': applied, 'voiceSpeeds': state.get('voiceSpeeds', {}), 'draft': draft,
                            'fingerprint': voice_first.fingerprint(draft) if draft is not None else None, 'sync': synced})
        translate_match = re.fullmatch(r'/api/stories/(\d+)/translate', path)
        if translate_match:
            # Перевод реплик ролика (порядок «Сначала анимация»): {cues: [{key, text}]} → {texts: {key: english}}
            sid = int(translate_match[1])
            row = story_row(sid)
            if not row:
                return self.fail(404, 'История не найдена')
            cues = data.get('cues')
            if (not isinstance(cues, list) or not 1 <= len(cues) <= 1000 or
                    any(not isinstance(c, dict) or not isinstance(c.get('key'), str) or not isinstance(c.get('text'), str)
                        or not c['text'].strip() or len(c['text']) > 12000 for c in cues)):
                return self.fail(400, 'Некорректные реплики для перевода')
            texts = translate_cues([c['text'] for c in cues], title=row['title'] or '', model=str(data.get('model') or ''), settings=s)
            return self.ok({'texts': {c['key']: text for c, text in zip(cues, texts)}})
        assignments_match = re.fullmatch(r'/api/stories/(\d+)/voice-assignments/(\d+)', path)
        if assignments_match:
            sid, aid = map(int, assignments_match.groups())
            if not store.one('SELECT id FROM animations WHERE id=? AND story_id=?', (aid, sid)):
                return self.fail(404, 'Ролик не найден')
            assignment = data.get('assign')
            texts = data.get('texts')
            speech = data.get('speech')  # транскрипции для голоса: не меняют текст реплик и субтитров
            for value in (texts, speech):
                if value is not None and (not isinstance(value, dict) or len(value) > 1000 or any(not isinstance(k,str) or not isinstance(v,str) or len(v)>12000 for k,v in value.items())):
                    return self.fail(400, 'Некорректные тексты реплик')
            try:
                lang = voice_lang(data.get('lang'))
            except ValueError as error:
                return self.fail(400, str(error))
            known = {v['id'] for v in store.q('SELECT id FROM voices WHERE lang=?', (lang,))}
            if not isinstance(assignment, dict) or len(assignment) > 1000 or any(not isinstance(k, str) or v not in known for k, v in assignment.items()):
                return self.fail(400, 'Некорректные назначения голосов')
            key = lang_key(aid, lang)  # английские реплики ролика хранятся рядом с русскими: «id:en»
            with store.lock:
                settings = json.loads(story_row(sid)['settings_json'])
                settings.setdefault('voiceAssignments', {})[key] = assignment
                if texts is not None:
                    settings.setdefault('cueTexts', {})[key] = texts
                if speech is not None:
                    clean = {k: v.strip() for k, v in speech.items() if v.strip() and v.strip() != (texts or {}).get(k, '').strip()}
                    if clean:
                        settings.setdefault('cueSpeech', {})[key] = clean
                    else:
                        settings.get('cueSpeech', {}).pop(key, None)
                store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
            return self.ok({'ok': True})
        audio_sfx = re.fullmatch(r'/api/stories/(\d+)/audio-sfx/(\d+)/(plan|export|import|render)', path)
        if audio_sfx:
            sid, part, action = int(audio_sfx[1]), int(audio_sfx[2]), audio_sfx[3]
            if not story_row(sid) or not 1 <= part <= 1000:
                return self.fail(404, 'История или часть не найдена')
            try:
                if action == 'export':
                    return self.ok(sound_fx.export(sys.modules[__name__], sid, part, data))
                return self.json_out(202, sound_fx.start(sys.modules[__name__], sid, part, action, data))
            except (ValueError, TypeError) as error:
                return self.fail(400, str(error))
        audio_generate = re.fullmatch(r'/api/stories/(\d+)/audio-generate/(\d+)', path)
        if audio_generate:
            sid, part = map(int, audio_generate.groups())
            if not story_row(sid) or not 1 <= part <= 1000:
                return self.fail(404, 'История или часть не найдена')
            try:
                return self.json_out(202, audio_ai.start(sys.modules[__name__], sid, part, data))
            except (ValueError, TypeError) as error:
                return self.fail(400, str(error))
        profile_match = re.fullmatch(r'/api/stories/(\d+)/content-profile', path)
        audio_match = re.fullmatch(r'/api/stories/(\d+)/audio-project/(\d+)', path)
        if audio_match:
            sid, part = map(int, audio_match.groups())
            if not story_row(sid) or not 1 <= part <= 1000:
                return self.fail(404, 'История или часть не найдена')
            project = data.get('project')
            if not isinstance(project, dict) or len(json.dumps(project)) > 600000:
                return self.fail(400, 'Некорректный аудиопроект')
            with store.lock:
                settings = json.loads(story_row(sid)['settings_json'])
                settings.setdefault('audioProjects', {})[str(part)] = project
                store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
            return self.ok({'ok': True})
        if profile_match:
            sid = int(profile_match[1])
            if not story_row(sid):
                return self.fail(404, 'История не найдена')
            try:
                profile = content_profiles.normalize(data.get('profile'))
            except ValueError as error:
                return self.fail(400, str(error))
            with store.lock:
                settings = json.loads(story_row(sid)['settings_json'])
                settings['contentProfile'] = profile
                store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
            return self.ok({'profile': profile})
        feedback_match = re.fullmatch(r'/api/stories/(\d+)/interactive-feedback', path)
        if feedback_match:
            sid = int(feedback_match[1])
            if not story_row(sid):
                return self.fail(404, 'История не найдена')
            text = str(data.get('text') or '').strip()
            if not text or len(text) > 2000:
                return self.fail(400, 'Комментарий должен содержать от 1 до 2000 символов')
            item = {'text': text, 'createdAt': now()}
            with store.lock:
                settings = json.loads(story_row(sid)['settings_json'])
                feedback = settings.setdefault('interactiveFeedback', [])
                feedback.append(item)
                settings['interactiveFeedback'] = feedback[-50:]
                store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
            return self.ok({'feedback': settings['interactiveFeedback']})
        scoped = re.fullmatch(r'/api/stories/(\d+)/(?:ideas/generate|script/generate|script/refine)', path)
        if scoped and story_row(int(scoped[1])):
            profile = json.loads(story_row(int(scoped[1]))['settings_json']).get('contentProfile')
            if profile:
                s = dict(s, contentProfile=profile)
                s['interactiveFeedback'] = json.loads(story_row(int(scoped[1]))['settings_json']).get('interactiveFeedback', [])
        if '/studio' in path:
            return studio.post_route(sys.modules[__name__], self, path, data)
        m = re.fullmatch(r"/api/voices/([A-Za-z0-9_-]+)", path)
        if m:
            patch = {k: str(data[k]) for k in ("name", "gender", "role", "ref") if k in data}
            if 'ref' in patch and patch['ref'] and not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', patch['ref']):
                return self.fail(400, 'Некорректный Fish Audio Voice ID')
            if 'lang' in data:
                try:
                    patch['lang'] = voice_lang(data['lang'])
                except ValueError as error:
                    return self.fail(400, str(error))
            if patch:
                sets = ", ".join(f"{k}=?" for k in patch)
                store.x(f"UPDATE voices SET {sets} WHERE id=?", (*patch.values(), m.group(1)))
            return self.ok({"ok": True})

        m = re.fullmatch(r"/api/stories/(\d+)/anim/options", path)
        if m:
            sid = int(m.group(1))
            if not story_row(sid):
                return self.fail(404, 'История не найдена')
            try:
                options = motion.resolve_options(data, story_settings(sid))
            except ValueError as error:
                return self.fail(400, str(error))
            save_story_settings(sid, {'motionStyle': options['motionStyle'], 'detailLevel': options['detailLevel']})
            return self.ok({'motionStyle': options['motionStyle'], 'detailLevel': options['detailLevel']})

        m = re.fullmatch(r"/api/stories/(\d+)/anim/(export|import)", path)
        if m:
            sid, part = int(m.group(1)), data.get('part')
            try:
                if m.group(2) == 'export':
                    return self.json_out(200, delegation.export_task(sys.modules[__name__], sid, part, data).encode('utf-8'),
                                         'text/markdown; charset=utf-8')
                return self.json_out(202, dict(delegation.import_package(sys.modules[__name__], sid, part, data)))
            except (ValueError, TypeError, KeyError) as error:
                return self.fail(400, str(error))

        m = re.fullmatch(r"/api/stories/(\d+)/anim/start", path)
        if m:
            sid, part = int(m.group(1)), int(data.get("part") or 1)
            if not story_row(sid):
                return self.fail(404, 'История не найдена')
            saved_settings = story_settings(sid)
            saved_style = saved_settings.get('visualStyle', '')
            try:
                options = motion.resolve_options(data, saved_settings)
            except ValueError as error:
                return self.fail(400, str(error))
            # Выбор стиля и уровня закрепляется за историей: его видят экспорт, импорт и следующие части.
            save_story_settings(sid, {'motionStyle': options['motionStyle'], 'detailLevel': options['detailLevel']})
            options['generationModel'] = str(data.get('model') or s['animModel'])
            options['styleNotes'] = str(data.get('styleNotes') or '').strip()[:8000]
            if voice_first.settings(sys.modules[__name__], sid).get('workflowMode') == 'voice-first':
                try:
                    options['speechSnapshot'] = voice_first.snapshot(sys.modules[__name__], sid, part)
                except ValueError as error:
                    return self.fail(400, str(error))
            try:
                options['animationReference'] = animation_references.normalize(data.get('animationReference'))
            except ValueError as error:
                return self.fail(400, str(error))
            if not 1 <= part <= 1000:
                return self.fail(400, "Выберите часть 1, 2 или 3")
            if not latest_final(sid, part):
                return self.fail(400, f"Сначала сохраните финальный сценарий Части {part} на шаге 2")
            with ANIMATION_JOB_LOCK:
                active = next((j for j in ANIMATION_JOBS.values() if j["storyId"] == sid and j["part"] == part and j["status"] in ("queued", "running")), None)
                if active:
                    return self.ok(dict(active))
                jid = secrets.token_hex(12)
                job = {"id": jid, "storyId": sid, "part": part, "status": "queued", "message": "Задача создана", "startedAt": now(), "pipeline": "scenes-v1", **options}
                ANIMATION_JOBS[jid] = job
                persist_job(job)
            threading.Thread(target=generate_animation, args=(sid, part, saved_style or str(data.get("style") or ""), str(data.get("direction") or ""), jid), daemon=True).start()
            return self.json_out(202, dict(job))

        m = re.fullmatch(r'/api/stories/(\d+)/anim/jobs/([a-f0-9]+)/resume', path)
        if m:
            sid = int(m.group(1))
            with ANIMATION_JOB_LOCK:
                job = ANIMATION_JOBS.get(m.group(2))
                if not job or job['storyId'] != sid:
                    return self.fail(404, 'Задача не найдена')
                if job.get('pipeline') != 'scenes-v1':
                    return self.fail(409, 'Старая задача не поддерживает продолжение. Создайте новую.')
                if job['id'] in ANIMATION_WORKERS:
                    if job['status'] not in ('error', 'cancelled'):
                        return self.fail(409, 'Эта задача уже выполняется')
                    if any(j['storyId'] == sid and j['part'] == job['part'] and j['status'] in ('running', 'queued') for j in ANIMATION_JOBS.values()):
                        return self.fail(409, 'Для этой части уже выполняется задача')
                    # Keep the cancelled object isolated: its in-flight workers
                    # must never see the replacement as a live job.
                    replacement = copy.deepcopy(job)
                    replacement.update(id=secrets.token_hex(12), resumedFrom=job['id'],
                                       status='queued', startedAt=now(),
                                       message='Продолжаем сохранённые шаги в новой задаче; отменённый ответ будет проигнорирован')
                    for pending in replacement.get('pendingScenes', {}).values():
                        pending['repairs'] = 0
                    if replacement.get('pendingScene'):
                        replacement['pendingScene']['repairs'] = 0
                    ANIMATION_JOBS[replacement['id']] = replacement
                    persist_job(replacement)
                    threading.Thread(target=generate_animation, args=(sid, replacement['part'], '', '', replacement['id']), daemon=True).start()
                    return self.json_out(202, dict(replacement))
                if job['status'] not in ('error', 'cancelled'):
                    return self.fail(409, 'Продолжить можно только остановленную задачу')
                if any(j['storyId'] == sid and j['part'] == job['part'] and j['status'] in ('running', 'queued') for j in ANIMATION_JOBS.values()):
                    return self.fail(409, 'Для этой части уже выполняется задача')
                job.update(status='queued', message='Продолжаем с последнего сохранённого шага')
                if job.get('pendingScene'):
                    job['pendingScene']['repairs'] = 0
                for pending in job.get('pendingScenes', {}).values():
                    pending['repairs'] = 0
                persist_job(job)
            threading.Thread(target=generate_animation, args=(sid, job['part'], '', '', job['id']), daemon=True).start()
            return self.json_out(202, dict(job))

        m = re.fullmatch(r'/api/stories/(\d+)/anim/jobs/([a-f0-9]+)/cancel', path)
        if m:
            with ANIMATION_JOB_LOCK:
                job = ANIMATION_JOBS.get(m.group(2))
                if not job or job['storyId'] != int(m.group(1)):
                    return self.fail(404, 'Задача не найдена')
                if job['status'] in ('queued', 'running'):
                    job.update(status='cancelled', stage='cancelled', message='Отменено. Ответ модели не будет сохранён. Запрос у провайдера может продолжаться.')
                    persist_job(job)
                return self.ok(dict(job))

        # ---- вход и выход
        if path == "/api/login":
            pwd = str(data.get("password") or "")
            if not auth.check_password(pwd):
                # небольшая пауза, чтобы перебор пароля не был мгновенным
                time.sleep(0.4)
                print(f"[{now()}] неудачная попытка входа с {self.client_address[0]}")
                return self.fail(401, "Неверный пароль")
            token = auth.make_token()
            print(f"[{now()}] вход с {self.client_address[0]}")
            return self.ok({"ok": True}, cookies=[auth.session_cookie(token, secure=self.is_https())])

        if path == "/api/logout":
            return self.ok({"ok": True}, cookies=[auth.clear_cookie()])

        # ---- ключи приходят только сюда и остаются в settings.json
        if path == "/api/settings":
            patch = {k: v for k, v in data.items() if k in DEFAULT_SETTINGS}
            try:
                captcha_service.validate(patch)
            except ValueError as error:
                return self.fail(400, str(error))
            # Менеджер паролей браузера может подставить пароль входа в поле ключа — такой «ключ» не сохраняем.
            for key in SECRET_SETTINGS:
                if isinstance(patch.get(key), str) and auth.check_password(patch[key].strip()):
                    patch.pop(key)
            for key, (lo, hi, label) in SCENE_LIMITS.items():
                if key in patch:
                    value = _limit_int(patch[key])
                    if value is None or not lo <= value <= hi:
                        shown = 'поле пустое' if patch[key] in ('', None) else f'сейчас {patch[key]}'
                        return self.fail(400, f'«{label}» («Настройки» → «Сервис» → «Анимация · ограничения и повторы»): '
                                              f'нужно целое число от {lo} до {hi}, {shown}')
                    patch[key] = value
            if patch.get('sceneMinCount', s['sceneMinCount']) > patch.get('sceneMaxCount', s['sceneMaxCount']):
                return self.fail(400, 'Минимум сцен не может превышать максимум')
            for key_field in SECRET_SETTINGS:
                if key_field in patch:
                    if not isinstance(patch[key_field], str) or not patch[key_field].strip():
                        patch.pop(key_field)
                    else:
                        patch[key_field] = patch[key_field].strip()
            saved = save_settings(patch)
            saved["clodexKeySet"] = bool(saved.get("clodexApiKey"))
            saved["fishKeySet"] = bool(saved.get("fishApiKey"))
            saved["freesoundKeySet"] = bool(saved.get("freesoundApiKey"))
            saved["telegramTokenSet"] = bool(saved.get("telegramBotToken"))
            for secret in SECRET_SETTINGS:
                saved.pop(secret, None)
            return self.ok({"ok": True, "settings": saved})

        if path == '/api/settings/telegram/test':
            try:
                captcha_service.send(s, 'Story Pipeline: уведомления подключены. При появлении капчи TikTok придёт одноразовая ссылка для ручного прохождения.')
            except ValueError as error:
                return self.fail(400, str(error))
            return self.ok({'ok': True})

        if path == '/api/logs/clear':
            with video_export.LOCK:
                if video_export.ACTIVE:
                    return self.fail(409, 'Дождитесь окончания экспорта перед очисткой журналов')
                logs = [ROOT / 'server.log'] + list((SERVER_DIR / 'exports').glob('job-*/*.log'))
                cleared = 0
                for log in logs:
                    if log.is_file() and not log.is_symlink():
                        with log.open('r+b') as output:
                            output.truncate(0)
                        cleared += 1
            print(f'[{now()}] logs cleared by administrator files={cleared}', flush=True)
            return self.ok({'ok': True, 'cleared': cleared})

        # ---- голоса
        if path == "/api/voices" and data.get("id"):
            try:
                lang = voice_lang(data.get("lang"))
            except ValueError as error:
                return self.fail(400, str(error))
            vid, ref = str(data["id"]).strip(), str(data.get("ref") or "").strip()
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', vid) or (ref and not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', ref)):
                return self.fail(400, 'Некорректный Fish Audio Voice ID')
            existing = store.one("SELECT lang FROM voices WHERE id=?", (vid,))
            if existing and existing['lang'] != lang:
                # Один и тот же голос Fish Audio в двух категориях: английская копия получает свой ID.
                ref, vid = ref or vid, f"{lang}_{vid}"
            store.x(
                "INSERT INTO voices(id,name,gender,role,builtin,pos,lang,ref) VALUES (?,?,?,?,0,999,?,?)"
                " ON CONFLICT(id) DO UPDATE SET name=excluded.name, gender=excluded.gender, role=excluded.role,"
                " lang=excluded.lang, ref=excluded.ref",
                (vid, data.get("name") or "Голос", data.get("gender") or "", data.get("role") or "", lang, ref),
            )
            return self.ok({"ok": True, "id": vid})

        if path == "/api/settings/reset":
            SETTINGS_PATH.write_text(json.dumps(stored_settings(DEFAULT_SETTINGS), ensure_ascii=False, indent=2), "utf-8")
            _settings_cache.clear()
            return self.ok({"ok": True})

        if path == "/api/settings/test":
            out = {}
            try:
                call_sonnet([{"role": "user", "content": prompts.text('connectionTestPrompt', s)}], max_tokens=20)
                out["clodex"] = "ok"
            except UpstreamError as e:
                out["clodex"] = f"ошибка: {e.message[:200]}"
            try:
                call_fish_tts("Проверка связи.", DEFAULT_VOICES[0][0], s["fishModel"])
                out["fish"] = "ok"
            except UpstreamError as e:
                out["fish"] = f"ошибка: {e.message[:200]}"
            return self.ok(out)

        # ---- истории
        if path == "/api/stories":
            title = (data.get("title") or "Новая история").strip()
            cur = store.x(
                "INSERT INTO stories(created_at,updated_at,title,settings_json) VALUES (?,?,?,?)",
                (now(), now(), title, json.dumps({k: v for k, v in s.items() if k not in SECRET_SETTINGS}, ensure_ascii=False)),
            )
            return self.ok({"id": cur.lastrowid})

        m = re.fullmatch(r"/api/stories/(\d+)", path)
        if m:
            sid = int(m.group(1))
            if not story_row(sid):
                return self.fail(404, "История не найдена")
            if data.get("title") is not None:
                store.x("UPDATE stories SET title=?, updated_at=? WHERE id=?", (data["title"], now(), sid))
            if data.get("status"):
                store.x("UPDATE stories SET status=?, updated_at=? WHERE id=?", (data["status"], now(), sid))
            return self.ok({"ok": True})

        m = re.fullmatch(r"/api/stories/(\d+)/ideas/generate", path)
        if m:
            sid = int(m.group(1))
            if not story_row(sid):
                return self.fail(404, "История не найдена")
            prompt = build_ideas_prompt(s)
            txt = call_terra(
                [{"role": "user", "content": prompt}],
                temperature=s["temperature"],
                max_tokens=s["maxTokensIdeas"],
                model=str(data.get('model') or s['chatModel']),
            )
            parsed = parse_ideas(txt)
            store.x("DELETE FROM ideas WHERE story_id=?", (sid,))
            for pos, (title, summary) in enumerate(parsed):
                store.x(
                    "INSERT INTO ideas(story_id,pos,title,summary,raw,created_at) VALUES (?,?,?,?,?,?)",
                    (sid, pos, title, summary, "", now()),
                )
            if not data.get("keepTitle") and parsed:
                store.x("UPDATE stories SET title=?, updated_at=? WHERE id=?", (parsed[0][0][:120], now(), sid))
            store.x("UPDATE stories SET updated_at=? WHERE id=?", (now(), sid))
            return self.ok({"count": len(parsed), "ideas": [dict(r) for r in store.q("SELECT * FROM ideas WHERE story_id=? ORDER BY pos", (sid,))]})

        m = re.fullmatch(r"/api/stories/(\d+)/ideas/(\d+)/choose", path)
        if m:
            sid, iid = int(m.group(1)), int(m.group(2))
            r = store.one("SELECT title FROM ideas WHERE id=? AND story_id=?", (iid, sid))
            if not r:
                return self.fail(404, "Идея не найдена")
            store.x("UPDATE stories SET title=?, updated_at=?, status=? WHERE id=?", (r["title"][:120], now(), "draft", sid))
            return self.ok({"ok": True, "title": r["title"]})

        # ---- сценарий
        m = re.fullmatch(r"/api/stories/(\d+)/script/generate", path)
        if m:
            sid = int(m.group(1))
            topic = (data.get("topic") or "").strip()
            if not topic:
                return self.fail(400, "Укажите тему или выберите идею")
            row = story_row(sid)
            if not row:
                return self.fail(404, 'История не найдена')
            details = str(data.get('details', json.loads(row['settings_json']).get('scriptDetails', ''))).strip()
            target_part = data.get('targetPart')
            single_part = data.get('singlePart')
            try:
                min_words = int(data.get('minWords', s['minWords']))
                max_words = int(data.get('maxWords', s['maxWords']))
            except (TypeError, ValueError):
                return self.fail(400, 'Некорректная длина части')
            if not 50 <= min_words <= max_words <= 600:
                return self.fail(400, 'Укажите диапазон от 50 до 600 слов')
            previous = ''
            if single_part is not None:
                if isinstance(single_part, bool) or not isinstance(single_part, int) or single_part < 1 or single_part > 1000:
                    return self.fail(400, 'Некорректный номер части')
                target_part = single_part
                if single_part > 1:
                    source = store.one('SELECT body FROM revisions WHERE story_id=? AND part=? ORDER BY is_final DESC,version DESC LIMIT 1', (sid, single_part - 1))
                    if not source:
                        return self.fail(400, 'Сначала создайте предыдущую часть')
                    previous = source['body']
            elif target_part is not None:
                if isinstance(target_part, bool) or target_part not in (1, 2, 3) or (s.get('contentProfile') or {}).get('category') != 'interactive':
                    return self.fail(400, 'Выберите часть интерактивного продолжения')
                source = latest_final(sid, target_part - 1 if target_part > 1 else 3)
                if not source:
                    return self.fail(400, 'Сначала утвердите предыдущую часть (для нового эпизода — часть 3)')
                previous = source['body']
            if len(details) > 12000:
                return self.fail(400, 'Пожелания должны быть не длиннее 12000 символов')
            with SCRIPT_JOB_LOCK:
                active = next((j for j in SCRIPT_JOBS.values()
                               if j.get('storyId') == sid and j.get('status') in ('queued', 'running')), None)
                if active:
                    return self.ok(dict(active))
                with store.lock:
                    settings = json.loads(story_row(sid)['settings_json'])
                    settings['scriptDetails'] = details
                    store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
                jid = secrets.token_hex(12)
                job = {'id': jid, 'storyId': sid, 'topic': topic, 'status': 'queued',
                        'details': details, 'minWords': min_words, 'maxWords': max_words,
                        'targetPart': target_part, 'previous': previous,
                        'interactiveFeedback': s.get('interactiveFeedback', []),
                       'contentProfile': s.get('contentProfile'),
                       'model': str(data.get('model') or s['chatModel']),
                       'stage': 'queued', 'message': 'Задача сценария создана',
                       'progress': {'completed': 0, 'total': 3}, 'startedAt': now()}
                SCRIPT_JOBS[jid] = job
                persist_script_job(job)
            threading.Thread(target=generate_script_job, args=(sid, topic, jid), daemon=True).start()
            return self.json_out(202, dict(job))

        m = re.fullmatch(r"/api/stories/(\d+)/script/refine", path)
        if m:
            sid = int(m.group(1))
            part = int(data.get("part") or 1)
            body = (data.get("body") or "").strip()
            instruction = (data.get("instruction") or "").strip()
            if not body:
                return self.fail(400, "Пустой текст")
            if not instruction:
                add_revision(sid, part, body, "edit")
                return self.ok({"ok": True})
            prompt = prompts.render('scriptRefinePrompt', s, instruction=instruction, body=body)
            if s.get('contentProfile'):
                if s['contentProfile'].get('category') == 'interactive':
                    prompt += '\n' + build_script_part_prompt(s, 'Продолжение текущей истории', part, body)
                prompt = content_profiles.prompt(s['contentProfile']) + '\n' + prompt
            txt = call_terra([{"role": "user", "content": prompt}], temperature=s["temperature"], max_tokens=s["maxTokensScript"], model=str(data.get('model') or s['chatModel']))
            return self.ok({"body": txt.strip()})

        m = re.fullmatch(r"/api/stories/(\d+)/script/save", path)
        if m:
            sid = int(m.group(1))
            part = int(data.get("part") or 1)
            body = (data.get("body") or "").strip()
            if not body:
                return self.fail(400, "Пустой текст")
            rid = add_revision(sid, part, body, "edit", data.get("parentId"), update_story_at=now())
            return self.ok({"id": rid})

        m = re.fullmatch(r"/api/stories/(\d+)/script/final", path)
        if m:
            sid = int(m.group(1))
            part = int(data.get("part") or 1)
            rid = data.get("revisionId")
            if not store.set_revision_final(sid, part, rid, now()):
                return self.fail(404, 'Версия этой части не найдена')
            return self.ok({"ok": True})

        # ---- анимация
        m = re.fullmatch(r'/api/stories/(\d+)/anim/(\d+)/review', path)
        if m:
            animation = store.one('SELECT html,brief FROM animations WHERE story_id=? AND id=?',
                                  (int(m.group(1)), int(m.group(2))))
            if not animation:
                return self.fail(404, 'Версия анимации не найдена')
            prompt = motion.review_prompt() + '\n' + prompts.render('animationReviewDataPrompt', s, brief=animation['brief'] or '',
                                                                      html=strip_engine(animation['html']))
            review = motion.parse_review(call_sonnet(
                [{'role': 'user', 'content': prompt}], model=str(data.get('model') or s['animModel']),
                max_tokens=6000, timeout=600))
            return self.ok({'animationId': int(m.group(2)), 'review': review})

        m = re.fullmatch(r"/api/stories/(\d+)/anim/style", path)
        if m:
            sid = int(m.group(1))
            row = story_row(sid)
            if not row:
                return self.fail(404, 'История не найдена')
            if 'saveStyle' in data:
                text = str(data['saveStyle']).strip()
                if not text:
                    return self.fail(400, 'Стиль не может быть пустым')
                with store.lock:
                    settings = json.loads(story_row(sid)['settings_json'])
                    settings['visualStyle'] = text
                    store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
                return self.ok({'style': text, 'saved': True})
            state = json.loads(row['settings_json'])
            saved = state.get('visualStyle', '')
            if 'selectOption' in data:
                options = (state.get('styleOptions') or {}).get('options') or []
                index = data.get('selectOption')
                if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(options):
                    return self.fail(400, 'Такого варианта стиля нет. Сгенерируйте стили заново')
                option = options[index]

                def choose(settings):
                    settings['visualStyle'] = option['text']
                    settings['visualStyleData'] = style_design.style_data(option)
                    settings.setdefault('styleOptions', {})['selected'] = index
                save_story_settings(sid, choose)
                return self.ok({'style': option['text'], 'data': style_design.style_data(option), 'selected': index, 'saved': True})
            if not data.get('variants') and not data.get('regenerate'):
                return self.ok({'style': saved, 'data': state.get('visualStyleData'), 'options': state.get('styleOptions'),
                                'warnings': [], 'saved': bool(saved)})
            part = int(data.get("part") or 1)
            if not 1 <= part <= 1000:
                return self.fail(400, "Часть должна быть 1, 2 или 3")
            fin = latest_final(sid, part)
            if not fin:
                return self.fail(400, f"Сначала выберите финальную версию Части {part}")
            direction = str(data.get('direction') or '').strip()[:8000]
            try:
                technique = motion.resolve_options(data, state)
            except ValueError as error:
                return self.fail(400, str(error))
            prompt = style_design.build_prompt(s, row['title'], fin['body'], direction, saved, technique)
            model = str(data.get('model') or s['chatModel'])
            txt = call_terra([{"role": "user", "content": prompt}], temperature=1.0, max_tokens=8000, model=model)
            if not txt.strip():
                return self.fail(502, 'Модель вернула пустой ответ. Повторите генерацию.')
            try:
                result = style_design.parse_options(txt)
            except ValueError as error:
                # Одна попытка починить синтаксис JSON: содержание модель уже придумала.
                fixed = call_terra([{"role": "user", "content": prompts.render('jsonFixPrompt', s, error=str(error), raw=txt[:24000])}],
                                   temperature=0, max_tokens=8000, model=model)
                try:
                    result = style_design.parse_options(fixed)
                except ValueError as second:
                    return self.fail(502, f'{second}. Повторите генерацию.')
            result.update(createdAt=now(), part=part, selected=None, model=model, direction=direction)
            save_story_settings(sid, {'styleOptions': result})
            return self.ok({'options': result, 'style': saved, 'saved': bool(saved)})

        m = re.fullmatch(r"/api/stories/(\d+)/anim/(\d+)/final", path)
        if m:
            sid, aid = int(m.group(1)), int(m.group(2))
            if not store.set_animation_final(sid, aid):
                return self.fail(404, "Версия анимации не найдена")
            return self.ok({"ok": True})

        m = re.fullmatch(r"/api/stories/(\d+)/anim/(\d+)/edit", path)
        if m:
            sid, aid = int(m.group(1)), int(m.group(2))
            anim = store.one('SELECT * FROM animations WHERE id=? AND story_id=?', (aid, sid))
            if not anim:
                return self.fail(404, 'Анимация не найдена')
            html = ensure_html(str(data.get('html') or ''))
            cues = extract_cues(html)
            errors = validate_animation(html, cues, float(s['partDurationSec']), check_js=True)
            if errors:
                return self.fail(422, 'Проверка изменённой анимации: ' + '; '.join(errors))
            animation_id, version = store.add_animation(
                sid, anim['part'], html, anim['brief'] or 'Изменённая версия', now()
            )
            return self.ok({'id': animation_id, 'part': anim['part'], 'version': version, 'cues': cues, 'htmlBytes': len(html.encode())})

        # ---- озвучка
        m = re.fullmatch(r"/api/stories/(\d+)/voices/assign", path)
        if m:
            sid = int(m.group(1))
            try:
                lang = voice_lang(data.get("lang"))
            except ValueError as error:
                return self.fail(400, str(error))
            # Только голоса категории языка реплик: русские — русскими, английские — английскими.
            voices = store.q("SELECT * FROM voices WHERE lang=? ORDER BY pos", (lang,))
            if not voices:
                return self.fail(400, f'Нет голосов категории «{LANGUAGE_NAMES[lang]}» — добавьте их в «Настройках»')
            cues = data.get("cues") or []          # [{key, text}] из анимации
            if not cues:
                return self.fail(400, "Сначала сгенерируйте анимацию — она даёт реплики")
            keys = [str(c["key"]) for c in cues]
            texts = [c.get("stressed") or c.get("text") or "" for c in cues]
            valid = {v["id"] for v in voices}

            assign: dict[str, str] = {}
            used_model = False
            try:
                txt = call_terra(
                    [{"role": "user", "content": build_voice_director_prompt(s, "", voices, texts)}],
                    temperature=0.4,
                    max_tokens=2500,
                    model=str(data.get('model') or s['chatModel']),
                )
                raw = re.search(r"\[[\s\S]*\]", txt)
                pairs = [
                    (int(a["cue"]), str(a["voice"]))
                    for a in json.loads(raw.group(0))
                    if isinstance(a, dict) and "voice" in a and "cue" in a
                ]
                assign = {
                    keys[i - 1]: v
                    for i, v in pairs
                    if 1 <= i <= len(keys) and v in valid
                }
                used_model = bool(assign)
            except (UpstreamError, AttributeError, json.JSONDecodeError, KeyError, ValueError, TypeError):
                assign = {}

            # добрать пропущенные реплики эвристикой
            if len(assign) < len(keys):
                fallback = auto_assign_voices("\n\n".join(texts), voices)
                for fb in fallback:
                    k = keys[fb["cue"] - 1]
                    assign.setdefault(k, fb["voice"])
            return self.ok({"assign": assign, "cueCount": len(keys), "model": used_model})

        m = re.fullmatch(r"/api/stories/(\d+)/voices/tts", path)
        if m:
            sid = int(m.group(1))
            aid = data.get("animationId")
            try:
                lang = voice_lang(data.get("lang"))
            except ValueError as error:
                return self.fail(400, str(error))
            cues = data.get("cues") or []
            mapping = {str(k): v for k, v in (data.get("assign") or {}).items()}
            allowed = {v['id'] for v in store.q('SELECT id FROM voices WHERE lang=?', (lang,))}
            model = data.get("model") or s["fishModel"]
            if not cues:
                return self.fail(400, "Нет реплик для озвучки")
            done, failed = [], []
            anim = store.one("SELECT * FROM animations WHERE id=? AND story_id=?", (aid, sid)) if aid else None
            speech_settings = json.loads(story_row(sid)['settings_json']) if story_row(sid) else {}
            part = int(anim["part"]) if anim else int(data.get("part") or 1)
            existing = {
                (t["cue_key"], t["voice_id"]): t
                for t in store.q("SELECT * FROM voicetracks WHERE story_id=? AND part=? AND anim_id=? AND ok=1 AND lang=?", (sid, part, aid, lang))
            }
            for c in cues:
                key = str(c.get("key"))
                vid = mapping.get(key)
                if not vid:
                    failed.append({"key": key, "error": "не назначен голос"})
                    continue
                if vid not in allowed:
                    failed.append({"key": key, "error": f"голос не из категории «{LANGUAGE_NAMES[lang]}»"})
                    continue
                text = re.sub(r'<[^>]*>', '', c.get('text') or '')
                if not c.get('verbatim'):
                    # Текст реплики: убираем «ударения прописными». Транскрипцию (verbatim) голос читает как есть.
                    text = plain_stress(text)
                text = text.strip()
                if not text.strip():
                    failed.append({"key": key, "error": "пустая реплика"})
                    continue
                if (key, vid) in existing and not data.get('force') and existing[(key, vid)]['stressed'] == text and existing[(key, vid)]['model'] == model:
                    done.append({"key": key, "cached": True})
                    continue
                try:
                    original = call_fish_tts(text, vid, model)
                    audio = speech_speed.tempo(original, speech_settings.get('voiceSpeeds', {}).get(lang_key(aid, lang), 1))
                except subprocess.SubprocessError as e:
                    failed.append({"key": key, "error": f"Не удалось изменить скорость речи: {e}"[:300]})
                    continue
                except UpstreamError as e:
                    store.x(
                        "INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,error,created_at,lang)"
                        " VALUES (?,?,?,?,?,?,?,?,?,0,?,?,?)"
                        " ON CONFLICT(story_id,part,anim_id,cue_key,voice_id) DO UPDATE SET error=excluded.error",
                        (sid, part, aid, key, vid, model, text, c.get("text") or "", 0, e.message[:400], now(), lang),
                    )
                    failed.append({"key": key, "error": e.message[:300]})
                    continue
                store.x(
                    "INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,created_at,lang)"
                    " VALUES (?,?,?,?,?,?,?,?,?,1,?,?)"
                    " ON CONFLICT(story_id,part,anim_id,cue_key,voice_id) DO UPDATE SET"
                    " stressed=excluded.stressed, raw=excluded.raw, model=excluded.model, bytes=excluded.bytes, ok=1, error=''",
                    (sid, part, aid, key, vid, model, text, c.get("text") or "", len(audio), now(), lang),
                )
                done.append({"key": key, "bytes": len(audio)})
                track = store.one('SELECT id FROM voicetracks WHERE story_id=? AND anim_id=? AND cue_key=? AND voice_id=?', (sid, aid, key, vid))
                speech_speed.write(store, track['id'], original, audio)
            if not failed:
                store.x("UPDATE stories SET status='voiced', updated_at=? WHERE id=?", (now(), sid))
            return self.ok({"done": done, "failed": failed})

        m = re.fullmatch(r"/api/stories/(\d+)/delete", path)
        if m:
            sid = int(m.group(1))
            store.x("DELETE FROM stories WHERE id=?", (sid,))
            return self.ok({"ok": True})

        return self.fail(404, "Неизвестный маршрут")

    # ---- сессии голосовых треков ------------------------------------------- #
    def tts_audio(self, row) -> bytes:
        saved = store.one('SELECT audio FROM voice_audio WHERE track_id=?', (row['id'],))
        if saved:
            return bytes(saved['audio'])
        """Сгенерировать и отдать mp3; кэш — в памяти процесса."""
        cache = getattr(self.server, "tts_cache", None)
        if cache is None:
            cache = {}
            self.server.tts_cache = cache
        ck = f"{row['model']}|{row['voice_id']}|{row['stressed']}"
        hit = cache.get(ck)
        if hit:
            return hit
        audio = call_fish_tts(row["stressed"], row["voice_id"], row["model"])
        store.x('INSERT OR REPLACE INTO voice_audio(track_id,audio) VALUES (?,?)', (row['id'], audio))
        cache[ck] = audio
        return audio


def mask(v: str) -> str:
    if not v:
        return ""
    return f"{v[:6]}…{v[-4:]}" if len(v) > 12 else "***"


def parse_ideas(txt: str) -> list[tuple[str, str]]:
    """Разобрать нумерованный список идей вида '#1. Заголовок' + абзац с частями."""
    text = txt.strip()
    # Каждая идея начинается с '#N. ' в начале строки — режем строго по нему.
    starts = [m.start() for m in re.finditer(r"(?m)^\s*#\s*\d+\s*[\.\)]\s*", text)]
    if not starts:
        starts = [m.start() for m in re.finditer(r"(?m)^\s*\d+\s*[\.\)]\s+[«\"«]", text)]
    out: list[tuple[str, str]] = []
    for i, pos in enumerate(starts):
        block = text[pos : starts[i + 1] if i + 1 < len(starts) else len(text)].strip()
        block = re.sub(r"^\s*#\s*\d+\s*[\.\)]\s*", "", block)
        head, _, body = block.partition("\n")
        title = head.strip().strip("*_").strip().strip('"«»').strip()
        if not title:
            continue
        summary = re.sub(r"[ \t]+", " ", body).strip()
        out.append((title, summary))
    return out


def local_ips() -> list[str]:
    """Адреса, по которым сервер доступен из сети."""
    ips: set[str] = set()
    try:
        import socket

        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))   # не отправляет пакет, только определяет маршрут
        ips.add(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips)


def main():
    global store
    ap = argparse.ArgumentParser(description="Конвейер коротких историй")
    ap.add_argument("--port", type=int, default=8760)
    ap.add_argument("--host", default="0.0.0.0", help="по умолчанию доступен из сети")
    ap.add_argument("--reset", action="store_true", help="пересоздать базу и настройки")
    args = ap.parse_args()

    try:
        runtime_dependencies.ensure_media_tools()
    except runtime_dependencies.DependencyError as error:
        print(f'Ошибка подготовки сервера: {error}', file=sys.stderr)
        raise SystemExit(1)

    if args.reset:
        for p in (DB_PATH, Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm"), SETTINGS_PATH):
            p.unlink(missing_ok=True)

    WEB_DIR.mkdir(parents=True, exist_ok=True)
    SERVER_DIR.mkdir(parents=True, exist_ok=True)
    store = Store(DB_PATH)
    restore_jobs()
    video_export.restore()   # заодно удаляет с сервера скачанные/просроченные MP4
    video_export.start_pruner()
    publish.restore()   # незавершённые публикации → «Повторить», старые файлы удаляются
    publish.start_pruner()
    warmup.start_scheduler()   # прогрев TikTok по расписанию
    # Браузер для экспорта, публикации и прогрева на сервере: проверка и установка в фоне,
    # затем поток, который выполняет задания «на сервере» (ПК может быть выключен).
    browser_runtime.prepare_async(want_chrome=True)
    server_browser.start()
    load_settings()   # прогрев кеша и создание settings.json

    pwd = auth.get_password()
    if not pwd:
        print("=" * 62)
        print("  ОШИБКА: не задана переменная MYPWD — вход в панель будет закрыт.")
        print("  Запустите так:  MYPWD='ваш_пароль' python3 server/app.py")
        print("=" * 62)
        raise SystemExit(1)

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    s = get_settings()

    print("=" * 62)
    print(f"  Конвейер историй — вход по паролю, {len(pwd)} символов")
    print(f"  Локально:  http://localhost:{args.port}/login")
    for ip in local_ips():
        print(f"  Из сети:  http://{ip}:{args.port}/login")
    print(f"  БД:    {DB_PATH}")
    print(f"  CLODEX: {'задан' if s['clodexApiKey'] else 'НЕ ЗАДАН (нужен для генерации)'}")
    print(f"  FISH:   {'задан' if s['fishApiKey'] else 'НЕ ЗАДАН (нужен для озвучки)'}")
    print(f"  Звуки:  {'Freesound + встроенный синтез' if s.get('freesoundApiKey') else 'встроенный синтез (ключ Freesound не задан)'}")
    print(f"  Модели: {s['chatModel']} (текст) · {s['animModel']} (анимация) · {s['fishModel']} (озвучка)")
    print("=" * 62)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")


if __name__ == "__main__":
    main()
