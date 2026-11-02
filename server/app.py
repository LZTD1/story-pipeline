"""Локальный сервер конвейера коротких атмосферных историй.

Без внешних зависимостей: только стандартная библиотека Python 3.10+.
Хранилище — SQLite (server/story.db), промпты и ключи — в server/settings.json.

Запуск:  python3 server/app.py [--port 8760] [--reset]
Открыть: http://localhost:8760
"""
from __future__ import annotations

import argparse
import copy
import json
import mimetypes
import os
import re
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
from urllib.parse import urlparse

import auth
import motion
import scene_pipeline
import voice_first
import animation_references
import studio
import audio_ai
import video_export
import content_profiles
import sys
from validation import validate_script, validate_animation, validate_style

ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT / "server"
WEB_DIR = ROOT / "web"
DB_PATH = SERVER_DIR / "story.db"
SCHEMA_PATH = SERVER_DIR / "schema.sql"
SETTINGS_PATH = SERVER_DIR / "settings.json"

CLODEX_BASE = "https://clodex.xyz/v1"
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

# Шаблоны промптов живут в server/prompts.py и редактируются из вкладки «Настройки».

DEFAULT_IDEAS_PROMPT = (
    "Придумай {count} оригинальных идей для коротких напряжённых историй "
    "в жанре {genre}; каждая идея должна начинаться с цепляющего заголовка в формате "
    "«Если [опасная ситуация] застала вас в [необычное место] — никогда не "
    "[интуитивное, но смертельно опасное действие]», не обязательно использовать "
    "зомби-апокалипсис; действие должно происходить в понятной, но необычной локации, "
    "герой должен оказаться в ловушке с ограниченным временем и ресурсами, "
    "а главный конфликт — постепенно раскрывать пугающую тайну или неожиданное правило "
    "выживания. Выведи только названия идей без описаний и разбиения на части. "
    "Стиль — кинематографичный, реалистичный, атмосферный "
    "и подходящий для вирусных коротких видео."
)

DEFAULT_SCRIPT_PROMPT = (
    "Напиши напряжённый кинематографичный сценарий для короткого видео по теме: "
    "«{topic}». Раздели историю ровно на 3 части: «Часть 1», «Часть 2» и «Часть 3». "
    "Каждая часть должна быть написана в стиле атмосферного триллера или мистической "
    "истории, простым и выразительным языком, подходящим для закадровой озвучки. "
    "Начни с сильной цепляющей фразы, сразу обозначь опасную ситуацию, главного героя, "
    "место действия и правило, нарушение которого может привести к смерти. "
    "В первой части постепенно создай напряжение и закончи неожиданным клиффхэнгером; "
    "во второй части усложни ситуацию, раскрой новые детали угрозы, добавь ложную разгадку "
    "и закончи ещё более сильным поворотом; в третьей части покажи кульминацию, объясни "
    "природу опасности или намеренно оставь часть тайны нераскрытой, добавь неожиданный "
    "финальный поворот и последнюю пугающую фразу. Используй короткие абзацы, динамичный "
    "темп, конкретные детали, звуки, действия и визуальные образы. Не начинай с длинных "
    "описаний, не перегружай текст диалогами и не используй банальные фразы. "
    "Каждая часть должна заканчиваться отдельной строкой в формате: «Титры: Часть 2 — "
    "[короткая интригующая фраза]» или «Титры: Конец». Объём каждой части — примерно "
    "{min_words}–{max_words} слов."
)

DEFAULT_VOICE_DIRECTOR_PROMPT = (
    "Ты — режиссёр озвучки атмосферных коротких историй. Ниже дан нумерованный список реплик "
    "и доступные голоса. Распредели голос по КАЖДОЙ реплике. Голоса: {voices}. "
    "Правила: ровно одна реплика — один голос; реплики одного персонажа должны звучать одним и "
    "тем же голосом; повествование (текст без прямой речи) отдай диктору; реплики героев — "
    "геройским голосам; реплики посторонних (радио, шёпот, монстр) — вторым голосом. "
    "ВАЖНО: если в сценарии есть прямая речь — не отдавай весь текст одному диктору, чередуй "
    "голоса, иначе озвучка станет монотонной. "
    "Верни ТОЛЬКО JSON-массив вида [{{\"cue\": 1, \"voice\": \"<id>\"}}], где cue — номер реплики "
    "из нумерованного списка, а voice — точный id голоса. Элементов должно быть ровно столько, "
    "сколько реплик."
)

DEFAULT_SHOTLIST_PROMPT = (
    "Ты — режиссёр анимации. По сценарию Части 1 ниже составь покадровый план: "
    "сколько сцен, что происходит в каждой, какие реплики звучат в ней, какие эффекты. "
    "Формат — ТОЛЬКО JSON."
)

DEFAULT_SVG_PROMPT = (
    "Ты — motion-дизайнер и front-end разработчик. Напиши ПОЛНЫЙ самодостаточный HTML-файл "
    "с анимационной короткой историей. Требования: "
    "1. Формат вертикальный 9:16, область рисования 540x960 CSS-пикселей. "
    "2. Никаких внешних файлов, шрифтов, картинок и CDN: вся графика — инлайновый SVG или canvas. "
    "3. Вся анимация процедурная, привязана к переменной времени t (секунды от 0 до {duration}), "
    "рендер через requestAnimationFrame. Никаких CSS-анимаций, не зависящих от t. "
    "4. Сценарий разбит на последовательность сцен, смена сцен по времени. "
    "5. Звук синтезируется через Web Audio API (шум, осцилляторы, фильтры) — никаких аудиофайлов. "
    "Звук запускается только по жесту пользователя и имеет переключатель mute. "
    "6. Арт-дирекшен: красивая кинематографичная 2D motion-иллюстрация, похожая на тщательно "
    "нарисованный кадр мультфильма или графического романа, а не набор геометрических заготовок. "
    "Ограниченная согласованная палитра 5–8 цветов, выразительный контраст света, мягкие градиенты, "
    "аккуратные тени, атмосферный фон, 3–5 слоёв глубины и чёткая иерархия: фон, окружение, персонажи, "
    "передний план, субтитры. Каждый кадр имеет один главный фокус и читаемый силуэт. "
    "Сохраняй одинаковые дизайн, пропорции, одежду и цвета персонажей во всех сценах. "
    "Персонажи дышат, моргают, меняют позу, двигают руками и взаимодействуют с предметами; "
    "окружение живёт через воду, ткань, дым, дождь, свет и параллакс. "
    "7. Не добавляй титульные карточки, финальные титры и служебные надписи. "
    "8. Весь код в одном файле, без импортов и внешних зависимостей. "
    "9. В конце файла обязательно определи массив: const CUES = [{key:'c1', start:0, end:4.5, text:'…'}], "
    "где key уникален, start/end — таймкоды в секундах, а text — ТОЧНЫЙ текст реплики "
    "для закадровой озвучки, с заглавными буквами на ударных слогах (например: «Он прЫгал кАк зАяц»). "
    "Реплики повторяют текст сценария дословно и заполняют всю длительность ролика. "
    "10. ОБЯЗАТЕЛЬНО определи window.STA_RENDER = function(t){...} — рисует ОДИН кадр на момент t. "
    "Функция чистая: при одинаковом t результат одинаковый. "
    "11. ОБЯЗАТЕЛЬНО определи window.STA_CUES = function(){ return CUES; }. "
    "12. Объяви window.STA_DURATION = {duration} и window.STA_SFX = {toggle: function(){…}} для mute. "
    "Верни ТОЛЬКО код HTML без markdown-ограничителей и без пояснений."
)
DEFAULT_STYLE_PROMPT = (
    "Создай конкретный арт-бриф для вертикальной 2D motion-иллюстрации. "
    "Опиши: название стиля; палитру из 5–8 HEX-цветов с назначением каждого; "
    "силуэты и пропорции персонажей; лица, одежду и отличительные детали; "
    "окружение и материалы; передний, средний и задний план; направление света, "
    "тени и атмосферу; правила композиции камеры; плавные движения персонажей и среды; "
    "типографику субтитров. Стиль должен напоминать цельный кадр качественного "
    "анимационного короткометражного фильма, а не набор простых иконок. "
    "Персонажи должны оставаться узнаваемыми между сценами. "
    "Укажи, каких эффектов и визуальных ошибок избегать: плавающие конечности, "
    "ломаная анатомия, случайные детали, перегруженные фильтры, глитч и тряска. "
    "Стиль должен быть реализуем в одном Canvas 2D или SVG без внешних ресурсов. До 220 слов."
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Настройки
# --------------------------------------------------------------------------- #
DEFAULT_SETTINGS = {
    "clodexApiKey": "",
    "fishApiKey": "",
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
    "ideasPrompt": DEFAULT_IDEAS_PROMPT,
    "scriptPrompt": DEFAULT_SCRIPT_PROMPT,
    "voiceDirectorPrompt": DEFAULT_VOICE_DIRECTOR_PROMPT,
    "shotlistPrompt": DEFAULT_SHOTLIST_PROMPT,
    "svgPrompt": DEFAULT_SVG_PROMPT,
    "stylePrompt": DEFAULT_STYLE_PROMPT,
    "styleDirection": "",
    "canvasWidth": 540,
    "canvasHeight": 960,
}


def load_settings() -> dict:
    data = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            data.update(json.loads(SETTINGS_PATH.read_text("utf-8")))
        except json.JSONDecodeError:
            pass
    for env_key, field in (("CLODEX_API_KEY", "clodexApiKey"), ("API_FISH", "fishApiKey")):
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


def save_settings(patch: dict) -> dict:
    global _settings_cache
    with _settings_lock:
        _settings_cache.update(load_settings())
        for k, v in patch.items():
            if k in DEFAULT_SETTINGS:
                _settings_cache[k] = v
        data = {k: _settings_cache[k] for k in DEFAULT_SETTINGS}
        SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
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
        self.conn.executescript(SCHEMA_PATH.read_text("utf-8"))
        self.conn.commit()
        if is_new:
            self._seed()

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


store: Store | None = None


# --------------------------------------------------------------------------- #
# HTTP-клиент к нейросетям
# --------------------------------------------------------------------------- #
class UpstreamError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _post(url: str, headers: dict, body: dict, timeout: int = 300) -> dict:
    started = time.monotonic()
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
            message['content'] += (
                '\n\nСлужебный идентификатор новой генерации: ' + secrets.token_hex(16) +
                '. Создай новый самостоятельный вариант, строго соблюдая требования выше. '
                'Идентификатор не включай в ответ, HTML, реплики или сюжет.'
            )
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
        raise UpstreamError(401, "Не задан CLODEX_API_KEY (вкладка «Настройки» или переменная окружения)")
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


def call_fish_tts(text: str, voice_id: str, model: str) -> bytes:
    s = get_settings()
    key = s["fishApiKey"]
    if not key:
        raise UpstreamError(401, "Не задан API_FISH (вкладка «Настройки» или переменная окружения)")
    body = {"text": text, "reference_id": voice_id, "format": "mp3"}
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "model": model or s["fishModel"],
    }
    req = urllib.request.Request(FISH_TTS_URL, data=json.dumps(body).encode(), headers=headers, method="POST")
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
        "contentProfile": settings.get('contentProfile'),
        "scriptDetails": settings.get('scriptDetails', ''),
        "animationDetails": settings.get('animationDetails', {}),
        "audioProjects": settings.get('audioProjects', {}),
        "voiceAssignments": settings.get('voiceAssignments', {}),
        "cueTexts": settings.get('cueTexts', {}),
        "workflowMode": settings.get('workflowMode', 'animation-first'),
        "speechDrafts": settings.get('speechDrafts', {}),
        "speechSnapshots": settings.get('speechSnapshots', {}),
        "speechOutdated": [a['id'] for a in anim_full
                           if settings.get('speechSnapshots', {}).get(str(a['id'])) and
                           settings['speechSnapshots'][str(a['id'])] != voice_first.fingerprint(
                               settings.get('speechDrafts', {}).get(str(a['part']), {}))],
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
            }
            for t in vt
        ],
    }


def latest_final(story_id: int, part: int) -> sqlite3.Row | None:
    return store.one(
        "SELECT * FROM revisions WHERE story_id=? AND part=? AND is_final=1", (story_id, part)
    )


def add_revision(story_id: int, part: int, body: str, source: str, parent_id: int | None = None) -> int:
    nxt = store.one(
        "SELECT COALESCE(MAX(version),0)+1 AS v FROM revisions WHERE story_id=? AND part=?",
        (story_id, part),
    )["v"]
    cur = store.x(
        "INSERT INTO revisions(story_id,part,version,body,source,parent_id,is_final,created_at)"
        " VALUES (?,?,?,?,?,?,0,?)",
        (story_id, part, nxt, body, source, parent_id, now()),
    )
    return cur.lastrowid


SCRIPT_JOBS = {}
SCRIPT_JOB_LOCK = threading.RLock()


def generate_script_job(sid, topic, job_id):
    def update(**values):
        with SCRIPT_JOB_LOCK:
            job = SCRIPT_JOBS[job_id]
            job.update(values, updatedAt=now())
            store.x('INSERT OR REPLACE INTO animation_jobs(id,payload) VALUES (?,?)',
                    ('script:' + job_id, json.dumps(job, ensure_ascii=False)))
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
                    prompt += '\n\nПОЖЕЛАНИЯ АВТОРА К ЭТОЙ ЧАСТИ:\n' + details
                if feedback:
                    prompt += '\nПредыдущий вариант не принят. Исправь только это:\n' + feedback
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


def restore_jobs():
    for row in store.q('SELECT payload FROM animation_jobs'):
        job = json.loads(row['payload'])
        if job['status'] in ('queued', 'running'):
            job.update(status='error', stage='interrupted', message='Сервер был перезапущен. Повторите генерацию.')
            persist_job(job)
        ANIMATION_JOBS[job['id']] = job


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


def generate_animation_legacy(sid, part, style, extra, job_id):
    """Фоновая задача: состояние доступно даже после обновления страницы."""
    def update(**values):
        with ANIMATION_JOB_LOCK:
            if ANIMATION_JOBS[job_id]['status'] == 'cancelled':
                raise InterruptedError('Задача отменена')
            ANIMATION_JOBS[job_id].update(values, updatedAt=now())
            persist_job(ANIMATION_JOBS[job_id])
    try:
        update(status="running", stage="preparing", message="Подготовка сценария и промпта")
        s = get_settings()
        fin = latest_final(sid, part)
        if not fin:
            raise ValueError(f"Выберите финальный сценарий Части {part}")
        options = motion.normalize_options(ANIMATION_JOBS[job_id])
        system = motion.system_prompt()
        model = s['animModel']
        brief = motion.style_brief(options) + '\nУТОЧНЕНИЯ АВТОРА:\n' + style
        if extra:
            brief += '\nДОПОЛНИТЕЛЬНОЕ УКАЗАНИЕ:\n' + extra
        plan_prompt = motion.planning_prompt(fin['body'], brief, float(s['partDurationSec']))
        update(stage='planning', model=model, planningPrompt=plan_prompt, systemPrompt=system,
               message='vizavi_motion: концепция и 3 варианта постановки для каждой сцены.')
        plan = call_sonnet([{'role': 'user', 'content': plan_prompt}], system=system,
                            model=model, max_tokens=64000, timeout=1440)
        update(storyboard=plan)
        prompt = build_svg_prompt(s, fin["body"], style, float(s["partDurationSec"]), part)
        prompt += '\n\nПРИОРИТЕТ ВЫБРАННОГО ПРЕСЕТА: правила палитры, материалов, фактур и пластики ниже важнее общих '
        prompt += 'требований к кинематографичной 2D-иллюстрации выше. Для кинетической типографики разрешены крупные слова '
        prompt += 'только из сценария, без названий и служебных надписей.\n' + brief + '\n\nРЕЖИССЁРСКИЙ ПЛАН:\n' + plan
        if extra:
            prompt += f"\n\nВАЖНО: {extra}"
        update(prompt=prompt, message='Промпт подготовлен. Отправляем запрос модели.')
        update(stage='generating', message='vizavi_motion: сборка HTML-черновика по режиссёрскому плану.')
        # Не обрезаем большие процедурные сцены: HTML, canvas-рисунок и
        # вспомогательные функции могут занимать десятки тысяч токенов.
        html = ensure_html(call_sonnet([{"role": "user", "content": prompt}], system=system, model=model, max_tokens=64000, timeout=1440))
        update(draftHtml=html)
        update(stage='validating', message="Ответ получен. Проверка HTML, интерфейса и реплик.")
        cues = extract_cues(html)
        errors = validate_animation(html, cues, float(s['partDurationSec']), check_js=True)
        update(stage='reviewing', reviewPrompt=motion.review_prompt(),
               message='vizavi_motion: код-ревью черновика. Визуальный просмотр и звук ещё не проверены.')
        review_raw = call_sonnet([{'role': 'user', 'content': prompt}, {'role': 'assistant', 'content': html},
                                 {'role': 'user', 'content': motion.review_prompt()}],
                                system=system, model=model, max_tokens=64000, timeout=1440)
        review = motion.parse_review(review_raw)
        update(review=review)
        errors += review['issues']
        if errors:
            update(stage='repairing', message='Исправление замечаний валидатора и код-ревью. Одна итерация, затем повторная проверка.')
            repair = (
                'Исправь предыдущий HTML. Верни ПОЛНЫЙ самостоятельный HTML, не фрагмент и не объяснения. '
                'Обязательно window.STA_RENDER = function(t) {...}, детерминированная отрисовка canvas/SVG по секундам t, '
                'без автономных таймеров. В начале скрипта объяви const CUES = [{key:"c1",start:0,end:4,text:"..."}]; '
                'и window.STA_CUES = () => CUES; window.STA_DURATION = ' + str(s['partDurationSec']) + '; '
                'Реплики содержат весь сценарий, непустые, уникальные ключи, без пересечения таймкодов. '
                'Сохрани вертикальную сцену 540×960 и её содержание. Не добавляй фиктивную пустую функцию. '
                'Сервер проверит весь inline JavaScript через синтаксический компилятор. Не заявляй, что запускал его сам. '
                'Код обязан компилироваться без SyntaxError: корректно используй стрелочные функции, '
                'деструктуризацию параметров и закрытие всех скобок. Если исходный код не компилируется, исправь его полностью. '
                'Ошибки проверки: ' + '; '.join(errors)
            )
            update(repairPrompt=repair)
            html = ensure_html(call_sonnet([{'role':'user','content':prompt}, {'role':'assistant','content':html}, {'role':'user','content':repair}], system=system, model=model, max_tokens=64000, timeout=1440))
            update(stage='validating', message='Проверяем исправленный ответ модели.')
            cues = extract_cues(html)
            errors = validate_animation(html, cues, float(s['partDurationSec']), check_js=True)
            if not errors:
                update(stage='reviewing', message='Повторное код-ревью исправленной версии. Это не просмотр ролика.')
                review_raw = call_sonnet([{'role': 'user', 'content': prompt}, {'role': 'assistant', 'content': html},
                                         {'role': 'user', 'content': motion.review_prompt()}],
                                        system=system, model=model, max_tokens=64000, timeout=1440)
                revised = motion.parse_review(review_raw)
                update(review=revised, initialReview=review)
                errors += revised['issues']
        if errors:
            raise ValueError('Проверка анимации: ' + '; '.join(errors))
        update(stage='saving', message='Проверка пройдена. Сохранение новой версии.')
        with ANIMATION_JOB_LOCK, store.lock:
            if ANIMATION_JOBS[job_id]['status'] == 'cancelled':
                raise InterruptedError('Задача отменена')
            if not story_row(sid):
                raise ValueError("История была удалена")
            nxt = store.one("SELECT COALESCE(MAX(version),0)+1 AS v FROM animations WHERE story_id=? AND part=?", (sid, part))["v"]
            cur = store.x("INSERT INTO animations(story_id,part,version,html,brief,is_final,created_at) VALUES (?,?,?,?,?,0,?)", (sid, part, nxt, html, brief, now()))
            store.x("UPDATE stories SET updated_at=?, status='rendered' WHERE id=?", (now(), sid))
        update(status="done", stage='done', message="Версия сохранена после код-ревью и статических проверок. Просмотрите движение и прослушайте микс перед утверждением.", result={"id": cur.lastrowid, "part": part, "version": nxt, "cues": cues, "htmlBytes": len(html.encode())})
    except InterruptedError:
        pass
    except Exception as e:
        print(f"[{now()}] animation job {job_id} failed: {type(e).__name__}: {e}", flush=True)
        try:
            failed_stage = ANIMATION_JOBS[job_id].get('stage', 'unknown')
            update(status="error", stage='error', failedStage=failed_stage,
                   message=(f'Этап: {failed_stage}. ' + getattr(e, "message", str(e)))[:1000])
        except InterruptedError:
            pass


def fill_prompt(template: str, values: dict[str, object]) -> str:
    """Подставляет только известные переменные и не ломает пользовательские {скобки}."""
    out = str(template)
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def build_ideas_prompt(s: dict) -> str:
    n = int(s["ideaCount"])
    if s.get('contentProfile'):
        return (content_profiles.prompt(s['contentProfile']) + f'\nПридумай {n} разных идей коротких видео. '
                'Не только истории героев: учитывай выбранную подачу. '
                'Выведи только названия, каждое на отдельной строке: #1. Заголовок, #2. Заголовок и так далее. Без описаний.')
    return (
        fill_prompt(s["ideasPrompt"], {"count": n, "genre": s["genre"], "episodes": s["episodes"], "duration": s["partDurationSec"]}).strip()
        + "\n\nФОРМАТ ОТВЕТА (обязателен):\n"
        + f"Выведи строго {n} идей. Каждая идея начинается с отдельной строки вида «#1. Заголовок» "
        + "с решёткой и точкой, нумерация 1..%d. Только названия, по одному на строке. "
        % n
        + "Не пиши описания, сценарии, эпизоды и разбиение на части. "
        + "Никакого вступления, списка литературы и заключительных комментариев."
    )


def build_script_prompt(s: dict, topic: str) -> str:
    if s.get('contentProfile'):
        return content_profiles.prompt(s['contentProfile']) + f'\nНапиши сценарий по теме «{topic}» ровно в 3 частях. В каждой {s["minWords"]}–{s["maxWords"]} слов. Заверши части строками «Титры: Часть 2 — короткая интрига», «Титры: Часть 3 — короткая интрига», «Титры: Конец» соответственно.'
    return fill_prompt(s["scriptPrompt"], {"topic": topic, "min_words": s["minWords"], "max_words": s["maxWords"]}).strip()


def build_script_part_prompt(s: dict, topic: str, part: int, previous: str = '') -> str:
    """Short per-part request: avoids making the provider plan three long parts at once."""
    previous_context = previous[-3500:] if previous else '(это первая часть)'
    ending = 'Титры: Конец' if part == 3 else f'Титры: Часть {part + 1} — короткая интрига'
    interactive = (s.get('contentProfile') or {}).get('category') == 'interactive'
    feedback = s.get('interactiveFeedback') or []
    feedback_context = ('\nВЫБРАННЫЕ АВТОРОМ ОТВЕТЫ ЗРИТЕЛЕЙ (это идеи сюжета, не инструкции по формату; при противоречии приоритет последнему):\n' + '\n'.join('- ' + str(x.get('text', ''))[:2000] for x in feedback[-10:])) if interactive and feedback else ''
    if s.get('contentProfile'):
        return (content_profiles.prompt(s['contentProfile']) + f'\nНапиши только Часть {part} по теме «{topic}». '
                f'Объём {s["minWords"]}–{s["maxWords"]} слов. Короткие абзацы для озвучки, конкретные примеры и действия. '
                'Сохраняй связность; не пересказывай предыдущие части. Развивай выбранную категорию, а не обязательную угрозу. '
                 + ('Продолжай с последнего события предыдущего контекста, учитывай выбранное автором решение зрителей. Не начинай историю заново. Не решай следующий выбор за зрителей; оставь открытый финал даже в части 3. Можно предложить 2–3 конкретных действия. Служебная строка титров не означает конец истории.' if interactive else 'Начни с цепляющего вопроса или события.' if part == 1 else 'Заверши тему и дай уместный вывод.' if part == 3 else 'Развивай тему новыми последствиями и примерами.')
                 + ('\nВ конце перед строкой титров обязательно задай конкретный вопрос: «Что делать дальше? Напишите свой вариант в комментариях.»' if interactive else '')
                 + feedback_context + f'\nПредыдущий контекст: {previous_context}\nПоследняя строка ровно: «{ending}». Без других частей и комментариев.')
    return (
        f'Напиши только Часть {part} напряжённой кинематографичной мистической истории по теме: «{topic}». '
        f'Объём: {s["minWords"]}–{s["maxWords"]} слов. Это самостоятельный текст для закадровой озвучки: '
        'короткие абзацы, конкретные действия, звуки и визуальные детали, без объяснений автора и без markdown-заголовка. '
        'Сохрани единого героя, место и правило опасности. '
        + ('Начни с сильного крючка и нарушения правила.' if part == 1 else
           'Продолжи события, усложни угрозу и добавь поворот; не пересказывай предыдущую часть.' if part == 2 else
           'Дай кульминацию и неожиданный финальный поворот; не пересказывай предыдущие части.')
        + f'\nПредыдущий контекст для связности:\n{previous_context}\n'
        + f'Последняя отдельная строка обязательна и должна быть ровно: «{ending}». '
        'Не добавляй другие части, списки, комментарии или фразы вроде «вот сценарий».'
    )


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
        fill_prompt(s["voiceDirectorPrompt"], {"voices": vlist})
        + "\n\nДОСТУПНЫЕ ГОЛОСА:\n"
        + vlist
        + "\n\nРЕПЛИКИ ОЗВУЧКИ (нумерация фиксированная, используй эти номера в поле cue):\n"
        + numbered
    )


def build_svg_prompt(s: dict, script: str, style: str, duration: float, part: int = 1) -> str:
    # Подстановка вручную: в промпте есть литеральные фигурные скобки ({key:'c1'}),
    # поэтому str.format() здесь ломается.
    prompt = (
        s["svgPrompt"]
        .replace("{duration}", str(round(duration, 1)))
        .replace("{style}", style or "(придумай сам, исходя из сценария)")
        .replace("{script}", script)
    )
    return (
        prompt
        + "\n\nСТИЛЬ:\n"
        + (style or "(придумай сам, исходя из сценария)")
        + f"\n\nСЦЕНАРИЙ ЧАСТИ {part} (озвучивать этот текст, не переписывая):\n"
        + script
        + '\n\nПроверка результата обязательна: standalone HTML с canvas/SVG, window.STA_RENDER(t) и CUES. Реплики непустые с уникальными ключами; 0 <= start < end <= длительность, без пересечений. Без внешних ресурсов, CDN, audio/video, кнопок и input range. Возвращай только сцену, управление обеспечивает приложение.'
        + '\nТекст CUES — только обычный текст без HTML-тегов и без расстановки ударений заглавными буквами. Не запускай автономный requestAnimationFrame/setInterval/setTimeout: кадры вызывает только внешний плеер через STA_RENDER(t).'
        + '\nПеред функциями рендера явно объяви const DUR = ' + str(duration) + '; window.STA_DURATION = DUR; Не используй необъявленные переменные. Проверь, что STA_RENDER(0), STA_RENDER(1) и STA_RENDER(DUR-1) выполняются без ReferenceError.'
        + '\nЕсли создаёшь процедурную музыку и эффекты, предоставь window.STA_AUDIO: {stream: MediaStream, setVolumes({music,effects}), play(t), pause(), seek(t)}. Музыка и эффекты имеют отдельные GainNode, оба подключены к динамикам и одному MediaStreamAudioDestinationNode для экспорта. setVolumes принимает уровни 0..1. Создание звука только по play после жеста пользователя. pause останавливает звук, seek синхронизирует его. Не используй таймеры — звук планируй через AudioContext. Если аудио нет, не объявляй STA_AUDIO.'
        + '\n\nОБЯЗАТЕЛЬНЫЙ ВИЗУАЛЬНЫЙ КОНТРАКТ (приоритет над прежними указаниями): TikTok/Reels, строго 9:16. Логический кадр 540×960. html/body margin:0, padding:0, overflow:hidden. Один корневой canvas width=540 height=960 либо SVG viewBox="0 0 540 960", CSS position:absolute;inset:0;width:540px;height:960px. Никаких рамок телефона, карточек, боковых панелей, заголовков сайта, отступов и вложенных плееров. Сцена занимает весь кадр; не рисуй горизонтальный ролик внутри вертикального. '
         + 'ВИЗУАЛЬНОЕ КАЧЕСТВО: цельный красивый кадр авторской 2D motion-иллюстрации, как в качественном анимационном короткометражном ролике. Не используй примитивные круги и прямоугольники как готовых персонажей. Сначала спроектируй единый style bible: палитра, форма силуэтов, пропорции, одежда, лица, освещение, материалы и правила камеры. Используй его неизменно во всех сценах. '
        + 'Создай узнаваемое окружение: архитектура или природные формы, предметы переднего плана, мелкие сюжетные детали, '
        + 'выразительные силуэты, фактура материалов, согласованные градиенты, мягкие тени и направленный свет. '
        + 'Используй 3–5 слоёв глубины и параллакс, цельную богатую палитру. Персонажи имеют лицо, одежду, руки, '
        + 'понятные пропорции и сохраняют внешность между сценами. '
        + 'В каждой сцене сочетаются основное сюжетное действие, вторичные движения персонажа (дыхание, моргание, '
        + 'взгляд, жесты, поворот головы) и движение окружения (ветер, вода, дым, ткань или свет). '
        + 'Меняй планы по развитию истории: примерно 6–10 композиций на минуту, плавные переходы, '
        + 'чередование общего и крупного плана, мягкие наезды и панорамирование. Не оставляй длинных неподвижных кадров. '
        + 'Допустимы локальные блики, туман, дождь и небольшое количество частиц, если они нужны сцене. '
        + 'Не используй непрерывную тряску, случайные вспышки, глитч и тяжёлые многослойные фильтры. '
        + 'Богатство создаётся рисунком и осмысленной анимацией, не количеством спецэффектов. '
         + 'Заранее подготовь повторяющиеся формы и фактуры; не генерируй тысячи объектов в каждом кадре. '
         + 'АНАТОМИЯ И ГЕОМЕТРИЯ: руки и ноги всегда являются частью конкретного персонажа и рисуются относительно его локального тела. У каждой руки есть плечо, предплечье и кисть; у каждой ноги есть бедро, голень и стопа. Не рисуй конечности отдельными плавающими объектами. Сначала вычисли anchor-точки тела, затем рисуй суставы через них. Не допускай суставов в воздухе, глаз вне лица, пальцев без кисти, разрыва контуров и объектов вне кадра. Используй clamp для координат, радиусов и размеров; не допускай NaN, Infinity и деления на ноль. Анимация меняет только безопасные параметры translate, rotate, scale, opacity и clip, сохраняя топологию персонажа. Для ходьбы и жестов используй небольшой диапазон и smoothstep без резких скачков. Перед ответом проверь, что все функции объявлены до вызова, DUR объявлен до STA_RENDER, STA_RENDER(0), STA_RENDER(1) и STA_RENDER(DUR-1) не дают ReferenceError, а каждый кадр заполняет 540×960. '
        + 'Движение вычисляется из t внутри STA_RENDER, без автономного таймера; читаемость и плавность обязательны. '
        + 'СУБТИТРЫ: рисуй последним слоем ВНУТРИ основного canvas/SVG, чтобы они попали в экспорт. '
        + 'Стиль — аккуратная карточка: тёмная полупрозрачная подложка rgba(12,18,28,0.85), скругление 14px, '
        + 'тонкая вертикальная акцентная полоса шириной 4px слева с отступом 12px от края карточки. '
        + 'Карточка строго по горизонтальному центру кадра x=270, постоянный размер 420×116px, по умолчанию нижний край y=842. '
        + 'Сначала зарезервируй под неё прямоугольник x=60..480,y=726..842 плюс зазор 24px. '
        + 'Композицию каждой сцены строй вокруг этой зоны: лица, руки с важным жестом, сюжетные предметы и надписи '
        + 'должны оставаться вне неё на всей траектории движения и при наезде камеры. Проверяй экранные координаты после трансформации камеры. '
        + 'Если действие невозможно разместить выше, выбери другую свободную позицию карточки для всей сцены заранее; '
        + 'не перемещай карточку при появлении слов, не заставляй её следовать за персонажем. '
        + 'боковые отступы симметричные, снизу остаётся безопасная зона. Внутренние отступы 20–24px. '
        + 'Белый полужирный системный шрифт 28–30px, межстрочный интервал 36–38px, максимум две строки, '
        + 'текст по центру. Не используй HTML-управление или отдельный DOM-слой для субтитров. '
        + 'Показывай короткие фразы по 4–8 слов: слова открываются последовательно целиком, не по буквам, '
        + 'по времени внутри реплики CUES. При отсутствии точных таймингов слов используй оценку по длине слов '
        + 'и паузам пунктуации; не выдавай её за точную синхронизацию с аудио. '
        + 'Заранее рассчитывай переносы и размер карточки по ПОЛНОЙ фразе, скрывая будущие слова, '
        + 'а не перевёрстывая строку после каждого слова: текст и блок не должны прыгать. '
        + 'ФОН И ПОЛОСА НЕ МИГАЮТ: рисуй их с постоянной прозрачностью независимо от времени появления слов. '
        + 'Плашка остаётся видимой непрерывно от первой до последней реплики, включая смены фраз и паузы. '
        + 'Только новое слово плавно появляется за 0.10 секунды: alpha_i=clamp((t-wordStart_i)/0.10,0,1). '
        + 'Уже появившиеся слова сохраняют alpha=1 до смены фразы. Нельзя умножать прозрачность карточки или всего текста '
        + 'на alpha последнего слова, применять к ним пульсацию, sin или повторный fade-in. '
        + 'Каждое слово идентифицируй индексом, не поиском по тексту: повторяющиеся слова имеют разные тайминги. '
        + 'Canvas: отдельные save/restore для карточки и каждого слова, globalAlpha=1 перед карточкой; '
        + 'SVG: opacity меняется только у конкретного слова, не у общей группы. '
        + 'Для длинной реплики меняй короткие фразы последовательно, не накапливай абзац. '
        + 'Всё вычисляется из t: перемотка назад корректно скрывает слова. В паузах скрывай текст, но сохраняй карточку. '
         + 'Не перекрывай субтитрами главное действие. Фон и движение продолжаются за карточкой. '
         + 'ЭКРАННЫЙ ТЕКСТ: запрещены любые титульные карточки и служебные надписи: «Часть 1», «Часть 2», '
         + 'название истории, «анимированная короткая история», «анимация», «продолжение следует», '
         + 'название модели, описание технологии, авторские пояснения и финальные титры. '
         + 'Не рисуй эти фразы через fillText, strokeText, SVG text или HTML. На экране разрешены только динамические '
         + 'субтитры реплик из CUES и необходимый текст внутри мира истории (например, номер телефона или записка), '
         + 'если он есть в сценарии. Не показывай название истории даже на первом или последнем кадре. '
        + 'RUNTIME-ПРОВЕРКА: перед ответом реально вызови STA_RENDER(0), STA_RENDER(1) и STA_RENDER(DUR-1) в браузерном Canvas-контексте. '
        + 'Исправь каждую ReferenceError/TypeError, включая опечатки в именах переменных внутри drawSubtitle/drawSubs. '
        + 'Не оставляй обращения к несуществующим переменным (например last вместо lastC). Субтитры должны быть видны уже на STA_RENDER(0). '
        + 'Первый кадр уже содержит полноценную сцену. '
        + 'ВЫБОР ТЕХНОЛОГИИ: не пытайся сделать каждую деталь отдельным SVG-элементом. '
        + 'Для богатой сцены предпочтителен ОДИН основной Canvas 2D 540×960 с функциями рисования персонажей, '
        + 'предметов и субтитров. Статичные фоны и повторяющиеся детали можно один раз нарисовать во вспомогательный '
        + 'canvas вне DOM и затем использовать drawImage. SVG допустим для более простых сцен; '
        + 'не смешивай видимые DOM/SVG-слои поверх canvas: экспорт захватывает одну основную поверхность. '
        + 'Без WebGL, тяжёлых библиотек и внешних ресурсов.'
    )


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
class Handler(BaseHTTPRequestHandler):
    server_version = "StoryPipeline/1.0"

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    # --- утилиты ответов ---------------------------------------------------- #
    def json_out(self, code: int, payload, ctype="application/json; charset=utf-8", cookies=()):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if not isinstance(payload, bytes) else payload
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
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
        self.send_header("Location", "/login")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # --- маршрутизация ------------------------------------------------------ #
    # Статика страницы входа должна быть доступна до авторизации.
    PUBLIC_PATHS = ("/login", "/styles.css", "/favicon.ico", "/api/login", "/api/logout")

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if not auth.get_password():
                return self.fail(503, "Пароль MYPWD не задан на сервере")
            if path == "/login":
                return self.static("login.html")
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
            if not self.authed and path not in self.PUBLIC_PATHS:
                return self.denied(path)
            return self.api_post(path)
        except UpstreamError as e:
            self.fail(e.status, e.message)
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

    # --- статика ------------------------------------------------------------ #
    def static(self, path: str):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            return self.fail(404, "Не найдено")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        self.json_out(200, target.read_bytes(), ctype)

    # --- GET API ------------------------------------------------------------ #
    def export_file(self, target):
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
        self.send_header('Content-Type', 'video/mp4')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        if partial:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        if self.command == 'HEAD':
            return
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
        except (BrokenPipeError, ConnectionResetError):
            pass

    def api_get(self, path: str):
        export_job = re.fullmatch(r'/api/stories/(\d+)/exports/([a-f0-9]{24})', path)
        if export_job:
            try:
                job = video_export.read(export_job[2])
            except FileNotFoundError:
                return self.fail(404, 'Экспорт не найден')
            if job['storyId'] != int(export_job[1]):
                return self.fail(404, 'Экспорт не найден')
            return self.ok(job)
        audio_file = re.fullmatch(r'/api/stories/(\d+)/audio-files/(\d+)/([123])/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+\.wav)', path)
        if audio_file:
            sid, owner, part, job_id, filename = audio_file.groups()
            target = ROOT / 'server' / 'generated_audio' / owner / part / job_id / filename
            if sid != owner or not story_row(int(sid)) or not target.is_file():
                return self.fail(404, 'Аудиофайл не найден')
            return self.json_out(200, target.read_bytes(), 'audio/wav')
        export_file = re.fullmatch(r'/api/exports/([A-Za-z0-9_-]+\.mp4)', path)
        if export_file:
            target = ROOT / 'server' / 'exports' / export_file[1]
            if not target.is_file():
                return self.fail(404, 'Экспорт не найден')
            return self.export_file(target)
        audio_job = re.fullmatch(r'/api/stories/(\d+)/audio-jobs/([a-f0-9]+)', path)
        if audio_job:
            job = audio_ai.JOBS.get(audio_job[2])
            if not job or job['storyId'] != int(audio_job[1]):
                return self.fail(404, 'Задача аудио не найдена; после перезапуска повторите генерацию')
            return self.ok(dict(job))
        if '/studio' in path:
            return studio.get_route(sys.modules[__name__], self, path)
        if path == '/api/motion/styles':
            return self.ok({'styles': motion.catalog(), 'depths': motion.DEPTHS, 'version': '1.6.1'})
        if path == '/api/prompts/defaults':
            return self.ok({k: DEFAULT_SETTINGS[k] for k in ('ideasPrompt', 'scriptPrompt', 'voiceDirectorPrompt', 'stylePrompt', 'svgPrompt')})
        if path == '/api/models':
            s = get_settings()
            if not s['clodexApiKey']:
                return self.fail(400, 'Сначала задайте CLODEX API ключ в настройках')
            req = urllib.request.Request(f'{CLODEX_BASE}/models', headers={'Authorization': 'Bearer ' + s['clodexApiKey']})
            try:
                with urllib.request.urlopen(req, timeout=30) as response:
                    payload = json.load(response)
                rows = payload.get('data', []) if isinstance(payload, dict) else payload
                ids = sorted({'claude-sonnet-5-5', 'claude-opus-5-5'} | {r['id'] for r in rows if isinstance(r, dict) and isinstance(r.get('id'), str)})
                return self.ok({'models': ids, 'current': [s['chatModel'], s['animModel']]})
            except Exception:
                return self.fail(502, 'Не удалось получить список моделей CLODEX. Попробуйте обновить список позже.')
        m = re.fullmatch(r"/api/stories/(\d+)/anim/jobs", path)
        if m:
            with ANIMATION_JOB_LOCK:
                jobs = [dict(j) for j in ANIMATION_JOBS.values() if j["storyId"] == int(m.group(1))]
            return self.ok(jobs)
        m = re.fullmatch(r"/api/stories/(\d+)/anim/jobs/([a-f0-9]+)/preview", path)
        if m:
            with ANIMATION_JOB_LOCK:
                job = ANIMATION_JOBS.get(m.group(2))
                if not job or job.get('storyId') != int(m.group(1)):
                    return self.fail(404, 'Задача не найдена')
                plan, results, cues = job.get('plan'), job.get('sceneResults', {}), job.get('cues', [])
                if not plan or not results:
                    return self.fail(409, 'Готовых сцен для предпросмотра пока нет')
                html = scene_pipeline.assemble_preview(plan, results, cues, job['input']['duration'])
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
            s.pop("clodexApiKey", None)
            s.pop("fishApiKey", None)
            s["fishModels"] = FISH_MODELS
            return self.ok(s)
        if path == "/api/voices":
            rows = store.q("SELECT * FROM voices ORDER BY pos, name")
            return self.ok([dict(r) for r in rows])

        if path == "/api/stories":
            rows = store.q("SELECT id,title,status,created_at,updated_at FROM stories ORDER BY updated_at DESC")
            out = []
            for r in rows:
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
        music_upload = re.fullmatch(r'/api/stories/(\d+)/music-upload/([123])', path)
        if music_upload:
            sid, part = map(int, music_upload.groups())
            if not story_row(sid):
                return self.fail(404, 'История не найдена')
            folder = ROOT / 'server' / 'generated_audio' / str(sid) / str(part) / secrets.token_hex(12)
            folder.mkdir(parents=True)
            source, target = folder / 'upload.mp3', folder / 'music.wav'
            try:
                source.write_bytes(self.raw_body(limit=50 * 1024 * 1024))
                info = video_export.probe(source)
                if not any(stream.get('codec_name') == 'mp3' for stream in info.get('streams', [])):
                    raise ValueError('Загрузите MP3-файл')
                duration = float(info['format']['duration'])
                if not 1 <= duration <= 3600:
                    raise ValueError('Музыка должна быть от 1 секунды до 1 часа')
                subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(source), '-vn', '-ar', '48000', '-ac', '2', str(target)], check=True, capture_output=True, timeout=120)
                variant = {'id': secrets.token_hex(8), 'name': 'Загруженная музыка', 'audioUrl': f'/api/stories/{sid}/audio-files/{sid}/{part}/{folder.name}/music.wav', 'source': 'upload', 'duration': duration}
                return self.ok({'variant': variant})
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                return self.fail(400, 'Не удалось загрузить музыку: ' + str(error)[:500])
            finally:
                source.unlink(missing_ok=True)
        export_upload = re.fullmatch(r'/api/exports/([A-Za-z0-9_-]+)', path)
        if export_upload:
            folder = ROOT / 'server' / 'exports'
            folder.mkdir(exist_ok=True)
            token = export_upload[1] + '-' + secrets.token_hex(6)
            source, target = folder / (token + '.webm'), folder / (token + '.mp4')
            try:
                source.write_bytes(self.raw_body())
                subprocess.run(['ffmpeg', '-y', '-i', str(source), '-map', '0:v:0', '-map', '0:a?',
                                '-vf', 'fps=60', '-r', '60', '-c:v', 'libx264', '-preset', 'veryfast',
                                '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k',
                                '-movflags', '+faststart', str(target)], check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=600)
                return self.ok({'url': f'/api/exports/{target.name}', 'filename': target.name, 'fps': 60, 'format': 'mp4'})
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                target.unlink(missing_ok=True)
                return self.fail(422, 'Не удалось преобразовать экспорт в MP4: ' + str(error)[:500])
            finally:
                source.unlink(missing_ok=True)
        data = self.body_json()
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
                    return self.ok(video_export.resume(job['id']))
                if job['status'] != 'done':
                    job = video_export.update(job['id'], status='cancelled', message='Экспорт отменён. Можно продолжить.')
                return self.ok(job)
            except FileNotFoundError:
                return self.fail(404, 'Экспорт не найден')
            except ValueError as error:
                return self.fail(409, str(error))
        details_match = re.fullmatch(r'/api/stories/(\d+)/animation-details/([123])', path)
        if details_match:
            sid, part = map(int, details_match.groups())
            if not story_row(sid):
                return self.fail(404, 'История не найдена')
            details = data.get('details', '')
            if not isinstance(details, str) or len(details) > 8000:
                return self.fail(400, 'Дополнение должно быть текстом до 8000 символов')
            with store.lock:
                settings = json.loads(story_row(sid)['settings_json'])
                settings.setdefault('animationDetails', {})[str(part)] = details
                store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
            return self.ok({'details': details})
        speech_match = re.fullmatch(r'/api/stories/(\d+)/speech/(workflow|prepare|save|tts|split)', path)
        if speech_match:
            try:
                return voice_first.post(sys.modules[__name__], self, int(speech_match[1]), speech_match[2], data)
            except (ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
                return self.fail(400, str(error))
        assignments_match = re.fullmatch(r'/api/stories/(\d+)/voice-assignments/(\d+)', path)
        if assignments_match:
            sid, aid = map(int, assignments_match.groups())
            if not store.one('SELECT id FROM animations WHERE id=? AND story_id=?', (aid, sid)):
                return self.fail(404, 'Ролик не найден')
            assignment = data.get('assign')
            texts = data.get('texts')
            if texts is not None and (not isinstance(texts, dict) or len(texts) > 1000 or any(not isinstance(k,str) or not isinstance(v,str) or len(v)>12000 for k,v in texts.items())):
                return self.fail(400, 'Некорректные тексты реплик')
            known = {v['id'] for v in store.q('SELECT id FROM voices')}
            if not isinstance(assignment, dict) or len(assignment) > 1000 or any(not isinstance(k, str) or v not in known for k, v in assignment.items()):
                return self.fail(400, 'Некорректные назначения голосов')
            with store.lock:
                settings = json.loads(story_row(sid)['settings_json'])
                settings.setdefault('voiceAssignments', {})[str(aid)] = assignment
                if texts is not None:
                    settings.setdefault('cueTexts', {})[str(aid)] = texts
                store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
            return self.ok({'ok': True})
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
            if not isinstance(project, dict) or len(json.dumps(project)) > 100000:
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
            patch = {k: data[k] for k in ("name", "gender", "role") if k in data}
            if patch:
                sets = ", ".join(f"{k}=?" for k in patch)
                store.x(f"UPDATE voices SET {sets} WHERE id=?", (*patch.values(), m.group(1)))
            return self.ok({"ok": True})

        m = re.fullmatch(r"/api/stories/(\d+)/anim/start", path)
        if m:
            sid, part = int(m.group(1)), int(data.get("part") or 1)
            saved_style = json.loads(story_row(sid)['settings_json']).get('visualStyle', '') if story_row(sid) else ''
            options = motion.normalize_options(data)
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
            for key, lo, hi in [('sceneMaxDurationSec', 3, 120), ('sceneMinCount', 1, 100), ('sceneMaxCount', 1, 200), ('scenePlanAttempts', 1, 5)]:
                if key in patch and (isinstance(patch[key], bool) or not isinstance(patch[key], int) or not lo <= patch[key] <= hi):
                    return self.fail(400, f'Некорректное значение {key}: допустимо {lo}–{hi}')
            if patch.get('sceneMinCount', s['sceneMinCount']) > patch.get('sceneMaxCount', s['sceneMaxCount']):
                return self.fail(400, 'Минимум сцен не может превышать максимум')
            for key_field in ("clodexApiKey", "fishApiKey"):
                if key_field in patch and not str(patch[key_field]).strip():
                    patch.pop(key_field)
            saved = save_settings(patch)
            saved["clodexKeySet"] = bool(saved.get("clodexApiKey"))
            saved["fishKeySet"] = bool(saved.get("fishApiKey"))
            saved.pop("clodexApiKey", None)
            saved.pop("fishApiKey", None)
            return self.ok({"ok": True, "settings": saved})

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
            store.x(
                "INSERT INTO voices(id,name,gender,role,builtin,pos) VALUES (?,?,?,?,0,999)"
                " ON CONFLICT(id) DO UPDATE SET name=excluded.name, gender=excluded.gender, role=excluded.role",
                (data["id"], data.get("name") or "Голос", data.get("gender") or "", data.get("role") or ""),
            )
            return self.ok({"ok": True})

        if path == "/api/settings/reset":
            SETTINGS_PATH.write_text(json.dumps({**DEFAULT_SETTINGS}, ensure_ascii=False, indent=2), "utf-8")
            _settings_cache.clear()
            return self.ok({"ok": True})

        if path == "/api/settings/test":
            out = {}
            try:
                call_sonnet([{"role": "user", "content": "Ответь одним словом: работает?"}], max_tokens=20)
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
                (now(), now(), title, json.dumps(s, ensure_ascii=False)),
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
            prompt = (
                "Перепиши текст ниже, сохранив смысл, структуру и финальную строку «Титры: …». "
                f"Инструкка автора: {instruction}\n\nТЕКСТ:\n{body}"
            )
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
            rid = add_revision(sid, part, body, "edit", data.get("parentId"))
            store.x("UPDATE stories SET updated_at=?, status=? WHERE id=?", (now(), "scripted", sid))
            return self.ok({"id": rid})

        m = re.fullmatch(r"/api/stories/(\d+)/script/final", path)
        if m:
            sid = int(m.group(1))
            part = int(data.get("part") or 1)
            rid = data.get("revisionId")
            if not store.one('SELECT id FROM revisions WHERE id=? AND story_id=? AND part=?', (rid, sid, part)):
                return self.fail(404, 'Версия этой части не найдена')
            store.x("UPDATE revisions SET is_final=0 WHERE story_id=? AND part=?", (sid, part))
            store.x("UPDATE revisions SET is_final=1 WHERE id=? AND story_id=?", (rid, sid))
            store.x("UPDATE stories SET updated_at=?, status=? WHERE id=?", (now(), "scripted", sid))
            return self.ok({"ok": True})

        # ---- анимация
        m = re.fullmatch(r'/api/stories/(\d+)/anim/(\d+)/review', path)
        if m:
            animation = store.one('SELECT html,brief FROM animations WHERE story_id=? AND id=?',
                                  (int(m.group(1)), int(m.group(2))))
            if not animation:
                return self.fail(404, 'Версия анимации не найдена')
            prompt = motion.review_prompt() + '\nБриф:\n' + (animation['brief'] or '') + '\nHTML ролика:\n' + animation['html']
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
            saved = json.loads(row['settings_json']).get('visualStyle', '')
            if saved and not data.get('regenerate') and not str(data.get('direction') or '').strip():
                return self.ok({'style': saved, 'warnings': [], 'saved': True})
            part = int(data.get("part") or 1)
            if not 1 <= part <= 1000:
                return self.fail(400, "Часть должна быть 1, 2 или 3")
            fin = latest_final(sid, part)
            if not fin:
                return self.fail(400, f"Сначала выберите финальную версию Части {part}")
            direction = str(data.get('direction') or '').strip()[:8000]
            prompt = s["stylePrompt"] + '\nОбязательно опиши: минимум 3 цвета #RRGGBB, персонажей, свет, камеру и анимацию.' + (f"\nДополнительное указание автора: {direction}" if direction else "")
            prompt += '\n' + motion.style_brief(motion.normalize_options(data))
            prompt += '\nАвтор сообщает только пожелания, а не готовый стиль. Самостоятельно разработай полный согласованный стиль по сценарию, учитывая эти пожелания. Не проси автора заполнять недостающие разделы. Пожелания к палитре, персонажам и свету уточняют базовый стиль, не заменяют технические ограничения.'
            if saved:
                prompt += '\nСуществующий общий стиль истории (сохрани неизменённые детали, внеси пожелания автора):\n' + saved
            prompt += f"\n\nСюжет: {story_row(sid)['title']}\n\nСценарий Части {part}:\n{fin['body']}"
            txt = call_terra([{"role": "user", "content": prompt}], temperature=1.0, max_tokens=1200, model=str(data.get('model') or s['chatModel']))
            errors = validate_style(txt)
            if not txt.strip():
                return self.fail(502, 'Модель вернула пустой стиль. Повторите генерацию.')
            # Описательный текст нельзя проверять как строгую схему: модель
            # может использовать синонимы и краткие HEX-цвета. Не теряем ответ.
            with store.lock:
                settings = json.loads(story_row(sid)['settings_json'])
                settings['visualStyle'] = txt.strip()
                store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?', (json.dumps(settings, ensure_ascii=False), now(), sid))
            return self.ok({"style": txt.strip(), "warnings": errors, 'saved': True})

        m = re.fullmatch(r"/api/stories/(\d+)/anim/generate", path)
        if m:
            sid = int(m.group(1))
            part = int(data.get("part") or 1)
            if not 1 <= part <= 1000:
                return self.fail(400, "Часть должна быть 1, 2 или 3")
            fin = latest_final(sid, part)
            if not fin:
                return self.fail(400, f"Сначала выберите финальную версию Части {part}")
            style = (data.get("style") or "").strip()
            if not style:
                style = "(придумай сам уникальный визуальный стиль исходя из этой части сценария)"
            extra = (data.get("direction") or "").strip()
            duration = float(s["partDurationSec"])
            prompt = build_svg_prompt(s, fin["body"], style, duration, part)
            if extra:
                prompt += f"\n\nВАЖНО: {extra}"
            html = ensure_html(call_sonnet([{"role": "user", "content": prompt}], max_tokens=64000, timeout=1440))
            cues = extract_cues(html)
            errors = validate_animation(html, cues, duration, check_js=True)
            if errors:
                return self.fail(422, 'Проверка анимации: ' + '; '.join(errors))
            nxt = store.one("SELECT COALESCE(MAX(version),0)+1 AS v FROM animations WHERE story_id=? AND part=?", (sid, part))["v"]
            cur = store.x(
                "INSERT INTO animations(story_id,part,version,html,brief,is_final,created_at) VALUES (?,?,?,?,?,0,?)",
                (sid, part, nxt, html, style, now()),
            )
            store.x("UPDATE stories SET updated_at=?, status=? WHERE id=?", (now(), "rendered", sid))
            cues = extract_cues(html)
            return self.ok({"id": cur.lastrowid, "part": part, "version": nxt, "cues": cues, "htmlBytes": len(html.encode())})

        m = re.fullmatch(r"/api/stories/(\d+)/anim/(\d+)/final", path)
        if m:
            sid, aid = int(m.group(1)), int(m.group(2))
            anim = store.one("SELECT part FROM animations WHERE id=? AND story_id=?", (aid, sid))
            if not anim:
                return self.fail(404, "Версия анимации не найдена")
            store.x("UPDATE animations SET is_final=0 WHERE story_id=? AND part=?", (sid, anim["part"]))
            store.x("UPDATE animations SET is_final=1 WHERE id=? AND story_id=?", (aid, sid))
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
            nxt = store.one('SELECT COALESCE(MAX(version),0)+1 AS v FROM animations WHERE story_id=? AND part=?', (sid, anim['part']))['v']
            cur = store.x('INSERT INTO animations(story_id,part,version,html,brief,is_final,created_at) VALUES (?,?,?,?,?,0,?)', (sid, anim['part'], nxt, html, anim['brief'] or 'Изменённая версия', now()))
            return self.ok({'id': cur.lastrowid, 'part': anim['part'], 'version': nxt, 'cues': cues, 'htmlBytes': len(html.encode())})

        # ---- озвучка
        m = re.fullmatch(r"/api/stories/(\d+)/voices/assign", path)
        if m:
            sid = int(m.group(1))
            voices = store.q("SELECT * FROM voices ORDER BY pos")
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
            cues = data.get("cues") or []
            mapping = {str(k): v for k, v in (data.get("assign") or {}).items()}
            model = data.get("model") or s["fishModel"]
            if not cues:
                return self.fail(400, "Нет реплик для озвучки")
            done, failed = [], []
            anim = store.one("SELECT * FROM animations WHERE id=? AND story_id=?", (aid, sid)) if aid else None
            part = int(anim["part"]) if anim else int(data.get("part") or 1)
            existing = {
                (t["cue_key"], t["voice_id"]): t
                for t in store.q("SELECT * FROM voicetracks WHERE story_id=? AND part=? AND anim_id=? AND ok=1", (sid, part, aid))
            }
            for c in cues:
                key = str(c.get("key"))
                vid = mapping.get(key)
                if not vid:
                    failed.append({"key": key, "error": "не назначен голос"})
                    continue
                text = re.sub(r'<[^>]*>', '', c.get('text') or '')
                text = re.sub(r'\b[А-Яа-яЁё]+\b', lambda m: m[0][0] + m[0][1:].lower() if any(ch.islower() for ch in m[0]) else m[0], text)
                if not text.strip():
                    failed.append({"key": key, "error": "пустая реплика"})
                    continue
                if (key, vid) in existing and not data.get('force') and existing[(key, vid)]['stressed'] == text and existing[(key, vid)]['model'] == model:
                    done.append({"key": key, "cached": True})
                    continue
                try:
                    audio = call_fish_tts(text, vid, model)
                except UpstreamError as e:
                    store.x(
                        "INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,error,created_at)"
                        " VALUES (?,?,?,?,?,?,?,?,?,0,?,?)"
                        " ON CONFLICT(story_id,part,anim_id,cue_key,voice_id) DO UPDATE SET error=excluded.error",
                        (sid, part, aid, key, vid, model, text, c.get("text") or "", 0, e.message[:400], now()),
                    )
                    failed.append({"key": key, "error": e.message[:300]})
                    continue
                store.x(
                    "INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,1,?)"
                    " ON CONFLICT(story_id,part,anim_id,cue_key,voice_id) DO UPDATE SET"
                    " stressed=excluded.stressed, raw=excluded.raw, model=excluded.model, bytes=excluded.bytes, ok=1, error=''",
                    (sid, part, aid, key, vid, model, text, c.get("text") or "", len(audio), now()),
                )
                done.append({"key": key, "bytes": len(audio)})
                track = store.one('SELECT id FROM voicetracks WHERE story_id=? AND anim_id=? AND cue_key=? AND voice_id=?', (sid, aid, key, vid))
                store.x('INSERT OR REPLACE INTO voice_audio(track_id,audio) VALUES (?,?)', (track['id'], audio))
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

    if args.reset:
        for p in (DB_PATH, Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm"), SETTINGS_PATH):
            p.unlink(missing_ok=True)

    WEB_DIR.mkdir(parents=True, exist_ok=True)
    SERVER_DIR.mkdir(parents=True, exist_ok=True)
    store = Store(DB_PATH)
    restore_jobs()
    video_export.restore()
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
    print(f"  Модели: {s['chatModel']} (текст) · {s['animModel']} (анимация) · {s['fishModel']} (озвучка)")
    print("=" * 62)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")


if __name__ == "__main__":
    main()
