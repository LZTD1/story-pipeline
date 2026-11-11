"""Агент публикации на ПК: сценарии YouTube Studio и TikTok Studio на локальных макетах страниц.

Настоящие сайты здесь не трогаются: проверяется логика агента (сессия, баннер cookies, обрезка Shorts,
целый файл в TikTok, ручное подтверждение, отчёты серверу). Макет TikTok повторяет вёрстку и поведение
страницы «Загрузить» TikTok Studio: окна поверх формы, описание с именем файла, блок «Проверки».
"""
import base64
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import publish_agent as agent
import shorts

FFMPEG = shutil.which('ffmpeg') and shutil.which('ffprobe')


def find_browser():
    for path in (os.environ.get('CHROMIUM'), '/usr/local/bin/chromium', shutil.which('chromium'), shutil.which('chromium-browser'),
                 shutil.which('google-chrome')):
        if path and Path(path).exists():
            return path
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            path = p.chromium.executable_path
        return path if Path(path).exists() else None
    except Exception:  # noqa: BLE001
        return None


BROWSER = find_browser()

YT_PAGE = '''<!doctype html><html><head><meta charset="utf-8"><style>
ytcp-uploads-dialog,ytcp-video-share-dialog,ytcp-video-info,tp-yt-paper-radio-button{display:block;padding:4px}
[hidden]{display:none!important}</style></head><body>
<input type="file" id="file">
<ytcp-uploads-dialog hidden>
  <section id="step1">
    <div id="title-textarea"><div id="textbox" contenteditable="true">story</div></div>
    <div id="description-textarea"><div id="textbox" contenteditable="true"></div></div>
    <tp-yt-paper-radio-button name="VIDEO_MADE_FOR_KIDS_MFK">Yes</tp-yt-paper-radio-button>
    <tp-yt-paper-radio-button name="VIDEO_MADE_FOR_KIDS_NOT_MFK">No</tp-yt-paper-radio-button>
  </section>
  <section id="step4" hidden>
    <tp-yt-paper-radio-button name="PRIVATE">Private</tp-yt-paper-radio-button>
    <tp-yt-paper-radio-button name="UNLISTED">Unlisted</tp-yt-paper-radio-button>
    <tp-yt-paper-radio-button name="PUBLIC">Public</tp-yt-paper-radio-button>
  </section>
  <ytcp-video-upload-progress><span class="progress-label">Uploading 10%</span></ytcp-video-upload-progress>
  <ytcp-video-info><a href="#">link</a></ytcp-video-info>
  <button id="next-button">Next</button>
  <button id="done-button" disabled>Save</button>
</ytcp-uploads-dialog>
<ytcp-video-share-dialog hidden><button id="close-button">Close</button></ytcp-video-share-dialog>
<script>
const q = s => document.querySelector(s), state = {kids: null, privacy: null, steps: 1, file: ''};
q('#file').addEventListener('change', e => {
  state.file = e.target.files[0].name; state.size = e.target.files[0].size;
  q('ytcp-uploads-dialog').hidden = false;
  setTimeout(() => { q('.progress-label').textContent = 'Uploading 70%'; }, 300);
  setTimeout(() => { q('.progress-label').textContent = 'Upload complete. Checks complete'; q('#done-button').disabled = false; }, 900);
  q('ytcp-video-info a').href = 'https:' + '//youtu.be/abc123XYZ';
});
document.querySelectorAll('tp-yt-paper-radio-button').forEach(r => r.addEventListener('click', () => {
  if (r.getAttribute('name').startsWith('VIDEO_')) state.kids = r.getAttribute('name'); else state.privacy = r.getAttribute('name');
}));
q('#next-button').addEventListener('click', () => { state.steps += 1; if (state.steps >= 4) { q('#step1').hidden = true; q('#step4').hidden = false; } });
q('#done-button').addEventListener('click', async () => {
  const boxes = document.querySelectorAll('#textbox');
  await fetch('/record', {method: 'POST', body: JSON.stringify({site: 'youtube', title: boxes[0].innerText, description: boxes[1].innerText, ...state})});
  q('ytcp-video-share-dialog').hidden = false;
});
q('#close-button').addEventListener('click', () => { q('ytcp-uploads-dialog').hidden = true; q('ytcp-video-share-dialog').hidden = true; });
</script></body></html>'''

TT_PAGE = r'''<!doctype html><html><head><meta charset="utf-8"><style>
[hidden]{display:none!important}
body{font:14px sans-serif;margin:0;padding:16px 16px 500px}
tiktok-cookie-banner{display:block}
.card{border:1px solid #ddd;padding:12px;margin:12px 0}
.Switch__content{position:relative;display:inline-block;width:36px;height:20px;background:#ccc;border-radius:10px}
.Switch__content[aria-checked=true]{background:#0be09b}
.Switch__input{position:absolute;inset:0;width:100%;height:100%;margin:0;opacity:0;cursor:pointer}
.public-DraftEditor-content{min-height:60px;border:1px solid #ccc;padding:6px;white-space:pre-wrap}
.status-wrapper .status-result[data-show]{display:none}
.status-wrapper .status-result[data-show=true]{display:flex}
.options-form{display:none}.options-form.open{display:block}
.backdrop{position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:2000;display:flex;align-items:center;justify-content:center}
.common-modal{background:#fff;padding:24px;width:540px}
.react-joyride__overlay{position:absolute;inset:0;height:3000px;z-index:1001;background:rgba(0,0,0,.5);pointer-events:auto}
#react-joyride-step-0{position:fixed;right:20px;bottom:20px;z-index:1101;background:#fff;padding:16px}
.Select__popover{position:absolute;left:16px;background:#fff;border:1px solid #ccc;z-index:900}
.select-option{padding:6px 12px;cursor:pointer}
</style></head><body>
<tiktok-cookie-banner><button id="decline">Decline optional cookies</button><button>Allow all</button></tiktok-cookie-banner>
<div class="card"><input type="file" accept="video/*" id="file"></div>
<div id="form" hidden>
  <div data-e2e="upload_status_container" class="card">
    <div class="info-status info" id="upStatus"><span id="upText">0MB/1MB</span></div>
    <div class="info-progress-num info" id="upNum">0%</div>
  </div>
  <div class="card"><div data-e2e="caption_container" class="caption-container">
    <div class="caption-editor"><div class="DraftEditor-root"><div class="DraftEditor-editorContainer">
      <div class="notranslate public-DraftEditor-content" contenteditable="true" role="combobox" id="editor"></div>
    </div></div></div>
    <div class="word-count"><span id="count">0</span><span>/</span><span id="limit">4000</span></div>
  </div></div>
  <div class="card">
    <div data-e2e="video_visibility_container" class="view-auth-container"><div class="Select__root">
      <button type="button" role="combobox" aria-haspopup="dialog" class="Select__trigger" id="privacy"><div class="Select__triggerInner"><div id="privacyText">Все</div></div></button>
    </div></div>
    <div class="headline-wrapper"><span class="headline">Загрузки в высоком качестве</span><div class="headline-switch" id="hd"></div></div>
    <div class="status-wrapper"><div class="status-result"><span>HD-разрешение по умолчанию при публикации из TikTok Studio</span></div></div>
    <div class="options-form" id="options">
      <div data-e2e="aigc_container" class="container"><span>Контент, сгенерированный ИИ</span><div class="switch" id="aigc"></div></div>
    </div>
    <div data-e2e="advanced_settings_container" class="more-collapse collapsed" id="more"><div class="more-btn"><span>Показать больше</span></div></div>
  </div>
  <div class="card" id="checks">
    <div class="copyright-check" id="musicBox" hidden>
      <div data-e2e="copyright_container" class="switch-wrap"><div class="switch-text"><span class="TUXText">Проверка авторских прав на музыку</span></div><span id="music"></span></div>
      <div class="status-wrapper" id="musicStatus"></div>
    </div>
    <div id="liteBox">
      <div class="headline-wrapper"><span class="headline">Быстрая проверка контента</span><div class="headline-switch" id="lite"></div></div>
      <div class="status-wrapper" id="liteStatus">
        <div data-show="true" class="status-result status-ready"><span>Мы проверим ваш контент на соответствие требованиям ленты «Рекомендации».</span></div>
        <div data-show="false" class="status-result status-checking"><span class="status-tip">Идет проверка. Это может занять около 10 минут. Проверка более длинных видео может занять больше времени.</span></div>
        <div data-show="false" class="status-result status-error"><span class="status-tip">Произошла ошибка. Повторите попытку позже.&nbsp;<span class="text-link" id="retry"><span>Повторить попытку</span></span></span></div>
        <div data-show="false" class="status-result status-warn"><span class="status-tip">На контент могут быть наложены ограничения. <span class="text-link"><span>Подробнее</span></span></span></div>
        <div data-show="false" class="status-result status-success"><span class="status-tip">Проблем не обнаружено.</span></div>
        <div data-show="false" class="status-result status-ready"><span>Достигнуто максимальное количество проверок на сегодня. Попробуйте еще раз завтра.</span></div>
        <div data-show="false" class="status-result status-ready"><span class="status-tip">Эта функция недоступна для аккаунтов государственных организаций.</span></div>
      </div>
    </div>
  </div>
  <button role="button" type="button" class="Button__root Button__root--type-primary" data-e2e="post_video_button" aria-disabled="true" data-disabled="true" disabled id="post">Опубликовать</button>
</div>
<div class="backdrop" id="autoCheck" hidden><div class="TUXModal common-modal common-modal-width--medium" role="dialog" aria-modal="true">
  <div class="common-modal-close"><div class="common-modal-close-icon" id="autoClose">×</div></div>
  <div class="common-modal-body"><div class="modal-title">Включить автоматическую проверку контента?</div>
    <div class="modal-form">
      <div class="modal-form-item"><label class="item-label"><div class="item-switch"><input type="checkbox" checked></div><span>Проверка авторских прав на музыку</span></label></div>
      <div class="modal-form-item"><label class="item-label"><div class="item-switch"><input type="checkbox" checked></div><span>Быстрая проверка контента</span></label></div>
    </div></div>
  <div class="common-modal-footer"><button type="button" class="Button__root Button__root--type-neutral" id="autoCancel">Отмена</button><button type="button" class="Button__root Button__root--type-primary" id="autoOn">Включить</button></div>
</div></div>
<div class="backdrop" id="aigcDialog" hidden><div class="TUXModal common-modal" role="dialog">
  <div class="common-modal-body"><div class="modal-content"><h2>Маркировка контента, созданного ИИ</h2><div class="modal-bullet"><span>Метку увидят зрители</span></div></div></div>
  <div class="common-modal-footer"><button type="button" class="Button__root Button__root--type-neutral" id="aigcNo">Не сейчас</button><button type="button" class="Button__root Button__root--type-primary" id="aigcOk">Включить</button></div>
</div></div>
<div class="backdrop" id="postDialog" hidden><div class="TUXModal common-modal common-modal-confirm-modal" role="dialog">
  <div class="common-modal-header">Продолжить публикацию?</div><div class="common-modal-body">Мы все еще проверяем ваше видео на наличие возможных проблем.</div>
  <div class="common-modal-footer"><button type="button" class="TUXButton TUXButton--secondary" id="postCancel">Отмена</button><button type="button" class="TUXButton TUXButton--primary" id="postNow">Опубликовать сейчас</button></div>
</div></div>
<div id="tour" hidden>
  <div id="react-joyride-step-0"><div class="__floater __floater__open"><div class="react-joyride__tooltip" role="alertdialog"><div class="tutorial-tooltip">
    <div class="tutorial-tooltip__title" id="tourTitle">Добавлены новые функции редактирования</div>
    <div class="tutorial-tooltip__footer"><button type="button" class="Button__root Button__root--type-primary" id="tourOk">Понятно</button></div>
  </div></div></div></div>
  <div id="react-joyride-portal"><div class="react-joyride__overlay" role="presentation"></div></div>
</div>
<div class="Select__popover" id="privacyList" hidden>
  <div class="select-option"><span>Все</span></div>
  <div class="select-option"><span><div>Друзья<div>Подписчики, на которых вы подписаны в ответ</div></div></span></div>
  <div class="select-option"><span>Только я</span></div>
</div>
<script>
// Макет страницы «Загрузить» TikTok Studio: та же вёрстка и то же поведение, что у настоящей формы.
// Сценарий задаётся параметрами адреса (см. тесты).
const q = s => document.querySelector(s), P = new URLSearchParams(location.search);
const num = (key, fallback) => (P.has(key) ? Number(P.get(key)) : fallback);
const state = {cookies: 'shown', file: '', size: 0, uploaded: false, uploadedAt: 0, posted: false, aigc: false, aigcAsked: false,
  autoCheck: P.get('modal') ? 'pending' : 'none', tours: 0, postClicks: 0, postNowShown: 0, pastes: 0};
const checks = {};

function makeSwitch(holder, checked, disabled, onChange) {
  holder.innerHTML = '<div class="Switch__root" data-layout="switch-root"><div class="Switch__content" aria-checked="false" data-state="unchecked" data-disabled="false">'
    + '<span data-part="thumb"></span><input role="switch" type="checkbox" aria-hidden="true" class="Switch__input" style="appearance:none"></div></div>';
  const root = holder.firstChild, box = root.firstChild, input = box.querySelector('input');
  const api = {
    get on() { return box.getAttribute('aria-checked') === 'true'; },
    set(value) { box.setAttribute('aria-checked', String(value)); box.dataset.state = value ? 'checked' : 'unchecked'; input.checked = value; },
    lock(value) { root.classList.toggle('Switch__root--disabled-true', value); box.dataset.disabled = String(value); input.disabled = value; },
  };
  input.addEventListener('click', event => { event.preventDefault(); if (!input.disabled) setTimeout(() => onChange(!api.on), 0); });
  api.set(checked); api.lock(disabled);
  return api;
}

function makeCheck(kind, holder, render, outcome) {
  const check = {kind, state: 'ready', attempts: 0, outcome};
  check.render = () => render(check);
  check.start = () => {
    if (!check.sw.on || !state.uploaded || check.state !== 'ready' || outcome === 'never') return;
    if (outcome === 'limit' || outcome === 'filtered') { check.state = outcome; if (outcome === 'limit') check.sw.lock(true); return check.render(); }
    check.state = 'checking'; check.render();
    if (outcome === 'stuck') return;
    check.timer = setTimeout(() => {
      check.attempts += 1;
      check.state = outcome === 'error' ? (check.attempts > 1 ? 'success' : 'error') : outcome;
      check.render();
    }, num('check', 1200));
  };
  check.sw = makeSwitch(holder, !!P.get('auto'), false, on => {
    if (outcome === 'dead') return;
    check.sw.set(on);
    clearTimeout(check.timer);
    check.state = 'ready'; check.render();
    if (on) check.start();
  });
  checks[kind] = check;
  check.render();
  return check;
}

const LITE = {ready: 0, checking: 1, error: 2, warn: 3, success: 4, limit: 5, filtered: 6};
if (P.get('checks') === '0') q('#checks').remove();
else {
  makeCheck('lite', q('#lite'), check => { [...q('#liteStatus').children].forEach((el, i) => el.setAttribute('data-show', String(i === LITE[check.state]))); },
    P.get('lite') || 'success');
  q('#retry').addEventListener('click', () => { const c = checks.lite; if (c.state === 'error') { c.state = 'ready'; c.render(); c.start(); } });
  if (P.get('music')) {
    q('#musicBox').hidden = false;
    const TEXT = {ready: 'Мы проверим, есть ли в видео запрещенная к использованию музыка.', checking: 'Идет проверка. Это займет около 30 секунд.',
      warn: 'Обнаружена музыка, защищенная авторским правом.', success: 'Проблем не обнаружено.'};
    makeCheck('music', q('#music'), check => {
      q('#musicStatus').innerHTML = '<div class="status-result status-' + check.state + '"><span class="status-tip">' + TEXT[check.state] + '</span></div>';
    }, P.get('musicres') || 'success');
  }
}
const hd = makeSwitch(q('#hd'), true, true, () => {});
const aigc = makeSwitch(q('#aigc'), false, false, on => {
  if (on && !state.aigcAsked) { state.aigcAsked = true; q('#aigcDialog').hidden = false; return; }
  aigc.set(on); state.aigc = on;
});
q('#aigcOk').addEventListener('click', () => { aigc.set(true); state.aigc = true; q('#aigcDialog').hidden = true; });
q('#aigcNo').addEventListener('click', () => { q('#aigcDialog').hidden = true; });
q('#more').addEventListener('click', () => { q('#options').classList.add('open'); q('#more').classList.remove('collapsed'); });

q('#decline').addEventListener('click', () => { state.cookies = 'declined'; q('tiktok-cookie-banner').remove(); });

// «Описание»: как Draft.js — понимает вставку из буфера, ввод с клавиатуры и insertText.
const editor = q('#editor');
const count = () => { q('#count').textContent = String(editor.innerText.trim().length); };
editor.addEventListener('input', count);
editor.addEventListener('paste', event => {
  event.preventDefault();
  if (P.get('paste') === '0' || document.activeElement !== editor) return;
  state.pastes += 1;
  document.execCommand('insertText', false, event.clipboardData.getData('text/plain'));
  count();
});

// «Кто может видеть эту публикацию»
q('#privacy').addEventListener('click', () => { q('#privacyList').hidden = !q('#privacyList').hidden; });
document.querySelectorAll('.select-option').forEach(option => option.addEventListener('click', () => {
  q('#privacyText').textContent = option.innerText.trim().split('\n')[0]; q('#privacyList').hidden = true;
}));

// Окна поверх формы
function autoAnswer(answer) {
  state.autoCheck = answer; q('#autoCheck').hidden = true;
  if (answer === 'on') Object.values(checks).forEach(check => { check.sw.set(true); check.start(); });
}
q('#autoOn').addEventListener('click', () => autoAnswer('on'));
q('#autoCancel').addEventListener('click', () => autoAnswer('cancel'));
q('#autoClose').addEventListener('click', () => autoAnswer('cancel'));
q('#tourOk').addEventListener('click', () => {
  state.tours += 1; q('#tour').hidden = true;
  if (state.tours < num('tour', 0)) setTimeout(() => { q('#tourTitle').textContent = 'Предпросмотр на телефоне'; q('#tour').hidden = false; }, 250);
});

// Загрузка файла
q('#file').addEventListener('change', event => {
  const file = event.target.files[0];
  state.file = file.name; state.size = file.size; q('#form').hidden = false;
  editor.textContent = file.name.replace(/\.[^.]+$/, ''); count();
  if (P.get('modal')) setTimeout(() => { q('#autoCheck').hidden = false; }, num('modalAt', 150));
  if (num('tour', 0)) setTimeout(() => { q('#tour').hidden = false; }, 100);
  const total = num('up', 1000), began = Date.now();
  const timer = setInterval(() => {
    const share = Math.min(1, (Date.now() - began) / total);
    q('#upNum').textContent = (share * 100).toFixed(2) + '%';
    if (share < 1) return;
    clearInterval(timer);
    if (P.get('upfail')) { q('#upStatus').className = 'info-status fail'; q('#upText').textContent = 'Загрузка остановлена'; return; }
    q('#upStatus').className = 'info-status success'; q('#upText').textContent = 'Загружено（1MB）'; q('#upNum').hidden = true;
    state.uploaded = true; state.uploadedAt = Date.now();
    if (P.get('reset')) { editor.textContent = file.name.replace(/\.[^.]+$/, ''); count(); }
    const post = q('#post'); post.disabled = false; post.setAttribute('aria-disabled', 'false'); post.dataset.disabled = 'false';
    Object.values(checks).forEach(check => check.start());
  }, 50);
});

// «Опубликовать»: пока идёт проверка, TikTok переспрашивает «Продолжить публикацию?»
const finished = () => Object.values(checks).every(check => check.state !== 'checking' && !(check.sw.on && check.state === 'ready'));
async function publish(by, skipped) {
  if (state.posted) return;
  state.posted = true;
  const result = {};
  Object.values(checks).forEach(check => { result[check.kind] = check.sw.on ? check.state : 'off'; });
  await fetch('/record', {method: 'POST', body: JSON.stringify({site: 'tiktok', by, skipped: !!skipped, caption: editor.innerText,
    privacy: q('#privacyText').textContent, hd: hd.on, checks: result, ...state})});
  location.href = '/tiktokstudio/content';
}
q('#post').addEventListener('click', () => {
  if (q('#post').disabled) return;
  state.postClicks += 1;
  const hidden = P.has('unknown') && Date.now() - state.uploadedAt < num('unknown', 0);
  const checking = Object.values(checks).some(check => check.state === 'checking');  // как в TikTok: спрашивает, только пока проверка идёт
  if (checking || hidden) { state.postNowShown += 1; q('#postDialog').hidden = false; return; }
  publish(P.get('user') ? 'user' : 'agent', false);
});
q('#postCancel').addEventListener('click', () => { q('#postDialog').hidden = true; });
q('#postNow').addEventListener('click', () => publish('agent', true));
if (P.get('user')) {
  const timer = setInterval(() => {
    if (!state.uploaded || !finished() || !Object.values(checks).every(check => check.sw.on)) return;
    clearInterval(timer); setTimeout(() => q('#post').click(), num('userAt', 600));
  }, 200);
}
</script></body></html>'''


class Site(BaseHTTPRequestHandler):
    records = []

    def log_message(self, *args):
        pass

    def send(self, code, body, ctype='text/html; charset=utf-8', headers=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/yt/studio':
            return self.send(200, '<html><body><div id="entity-name">Мой канал</div></body></html>')
        if path == '/yt/nochannel':
            return self.send(200, '<html><body><div id="create-channel-button">Create channel</div></body></html>')
        if path == '/yt/upload':
            return self.send(200, YT_PAGE)
        if path == '/tt/upload':
            return self.send(200, TT_PAGE)
        if path == '/tt/account':
            return self.send(200, json.dumps({'data': {'username': 'story'}}), 'application/json')
        if path in ('/expired', '/consent'):
            target = '/login' if path == '/expired' else '/consent.google.com/'
            return self.send(302, '', headers={'Location': target})
        if path in ('/login', '/consent.google.com/', '/tiktokstudio/content'):
            return self.send(200, '<html><body>page</body></html>')
        self.send(404, 'nope')

    def do_POST(self):
        length = int(self.headers.get('Content-Length') or 0)
        Site.records.append(json.loads(self.rfile.read(length) or b'{}'))
        self.send(200, '{}', 'application/json')


class Api:
    server, key = 'http://127.0.0.1:1', 'key'

    def __init__(self):
        self.posts = []

    def json(self, method, path, body, timeout=20):
        self.posts.append((path, body))
        return {'ok': True, 'cancel': False}


class Reporter:
    cancelled = False

    def __init__(self):
        self.messages = []

    def set(self, message=None, progress=None):
        if message:
            self.messages.append(message)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = {'browser': BROWSER, 'browserArgs': ['--no-sandbox'], 'publishHeadless': True,
                       'profiles': str(self.tmp / 'profiles')}
        patcher = patch.object(agent, 'HERE', self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)


class OfflineTests(Base):
    def test_selectors_can_be_overridden_without_new_agent(self):
        (self.tmp / 'selectors.json').write_text(json.dumps({'tiktok': {'post': ['#new-post']}}), encoding='utf-8')
        merged = agent.selectors('tiktok')
        self.assertEqual(merged['post'], ['#new-post'])
        self.assertEqual(merged['caption'], agent.SELECTORS['tiktok']['caption'])
        (self.tmp / 'selectors.json').write_text('{broken', encoding='utf-8')
        self.assertEqual(agent.selectors('youtube'), agent.SELECTORS['youtube'])

    def test_no_profile_means_not_logged_in(self):
        result = agent.check('tiktok', self.config)
        self.assertEqual(result['state'], 'none')

    def test_logout_deletes_profile_with_session(self):
        profile = agent.profile_dir('youtube', self.config)
        (profile / 'Default').mkdir(parents=True)
        (profile / 'Default' / 'Cookies').write_bytes(b'secret')
        self.assertEqual(agent.logout('youtube', self.config)['state'], 'none')
        self.assertFalse(profile.exists())

    def test_login_opens_plain_browser_window_with_own_profile(self):
        log = self.tmp / 'args.txt'
        fake = self.tmp / 'fake-browser'
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{log}"\n', encoding='utf-8')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        config = dict(self.config, browser=str(fake))
        with patch.object(agent, 'check', return_value={'state': 'ok', 'account': '@story', 'message': ''}) as checked:
            result = agent.login('tiktok', config, Reporter())
        self.assertEqual(result['state'], 'ok')
        checked.assert_called_once()
        args = log.read_text(encoding='utf-8').split('\n')
        self.assertIn(f'--user-data-dir={agent.profile_dir("tiktok", config)}', args)
        self.assertIn(agent.SITES['tiktok']['login'], args)
        self.assertFalse([a for a in args if 'remote-debugging' in a or 'enable-automation' in a])

    def test_unfinished_login_is_explained(self):
        fake = self.tmp / 'fake-browser'
        fake.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        with patch.object(agent, 'check', return_value={'state': 'expired', 'message': 'x'}):
            result = agent.login('youtube', dict(self.config, browser=str(fake)), Reporter())
        self.assertIn('Вход не завершён', result['message'])

    def test_command_reports_final_state(self):
        api = Api()
        profile = agent.profile_dir('tiktok', self.config)
        profile.mkdir(parents=True)
        result = agent.handle(api, {'kind': 'logout', 'id': 'c1', 'platform': 'tiktok'}, self.config)
        self.assertEqual(result['state'], 'none')
        self.assertEqual(api.posts[-1], ('/api/agent/publish/command/c1', {**result, 'final': True}))
        self.assertIsNone(agent.handle(api, {'kind': 'hack', 'platform': 'tiktok'}, self.config))

    def test_missing_pc_file_is_clear_error(self):
        api = Api()
        task = {'kind': 'publish', 'jid': 'j1', 'platform': 'tiktok', 'source': {'kind': 'pc', 'path': str(self.tmp / 'gone.mp4')}}
        result, failure = agent.publish(api, task, self.config)
        self.assertIsNone(result)
        self.assertIn('Файл не найден', failure['message'])
        self.assertEqual(api.posts[-1][0], '/api/agent/publish/j1/tiktok/fail')


@unittest.skipUnless(BROWSER, 'Chromium не найден')
class BrowserTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(('127.0.0.1', 0), Site)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.http.server_port}'
        cls.videos = Path(tempfile.mkdtemp())
        cls.video = cls.videos / 'story.mp4'
        if FFMPEG:
            subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=108x192:rate=30', '-f', 'lavfi',
                            '-i', 'sine=frequency=440:sample_rate=48000', '-t', '6', '-c:v', 'libx264', '-preset', 'ultrafast',
                            '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(cls.video)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        shutil.rmtree(cls.videos, ignore_errors=True)

    def setUp(self):
        super().setUp()
        Site.records.clear()
        sites = {'youtube': dict(agent.SITES['youtube'], check=self.base + '/yt/studio', upload=self.base + '/yt/upload'),
                 'tiktok': dict(agent.SITES['tiktok'], check=self.base + '/tt/upload', upload=self.base + '/tt/upload',
                                account=self.base + '/tt/account')}
        patcher = patch.dict(agent.SITES, sites)
        patcher.start()
        self.addCleanup(patcher.stop)
        agent.profile_dir('youtube', self.config).mkdir(parents=True)
        agent.profile_dir('tiktok', self.config).mkdir(parents=True)

    def site(self, platform, **change):
        agent.SITES[platform] = dict(agent.SITES[platform], **change)

    def task(self, platform, **extra):
        task = {'kind': 'publish', 'jid': 'j' + platform, 'platform': platform, 'confirm': 'auto', 'duration': 6.0,
                'source': {'kind': 'pc', 'path': str(self.video), 'name': 'story.mp4'}, 'shortsMax': 180.0, 'trim': None}
        if platform == 'youtube':
            task.update(title='История про кота', description='Описание\n\n#Shorts', privacy='unlisted', madeForKids=False)
        else:
            task.update(caption='История #кот', privacy='self', aigc=True)
        task.update(extra)
        return task

    def test_check_reads_live_sessions(self):
        self.assertEqual(agent.check('youtube', self.config), {'state': 'ok', 'account': 'Мой канал', 'message': ''})
        self.assertEqual(agent.check('tiktok', self.config)['account'], '@story')

    def test_check_detects_expired_session_consent_and_missing_channel(self):
        self.site('tiktok', check=self.base + '/expired')
        self.assertEqual(agent.check('tiktok', self.config)['state'], 'expired')
        self.site('youtube', check=self.base + '/consent')
        result = agent.check('youtube', self.config)
        self.assertEqual(result['state'], 'expired')
        self.assertIn('cookies', result['message'])
        self.site('youtube', check=self.base + '/yt/nochannel')
        result = agent.check('youtube', self.config)
        self.assertEqual(result['state'], 'error')
        self.assertIn('нет канала', result['message'])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_youtube_gets_trimmed_short(self):
        api = Api()
        task = self.task('youtube', shortsMax=4.0, trim={'keep': 3.9, 'fade': 0.3})
        result, failure = agent.publish(api, task, self.config)
        self.assertIsNone(failure)
        self.assertEqual(result['url'], agent.SHORTS_URL + 'abc123XYZ')
        record = Site.records[-1]
        self.assertEqual((record['file'], record['kids'], record['privacy']), ('youtube-shorts.mp4', 'VIDEO_MADE_FOR_KIDS_NOT_MFK', 'UNLISTED'))
        self.assertEqual(record['title'].strip(), 'История про кота')
        self.assertIn('#Shorts', record['description'])
        self.assertLess(record['size'], self.video.stat().st_size)
        self.assertEqual(api.posts[-1][0], '/api/agent/publish/jyoutube/youtube/done')
        self.assertFalse((self.tmp / 'publish-work' / 'jyoutube').exists(), 'Временные файлы удалены')

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_long_video_without_trim_is_refused_for_shorts(self):
        result, failure = agent.publish(Api(), self.task('youtube', shortsMax=4.0), self.config)
        self.assertIn('включите обрезку', failure['message'])
        self.assertEqual(Site.records, [])

    def tiktok(self, query='', **extra):
        """Публикация на макете TikTok Studio со сценарием из параметров адреса."""
        self.site('tiktok', upload=self.base + '/tt/upload' + ('?' + query if query else ''))
        api = Api()
        result, failure = agent.publish(api, self.task('tiktok', **extra), self.config)
        return api, result, failure, (Site.records[-1] if Site.records else None)

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_gets_whole_file_and_settings(self):
        caption = 'Продолжение на 300 лайков! 🔥\n\nВторая строка\n#история #кот'
        api, result, failure, record = self.tiktok(caption=caption)
        self.assertIsNone(failure)
        self.assertEqual((record['file'], record['size']), ('story.mp4', self.video.stat().st_size))
        self.assertEqual((record['by'], record['privacy'], record['aigc'], record['cookies']), ('agent', 'Только я', True, 'declined'))
        self.assertEqual(record['caption'].split(), caption.split(), 'Имя файла заменено описанием целиком')
        self.assertIn('\n', record['caption'].strip(), 'Абзацы описания сохранены')
        self.assertTrue(record['hd'], 'Загрузка в высоком качестве включена')
        self.assertEqual((result['account'], result['url'], result['manual']), ('@story', agent.TIKTOK_URL + 'story', False))
        self.assertEqual(api.posts[-1][0], '/api/agent/publish/jtiktok/tiktok/done')

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_closes_popups_that_blocked_the_caption(self):
        """Тот самый сбой: окно «Включить автоматическую проверку контента?» и подсказки перехватывали клик по описанию."""
        api, result, failure, record = self.tiktok('modal=1&tour=2&music=1', privacy='everyone')
        self.assertIsNone(failure)
        self.assertEqual((record['autoCheck'], record['tours']), ('on', 2))
        self.assertEqual(record['caption'].strip(), 'История #кот')
        self.assertEqual((record['by'], record['skipped'], record['privacy']), ('agent', False, 'Все'))

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_turns_on_every_check_and_waits_for_the_result(self):
        for query, expected in (('', {'lite': 'success'}), ('music=1', {'music': 'success', 'lite': 'success'})):
            with self.subTest(query=query):
                Site.records.clear()
                api, result, failure, record = self.tiktok(query + '&check=2500')
                self.assertIsNone(failure)
                self.assertEqual(record['checks'], expected, 'Все проверки включены и закончены до публикации')
                self.assertEqual((record['skipped'], record['postNowShown'], record['postClicks']), (False, 0, 1))
                self.assertIn('пройден', result['note'])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_never_posts_around_a_running_check(self):
        """TikTok ещё ведёт проверку, которой агент не видит: «Продолжить публикацию?» → «Отмена» и новая попытка."""
        with patch.object(agent, 'POST_RECHECK', 1):
            api, result, failure, record = self.tiktok('unknown=12000&check=300')
        self.assertIsNone(failure)
        self.assertGreaterEqual(record['postNowShown'], 1)
        self.assertEqual((record['by'], record['skipped']), ('agent', False))

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_check_problem_is_left_to_the_user(self):
        with patch.object(agent, 'MANUAL_TIMEOUT', 4):
            api, result, failure, record = self.tiktok('lite=warn')
        self.assertIsNone(result)
        self.assertIsNone(record, 'С замечаниями TikTok агент сам не публикует')
        self.assertIn('замечания', failure['message'])
        self.assertIn('ограничения', failure['message'])
        Site.records.clear()
        api, result, failure, record = self.tiktok('lite=warn&user=1&userAt=6000')
        self.assertIsNone(failure)
        self.assertEqual((record['by'], result['manual']), ('user', True))
        self.assertIn('Замечания TikTok', result['note'])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_check_error_is_retried_and_limit_is_reported(self):
        api, result, failure, record = self.tiktok('lite=error&check=600')
        self.assertIsNone(failure)
        self.assertEqual(record['checks'], {'lite': 'success'}, '«Повторить попытку» нажата')
        Site.records.clear()
        api, result, failure, record = self.tiktok('lite=limit&music=1')
        self.assertIsNone(failure)
        self.assertEqual(record['checks'], {'music': 'success', 'lite': 'limit'})
        self.assertIn('недоступна', result['note'])
        self.assertIn('1 из 2', result['note'])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_check_that_cannot_run_does_not_block_publication(self):
        for outcome, state in (('never', 'ready'), ('dead', 'off')):
            with self.subTest(outcome=outcome), patch.object(agent, 'CHECK_START', 2):
                Site.records.clear()
                api, result, failure, record = self.tiktok(f'lite={outcome}&music=1')
                self.assertIsNone(failure)
                self.assertEqual(record['checks'], {'music': 'success', 'lite': state})
                self.assertIn('не запустилась', result['note'])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_stuck_check_is_not_published(self):
        with patch.object(agent, 'CHECKS_TIMEOUT', 5):
            api, result, failure, record = self.tiktok('lite=stuck')
        self.assertIsNone(record)
        self.assertIn('не закончил проверку', failure['message'])
        self.assertTrue(list((self.tmp / 'publish-debug').glob('tiktok-*.html')), 'Страница на момент ошибки сохранена')

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_page_without_checks_and_with_automatic_checks(self):
        with patch.object(agent, 'CHECKS_APPEAR', 1):
            api, result, failure, record = self.tiktok('checks=0')
        self.assertIsNone(failure)
        self.assertEqual((record['by'], record['checks'], result['note']), ('agent', {}, ''))
        Site.records.clear()
        api, result, failure, record = self.tiktok('auto=1&music=1')
        self.assertIsNone(failure)
        self.assertEqual(record['checks'], {'music': 'success', 'lite': 'success'})

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_caption_survives_late_popup_and_form_reset(self):
        """Окно всплыло позже, вставка из буфера не сработала, а после загрузки форма вернула имя файла."""
        caption = 'Длинное описание истории про кота\n#кот #история'
        api, result, failure, record = self.tiktok('modal=1&modalAt=900&paste=0&reset=1&up=1500', caption=caption)
        self.assertIsNone(failure)
        self.assertEqual(record['caption'].split(), caption.split())
        self.assertEqual(record['pastes'], 0)

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_long_caption_is_cut_to_the_limit_of_the_page(self):
        caption = ('слово ' * 900).strip()
        api, result, failure, record = self.tiktok(caption=caption)
        self.assertIsNone(failure)
        self.assertLessEqual(len(record['caption'].strip()), 4000)
        self.assertTrue(record['caption'].strip().startswith('слово слово'))
        self.assertIn('сокращено до 4000', result['note'])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_tiktok_failed_upload_is_reported(self):
        api, result, failure, record = self.tiktok('upfail=1')
        self.assertIsNone(record)
        self.assertIn('остановил загрузку', failure['message'])

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_manual_mode_leaves_post_button_to_user(self):
        api, result, failure, record = self.tiktok('user=1&music=1', confirm='manual')
        self.assertIsNone(failure)
        self.assertTrue(result['manual'])
        self.assertEqual((record['by'], record['checks']), ('user', {'music': 'success', 'lite': 'success'}))

    @unittest.skipUnless(FFMPEG, 'ffmpeg не установлен')
    def test_expired_session_is_reported_with_screenshot(self):
        self.site('tiktok', upload=self.base + '/expired')
        api = Api()
        result, failure = agent.publish(api, self.task('tiktok'), self.config)
        self.assertIsNone(result)
        self.assertEqual(failure['reason'], 'login')
        path, body = api.posts[-1]
        self.assertEqual(path, '/api/agent/publish/jtiktok/tiktok/fail')
        self.assertEqual(base64.b64decode(body['screenshot'])[:3], b'\xff\xd8\xff')


if __name__ == '__main__':
    unittest.main()
