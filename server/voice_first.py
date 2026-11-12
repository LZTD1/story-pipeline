"""«Сначала озвучка»: черновик реплик части и звук, приложенный к анимациям.

Три слоя текста не зависят друг от друга:
  * реплика (cue.text) — то, что видит зритель: субтитры и бриф анимации;
  * озвучка (cue.speech) — необязательная транскрипция для синтеза речи. Если она
    задана, голос читает её, а субтитры и реплика остаются прежними; reset() возвращает
    озвучку к тексту реплик;
  * субтитры — свои строки на шаге «Субтитры» (по умолчанию из текста реплик).

Анимация хранит собственную копию звука. Как только черновик снова полностью озвучен
(после правки реплики, транскрипции, голоса или скорости), sync() переносит новый звук
во все анимации части и строит карту времени: сцены растягиваются или сжимаются под
новую длину реплик, поэтому перегенерировать ролик не нужно."""
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile

import speech_speed

LANGS = ('ru', 'en')
LANG_NAMES = {'ru': 'русские', 'en': 'английские'}
GAP = 0.15   # пауза между репликами черновика
TAIL = 0.35  # хвост после последней реплики
DURATION = re.compile(r'\bconst\s+DUR\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*;')


def settings(api, sid):
    row = api.story_row(sid)
    if not row:
        raise ValueError('Проект не найден')
    return json.loads(row['settings_json'])


def save(api, sid, value):
    api.store.x('UPDATE stories SET settings_json=?,updated_at=? WHERE id=?',
                (json.dumps(value, ensure_ascii=False), api.now(), sid))


def check_lang(value):
    """Язык озвучки: русский черновик хранится как раньше, английский — рядом, под ключом «часть:en»."""
    if value in (None, ''):
        return 'ru'
    if value not in LANGS:
        raise ValueError('Неизвестный язык озвучки')
    return value


def dkey(item, lang='ru'):
    """Ключ словарей истории: speechDrafts, speechSnapshots, voiceAssignments, cueTexts, speechTimelines…"""
    return str(item) if lang == 'ru' else f'{item}:{lang}'


def languages(state):
    """Языки, отмеченные галочками на шаге «Озвучка»; по умолчанию — только русский."""
    chosen = [lang for lang in LANGS if lang in (state.get('speechLanguages') or [])]
    return chosen or ['ru']


def voice_first_animation(state, aid):
    """Ролик собран под озвучку хотя бы одного языка — новая озвучка любого языка переносится в него сама."""
    snapshots = state.get('speechSnapshots', {})
    return any(snapshots.get(dkey(aid, lang)) for lang in LANGS)


def align_translation(ru, en):
    """Английский черновик повторяет реплики русского: те же ключи и порядок. Реплика, у которой
    поменялся русский текст (или которой ещё нет), помечается untranslated и ждёт перевода."""
    old = {c['key']: c for c in en.get('cues', [])}
    cues = []
    for source in ru.get('cues', []):
        prev = old.get(source['key'])
        if prev and prev.get('src') == source['text'] and (prev.get('text') or '').strip():
            cues.append(prev)
            continue
        cue = dict(key=source['key'], text=(prev or {}).get('text', ''), start=0, end=0, src=source['text'], untranslated=True)
        cues.append(cue)
    keys = {c['key'] for c in cues}
    changed = [c['key'] for c in cues] != [c['key'] for c in en.get('cues', [])] or any(c.get('untranslated') for c in cues)
    en['cues'] = cues
    en['assign'] = {k: v for k, v in (en.get('assign') or {}).items() if k in keys}
    en['tracks'] = {k: v for k, v in (en.get('tracks') or {}).items() if k in keys}
    return changed


def fingerprint(draft):
    return hashlib.sha256(json.dumps({k: draft.get(k) for k in ('cues', 'assign', 'tracks')},
                                    sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def speech_text(cue):
    """Текст, который читает голос: транскрипция, если задана, иначе сама реплика."""
    value = cue.get('speech')
    return value if isinstance(value, str) and value.strip() else cue.get('text', '')


def voiced(draft):
    """[(cue, track)], если все реплики озвучены актуальным текстом и голосом, иначе None."""
    pairs = []
    for cue in draft.get('cues', []):
        if cue.get('untranslated'):
            return None  # английская реплика ещё не переведена
        track = draft.get('tracks', {}).get(cue['key']) or {}
        length = track.get('duration')
        if (track.get('text') != speech_text(cue) or track.get('voice') != draft.get('assign', {}).get(cue['key']) or
                isinstance(length, bool) or not isinstance(length, (int, float)) or not math.isfinite(length) or length <= 0):
            return None
        pairs.append((cue, track))
    return pairs or None


def duration(audio):
    # На Windows открытый NamedTemporaryFile нельзя прочитать другой программе (ffprobe получает «Permission denied»),
    # поэтому звук пишется во временную папку, и файл закрывается до запуска ffprobe.
    with tempfile.TemporaryDirectory(prefix='story-tts-') as folder:
        path = os.path.join(folder, 'speech.mp3')
        with open(path, 'wb') as file:
            file.write(audio)
        result = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries',
                                         'format=duration', '-of', 'default=nw=1:nk=1', path], timeout=30)
    value = float(result)
    if not 0 < value < 3600:
        raise ValueError('Не удалось определить длительность озвучки')
    return value


def script_hash(body):
    return hashlib.sha256(' '.join(str(body or '').split()).encode()).hexdigest()[:16]


def cues_from_script(api, body):
    return [dict(key=f'c{i+1}', text=text, start=0, end=0) for i, text in enumerate(api.split_cues(body))]


def script_changed(api, sid, part, draft):
    """Сценарий части поменялся после того, как из него собрали реплики."""
    source = api.latest_final(sid, part)
    if not source or not draft.get('cues'):
        return False
    if draft.get('source'):
        return draft['source'] != script_hash(source['body'])
    # Старые черновики без отметки: сравниваем сам текст реплик со сценарием.
    flat = lambda items: ''.join(''.join(items).split())
    return flat(c['text'] for c in draft['cues']) != flat(api.split_cues(source['body']))


def snapshot(api, sid, part):
    """Тайминги для анимации под озвучку. Если отмечены оба языка, длительность каждой реплики —
    среднее русской и английской озвучки; если один — его озвучка. Каждый язык затем получает
    свою карту времени (attach), поэтому ролик подстраивается под голос любого языка."""
    state = settings(api, sid)
    langs = languages(state)
    voiced_langs = {}
    for lang in langs:
        draft = state.get('speechDrafts', {}).get(dkey(part, lang), {})
        label = '' if langs == ['ru'] else f' ({LANG_NAMES[lang]} реплики)'
        if not draft.get('cues'):
            raise ValueError('Сначала подготовьте и озвучьте реплики' + label)
        pairs = voiced(draft)
        if not pairs:
            raise ValueError('Сначала озвучьте все актуальные реплики выбранной части' + label)
        for cue, track in pairs:
            row = api.store.one('SELECT id FROM voicetracks WHERE id=? AND story_id=? AND part=? AND voice_id=? AND raw=? AND ok=1',
                                (track['id'], sid, part, track['voice'], track['text']))
            if not row:
                raise ValueError('Аудиодорожка не найдена. Повторите озвучку' + label)
        voiced_langs[lang] = (draft, pairs)
    keys = [cue['key'] for cue, _ in voiced_langs[langs[0]][1]]
    if any([cue['key'] for cue, _ in item[1]] != keys for item in voiced_langs.values()):
        raise ValueError('Английские реплики не совпадают с русскими. Откройте вкладку English на шаге «Озвучка» — '
                         'перевод подстроится под русские реплики — и озвучьте изменённые')
    # Текст реплик анимации — русский (на нём написан сценарий); английский идёт в субтитры английского ролика.
    ru = {c['key']: c for c in state.get('speechDrafts', {}).get(dkey(part, 'ru'), {}).get('cues', [])}
    cues, elapsed = [], 0.0
    for index, key in enumerate(keys):
        length = sum(float(item[1][index][1]['duration']) for item in voiced_langs.values()) / len(voiced_langs)
        first = voiced_langs[langs[0]][1][index][0]
        text = (ru.get(key) or {}).get('text') or first['text']
        end = elapsed + length
        cues.append(dict(key=key, text=text, start=round(elapsed, 6), end=round(end, 6)))
        elapsed = end + GAP
    voices = {lang: {'fingerprint': fingerprint(draft),
                     'cues': [dict(key=cue['key'], text=cue['text'], **({'speech': cue['speech']} if speech_text(cue) != cue['text'] else {}))
                              for cue, _ in pairs],
                     'tracks': [dict(track, key=cue['key']) for cue, track in pairs]}
              for lang, (draft, pairs) in voiced_langs.items()}
    mark = voices[langs[0]]['fingerprint'] if len(langs) == 1 else hashlib.sha256(
        '|'.join(f'{lang}:{voices[lang]["fingerprint"]}' for lang in langs).encode()).hexdigest()
    return dict(cues=cues, tracks=voices[langs[0]]['tracks'], duration=round(elapsed + TAIL, 6), fingerprint=mark,
                languages=langs, voices=voices)


def attach(api, sid, aid, snapshot):
    """Copy audio bytes to the new animation; later draft edits cannot alter it.

    Каждый язык снимка получает свою копию звука, назначения голосов и — если ролик собран под
    среднюю длительность двух языков — свою карту времени (сцены растягиваются под этот голос)."""
    state = settings(api, sid)
    voices = snapshot.get('voices') or {'ru': {'tracks': snapshot['tracks'], 'fingerprint': snapshot['fingerprint']}}
    base = snapshot['cues']
    for lang, item in voices.items():
        key = dkey(aid, lang)
        assign, pairs = {}, []
        texts = {c['key']: c for c in item.get('cues') or []}
        for track in item['tracks']:
            row = api.store.one('SELECT * FROM voicetracks WHERE id=? AND story_id=?', (track['id'], sid))
            audio = api.store.one('SELECT audio FROM voice_audio WHERE track_id=?', (row['id'],))
            if not audio:
                raise ValueError('Аудио снимка не найдено')
            cur = api.store.x('INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,created_at,lang) VALUES (?,?,?,?,?,?,?,?,?,1,?,?)',
                              (sid, row['part'], aid, track['key'], row['voice_id'], row['model'], row['stressed'], row['raw'], row['bytes'], api.now(), lang))
            api.store.x('INSERT INTO voice_audio(track_id,audio) VALUES (?,?)', (cur.lastrowid, audio['audio']))
            assign[track['key']] = track['voice']
            pairs.append((texts.get(track['key']) or {'key': track['key'], 'text': next((c['text'] for c in base if c['key'] == track['key']), '')}, track))
        state.setdefault('voiceAssignments', {})[key] = assign
        state.setdefault('speechSnapshots', {})[key] = item['fingerprint']
        if lang != 'ru' and texts:
            # Субтитры и реплики английского ролика — английский текст.
            state.setdefault('cueTexts', {})[key] = {k: c['text'] for k, c in texts.items()}
            speech = {k: c['speech'] for k, c in texts.items() if c.get('speech')}
            if speech:
                state.setdefault('cueSpeech', {})[key] = speech
        plan = timeline(base, snapshot['duration'], pairs, [[i] for i in range(len(pairs))]) if len(pairs) == len(base) else None
        if plan and not identity(base, plan):
            state.setdefault('speechTimelines', {})[key] = plan
    save(api, sid, state)


def animation_base(api, html):
    """Реплики и длительность, под которые собран ролик (CUES и DUR внутри HTML)."""
    cues = api.extract_cues(html or '')
    match = DURATION.search(html or '')
    duration = float(match[1]) if match else (cues[-1]['end'] + GAP + TAIL if cues else 0.0)
    return cues, duration


def mapping(base, cues):
    """Реплики анимации → группы реплик черновика. Разбитая реплика K → K, K_split1, …"""
    base_keys, keys = [c['key'] for c in base], [c['key'] for c in cues]
    if base_keys == keys:
        return [[i] for i in range(len(keys))]
    known, groups, j = set(base_keys), [], 0
    for key in base_keys:
        group = []
        while j < len(keys) and (keys[j] == key or (keys[j].startswith(key + '_split') and keys[j] not in known)):
            group.append(j)
            j += 1
        if not group:
            break
        groups.append(group)
    if len(groups) == len(base_keys) and j == len(keys):
        return groups
    if len(base_keys) == len(keys):
        return [[i] for i in range(len(keys))]  # реплики собраны заново, но их столько же
    return None


def timeline(base, duration, pairs, groups):
    """Новые тайминги реплик и карта времени old→new для ролика, собранного под прежнюю озвучку.

    Каждая реплика анимации растягивается/сжимается под новую длину своей озвучки;
    паузы между репликами и хвост ролика сохраняются."""
    cues, segments = [], []
    prev_old = prev_new = 0.0
    for item, group in zip(base, groups):
        if not item['start'] >= prev_old - 1e-6 or not item['end'] > item['start']:
            return None
        start = prev_new + max(0.0, item['start'] - prev_old)
        moment = start
        for n, index in enumerate(group):
            cue, track = pairs[index]
            if n:
                moment += GAP
            end = moment + float(track['duration'])
            cues.append({'key': cue['key'], 'text': cue['text'], 'start': round(moment, 6), 'end': round(end, 6)})
            moment = end
        segments.append({'oldStart': item['start'], 'oldEnd': item['end'], 'start': round(start, 6), 'end': round(moment, 6)})
        prev_old, prev_new = item['end'], moment
    total = prev_new + max(0.0, duration - prev_old)
    if not total <= 3600:
        return None
    return {'cues': cues, 'map': segments, 'duration': round(total, 6)}


def identity(base, plan):
    return ([c['key'] for c in base] == [c['key'] for c in plan['cues']] and
            all(abs(s['start'] - s['oldStart']) < 1e-6 and abs(s['end'] - s['oldEnd']) < 1e-6 for s in plan['map']))


SYNC_STRUCTURE = ('Реплик стало больше или меньше, чем в этой версии анимации: перенести новую озвучку нельзя. '
                  'Создайте анимацию заново под новую озвучку.')


def sync(api, sid, part, only=None, lang='ru'):
    """Переносит полностью озвученный черновик части (языка lang) во все анимации, собранные под озвучку.

    Возвращает {'synced': [id], 'errors': {id: текст}, 'outdated': [id]}: outdated — анимации,
    которые ждут, пока все изменённые реплики будут озвучены."""
    result = {'synced': [], 'errors': {}, 'outdated': []}
    with api.store.lock:
        state = settings(api, sid)
        draft = state.get('speechDrafts', {}).get(dkey(part, lang))
        snapshots = state.get('speechSnapshots', {})
        if not draft:
            return result
        mark = fingerprint(draft)
        # Ролики, собранные под озвучку любого языка: язык, добавленный позже, переносится в них так же.
        ids = [row['id'] for row in api.store.q('SELECT id FROM animations WHERE story_id=? AND part=? ORDER BY id', (sid, part))
               if voice_first_animation(state, row['id']) and snapshots.get(dkey(row['id'], lang)) != mark
               and (only is None or row['id'] in only)]
        if not ids:
            return result
        anims = [api.store.one('SELECT id,html FROM animations WHERE id=?', (aid,)) for aid in ids]
        pairs = voiced(draft)
        if not pairs:
            result['outdated'] = [row['id'] for row in anims]
            return result
        sources = {}
        for cue, track in pairs:
            row = api.store.one('SELECT * FROM voicetracks WHERE id=? AND story_id=? AND part=? AND ok=1', (track['id'], sid, part))
            audio = api.store.one('SELECT audio FROM voice_audio WHERE track_id=?', (track['id'],)) if row else None
            if not audio:
                result['outdated'] = [row['id'] for row in anims]
                for anim in anims:
                    result['errors'][anim['id']] = f'Нет аудио реплики «{cue["text"][:40]}». Озвучьте её заново.'
                break
            sources[cue['key']] = (row, bytes(audio['audio']))
        errors = state.setdefault('speechSyncErrors', {})
        if result['errors']:
            errors.update({dkey(k, lang): v for k, v in result['errors'].items()})
            save(api, sid, state)
            return result
        for anim in anims:
            aid = dkey(anim['id'], lang)
            base, length = animation_base(api, anim['html'])
            groups = mapping(base, [cue for cue, _ in pairs]) if base else None
            plan = timeline(base, length, pairs, groups) if groups else None
            if not plan:
                errors[aid] = SYNC_STRUCTURE
                result['errors'][anim['id']] = SYNC_STRUCTURE
                result['outdated'].append(anim['id'])
                continue
            api.store.x('DELETE FROM voicetracks WHERE story_id=? AND anim_id=? AND lang=?', (sid, anim['id'], lang))
            assign = {}
            for cue, track in pairs:
                row, audio = sources[cue['key']]
                cur = api.store.x('INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,created_at,lang) VALUES (?,?,?,?,?,?,?,?,?,1,?,?)',
                                  (sid, part, anim['id'], cue['key'], row['voice_id'], row['model'], row['stressed'], row['raw'], len(audio), api.now(), lang))
                api.store.x('INSERT INTO voice_audio(track_id,audio) VALUES (?,?)', (cur.lastrowid, audio))
                assign[cue['key']] = track['voice']
            state.setdefault('voiceAssignments', {})[aid] = assign
            state.setdefault('cueTexts', {})[aid] = {cue['key']: cue['text'] for cue, _ in pairs}
            speech = {cue['key']: cue['speech'] for cue, _ in pairs if speech_text(cue) != cue['text']}
            if speech:
                state.setdefault('cueSpeech', {})[aid] = speech
            else:
                state.get('cueSpeech', {}).pop(aid, None)
            if identity(base, plan):
                state.get('speechTimelines', {}).pop(aid, None)
            else:
                state.setdefault('speechTimelines', {})[aid] = plan
            state.setdefault('speechSnapshots', {})[aid] = mark
            errors.pop(aid, None)
            result['synced'].append(anim['id'])
        save(api, sid, state)
    if result['synced']:
        print(f'[{api.now()}] speech synced story={sid} part={part} lang={lang} animations={result["synced"]}', flush=True)
    return result


def restore_candidates(api, sid, part, draft, keys, lang='ru'):
    """Прежняя озвучка исходного текста реплик (из истории черновика) — без новой генерации."""
    found = []
    for cue in draft['cues']:
        if keys is not None and cue['key'] not in keys:
            continue
        voice, track = draft['assign'].get(cue['key']), draft['tracks'].get(cue['key']) or {}
        if not voice or (track.get('text') == cue['text'] and track.get('voice') == voice):
            continue
        row = api.store.one('SELECT id,model FROM voicetracks WHERE story_id=? AND part=? AND anim_id IS NULL AND voice_id=? '
                            'AND raw=? AND ok=1 AND lang=? ORDER BY id DESC LIMIT 1', (sid, part, voice, cue['text'], lang))
        if row:
            found.append({'key': cue['key'], 'id': row['id'], 'model': row['model'], 'voice': voice, 'text': cue['text']})
    return found


def reset(api, sid, part, keys, lang='ru'):
    """Сбрасывает транскрипции: голос снова читает текст реплик. Если такой текст уже
    озвучивался этим голосом, прежняя дорожка возвращается без повторного синтеза."""
    if keys is not None and (not isinstance(keys, list) or len(keys) > 1000 or any(not isinstance(k, str) for k in keys)):
        raise ValueError('Некорректный список реплик')
    with api.store.lock:
        state = settings(api, sid)
        draft = state.setdefault('speechDrafts', {}).setdefault(dkey(part, lang), {'cues': [], 'assign': {}, 'tracks': {}})
        for cue in draft['cues']:
            if keys is None or cue['key'] in keys:
                cue.pop('speech', None)
        save(api, sid, state)
        candidates = restore_candidates(api, sid, part, draft, keys, lang)
        speed = float(draft.get('speed', 1))
        sources = {item['id']: speech_speed.source(api.store, item['id']) for item in candidates}
    ready = {}
    for item in candidates:  # ffmpeg/ffprobe — вне блокировки базы
        original = sources.get(item['id'])
        if original is None:
            continue
        audio = speech_speed.tempo(original, speed)
        ready[item['key']] = (item, original, audio, duration(audio))
    restored = 0
    with api.store.lock:
        state = settings(api, sid)
        draft = state['speechDrafts'][dkey(part, lang)]
        for cue in draft['cues']:
            entry = ready.get(cue['key'])
            if not entry or speech_text(cue) != entry[0]['text'] or draft['assign'].get(cue['key']) != entry[0]['voice']:
                continue
            if float(draft.get('speed', 1)) != speed:
                break
            item, original, audio, length = entry
            speech_speed.write(api.store, item['id'], original, audio)
            draft['tracks'][cue['key']] = dict(id=item['id'], text=item['text'], voice=item['voice'], model=item['model'],
                                               duration=length, speed=speed)
            restored += 1
        save(api, sid, state)
        missing = sum(1 for cue in draft['cues'] if (keys is None or cue['key'] in keys) and
                      (draft['tracks'].get(cue['key']) or {}).get('text') != speech_text(cue))
    return draft, restored, missing


EMPTY = {'cues': [], 'assign': {}, 'tracks': {}}


def ru_structure(api, sid, part, state):
    """Русский черновик части — основа реплик обоих языков; создаётся из сценария, если его ещё нет."""
    ru = state.setdefault('speechDrafts', {}).setdefault(dkey(part, 'ru'), json.loads(json.dumps(EMPTY)))
    if not ru['cues']:
        source = api.latest_final(sid, part)
        if not source:
            raise ValueError('Сначала утвердите сценарий этой части')
        ru['cues'] = cues_from_script(api, source['body'])
        ru['source'] = script_hash(source['body'])
    return ru


def changed_script(api, sid, part, lang, state=None):
    state = state or settings(api, sid)
    ru = state.get('speechDrafts', {}).get(dkey(part, 'ru'), EMPTY)
    return script_changed(api, sid, part, ru)


def reply(api, handler, sid, part, lang, draft, result, **extra):
    return handler.ok({'draft': draft, 'fingerprint': fingerprint(draft), 'lang': lang,
                       'scriptChanged': changed_script(api, sid, part, lang), 'sync': result, **extra})


def translate(api, sid, part, keys=None, model=''):
    """Переводит английские реплики, помеченные untranslated (или выбранные keys), с русского."""
    with api.store.lock:
        state = settings(api, sid)
        ru = ru_structure(api, sid, part, state)
        en = state['speechDrafts'].setdefault(dkey(part, 'en'), json.loads(json.dumps(EMPTY)))
        align_translation(ru, en)
        save(api, sid, state)
        todo = [c for c in en['cues'] if c.get('untranslated') or (keys is not None and c['key'] in keys)]
        title = (api.story_row(sid)['title'] or '') if api.story_row(sid) else ''
    if not todo:
        return en, 0
    texts = api.translate_cues([c['src'] for c in todo], title=title, model=model)  # запрос к модели — вне блокировки
    done = 0
    with api.store.lock:
        state = settings(api, sid)
        en = state['speechDrafts'][dkey(part, 'en')]
        by_key = {c['key']: c for c in en['cues']}
        for cue, text in zip(todo, texts):
            current = by_key.get(cue['key'])
            if not current or current.get('src') != cue['src'] or not text.strip():
                continue  # русская реплика поменялась во время перевода — её переведём в следующий раз
            current['text'] = text.strip()
            current.pop('untranslated', None)
            current.pop('speech', None)
            done += 1
        save(api, sid, state)
    return en, done


def post(api, handler, sid, action, data):
    if action == 'languages':
        chosen = data.get('languages')
        if not isinstance(chosen, list) or not chosen or any(lang not in LANGS for lang in chosen):
            raise ValueError('Отметьте хотя бы один язык озвучки: русский или английский')
        with api.store.lock:
            state = settings(api, sid)
            state['speechLanguages'] = [lang for lang in LANGS if lang in chosen]
            save(api, sid, state)
        return handler.ok({'languages': state['speechLanguages']})
    if action == 'workflow':
        mode = data.get('mode')
        if mode not in ('animation-first', 'voice-first'):
            raise ValueError('Неизвестный порядок этапов')
        with api.store.lock:
            state = settings(api, sid)
            state['workflowMode'] = mode
            save(api, sid, state)
        return handler.ok({'mode': mode})
    part = data.get('part')
    if isinstance(part, bool) or not isinstance(part, int) or not 1 <= part <= 1000:
        raise ValueError('Выберите часть')
    lang = check_lang(data.get('lang'))
    if action == 'reset':
        draft, restored, missing = reset(api, sid, part, data.get('keys'), lang)
        return reply(api, handler, sid, part, lang, draft, sync(api, sid, part, lang=lang), restored=restored, missing=missing)
    if action == 'sync':
        only = data.get('animationId')
        if only is not None and (isinstance(only, bool) or not isinstance(only, int)):
            raise ValueError('Некорректный ролик')
        result = sync(api, sid, part, None if only is None else {only}, lang)
        draft = settings(api, sid).get('speechDrafts', {}).get(dkey(part, lang), EMPTY)
        return reply(api, handler, sid, part, lang, draft, result)
    if action == 'translate':
        if lang != 'en':
            raise ValueError('Переводятся только английские реплики')
        keys = data.get('keys')
        if keys is not None and (not isinstance(keys, list) or len(keys) > 1000 or any(not isinstance(k, str) for k in keys)):
            raise ValueError('Некорректный список реплик')
        draft, done = translate(api, sid, part, keys, str(data.get('model') or ''))
        return reply(api, handler, sid, part, lang, draft, sync(api, sid, part, lang=lang), translated=done)
    with api.store.lock:
        state = settings(api, sid)
        drafts = state.setdefault('speechDrafts', {})
        draft = drafts.setdefault(dkey(part, lang), json.loads(json.dumps(EMPTY)))
        if lang != 'ru' and action in ('prepare', 'reload', 'save', 'tts'):
            # Английские реплики всегда повторяют русские: те же ключи, порядок и разбиение.
            if action == 'reload':
                for cue in draft['cues']:
                    cue['src'] = None  # всё будет переведено заново
            align_translation(ru_structure(api, sid, part, state), draft)
        if action == 'prepare':
            if lang == 'ru':
                ru_structure(api, sid, part, state)
        elif action == 'reload':
            if lang != 'ru':
                pass  # перевод сброшен выше, новый перевод — действием translate
            else:
                # Заново из утверждённого сценария: реплики пересобираются, вся озвучка части сбрасывается.
                source = api.latest_final(sid, part)
                if not source:
                    raise ValueError('Сначала утвердите сценарий этой части')
                voices = set(draft['assign'].values())
                single = next(iter(voices)) if len(voices) == 1 and len(draft['assign']) >= len(draft['cues']) else None
                cues = cues_from_script(api, source['body'])
                if not cues:
                    raise ValueError('В сценарии нет текста для реплик')
                draft.update(cues=cues, tracks={}, source=script_hash(source['body']),
                             assign={c['key']: single for c in cues} if single else {})
        elif action == 'split':
            if lang != 'ru':
                raise ValueError('Длинные реплики разбиваются на вкладке «Русский» — английские подстроятся и переведутся')
            new_cues, new_assign, new_tracks = [], {}, {}
            used = {c['key'] for c in draft['cues']}
            for cue in draft['cues']:
                parts = api.split_speech_chunk(cue['text'])
                speech = cue.get('speech')
                if (len(parts) > 1 and isinstance(speech, str) and speech.strip() and
                        speech.strip() != cue['text'].strip()):
                    # Keep custom pronunciation intact unless its chunks can be mapped safely.
                    parts = [cue['text']]
                for i, text in enumerate(parts):
                    key = cue['key'] if i == 0 else f'{cue["key"]}_split{i}'
                    if i:
                        while key in used:
                            key += '_1'
                        used.add(key)
                    piece = dict(key=key, text=text, start=0, end=0)
                    if len(parts) == 1 and cue.get('speech'):
                        piece['speech'] = cue['speech']  # транскрипция остаётся у неразбитой реплики
                    new_cues.append(piece)
                    if cue['key'] in draft['assign']:
                        new_assign[key] = draft['assign'][cue['key']]
                    if len(parts) == 1 and cue['key'] in draft['tracks']:
                        new_tracks[key] = draft['tracks'][cue['key']]
            draft.update(cues=new_cues, assign=new_assign, tracks=new_tracks)
        elif action == 'save':
            cues, assign = data.get('cues'), data.get('assign')
            known = {row['id'] for row in api.store.q('SELECT id FROM voices WHERE lang=?', (lang,))}
            previous = {c['key']: c for c in draft['cues']}
            if (not isinstance(cues, list) or not 1 <= len(cues) <= 1000 or
                    any(not isinstance(c, dict) or not isinstance(c.get('key'), str) or
                        not isinstance(c.get('text'), str) or len(c['text']) > 12000 or
                        not (c['text'].strip() or (previous.get(c.get('key')) or {}).get('untranslated')) or
                        not isinstance(c.get('speech') or '', str) or len(c.get('speech') or '') > 12000 for c in cues) or
                    len({c['key'] for c in cues}) != len(cues) or not isinstance(assign, dict) or
                    any(v not in known for v in assign.values())):
                raise ValueError('Некорректные реплики или голоса')
            if lang != 'ru' and [c['key'] for c in cues] != [c['key'] for c in draft['cues']]:
                raise ValueError('Английские реплики устарели: русские реплики изменились. Обновите страницу')
            saved = []
            for c in cues:
                cue = dict(key=c['key'], text=c['text'].strip(), start=0, end=0)
                speech = (c.get('speech') or '').strip()
                if speech and speech != cue['text']:
                    cue['speech'] = speech  # транскрипция только для голоса
                old = previous.get(c['key']) or {}
                if lang != 'ru':
                    cue['src'] = old.get('src')
                    # Перевод ждёт модель, пока автор сам не написал английский текст.
                    if old.get('untranslated') and (not cue['text'] or cue['text'] == (old.get('text') or '').strip()):
                        cue['untranslated'] = True
                saved.append(cue)
            draft['cues'] = saved
            draft['assign'] = assign
        elif action != 'tts':
            raise ValueError('Неизвестное действие')
        save(api, sid, state)
        captured = json.loads(json.dumps(draft))
    if action == 'tts':
        key = data.get('key')
        cue = next((c for c in captured['cues'] if c['key'] == key), None)
        voice = captured['assign'].get(key)
        if cue and cue.get('untranslated'):
            raise ValueError('Сначала переведите реплику на английский')
        if not cue or not voice:
            raise ValueError('Назначьте голос реплике')
        if not api.store.one('SELECT id FROM voices WHERE id=? AND lang=?', (voice, lang)):
            raise ValueError('Голос не из категории этого языка — выберите другой голос')
        model = data.get('model') or api.get_settings()['fishModel']
        if model not in api.FISH_MODELS:
            raise ValueError('Выберите модель Fish Audio')
        speed = float(captured.get('speed', 1))
        spoken = speech_text(cue)
        original = api.call_fish_tts(spoken, voice, model)
        audio = speech_speed.tempo(original, speed)
        length = duration(audio)
        print(f'[{api.now()}] speech synthesized story={sid} part={part} lang={lang} cue={key} duration={length:.3f}s bytes={len(audio)} model={model}', flush=True)
        with api.store.lock:
            state = settings(api, sid)
            draft = state['speechDrafts'][dkey(part, lang)]
            current = next((c for c in draft['cues'] if c['key'] == key), None)
            if current != cue or draft['assign'].get(key) != voice:
                raise ValueError('Реплика изменилась во время озвучки. Повторите генерацию')
            if float(draft.get('speed', 1)) != speed:
                raise ValueError('Скорость речи изменилась во время озвучки. Повторите генерацию')
            cur = api.store.x('INSERT INTO voicetracks(story_id,part,anim_id,cue_key,voice_id,model,stressed,raw,bytes,ok,created_at,lang) VALUES (?,?,NULL,?,?,?,?,?,?,1,?,?)',
                              (sid, part, key, voice, model, spoken, spoken, len(audio), api.now(), lang))
            speech_speed.write(api.store, cur.lastrowid, original, audio)
            draft['tracks'][key] = dict(id=cur.lastrowid, text=spoken, voice=voice, model=model, duration=length, speed=speed)
            save(api, sid, state)
    # Озвучка поменялась и снова полная — анимации части получают новый звук без перегенерации.
    result = sync(api, sid, part, lang=lang)
    draft = settings(api, sid).get('speechDrafts', {}).get(dkey(part, lang), captured)
    return reply(api, handler, sid, part, lang, draft, result)
