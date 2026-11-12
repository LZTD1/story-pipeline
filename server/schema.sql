--Story pipeline schema (version 1)
CREATE TABLE IF NOT EXISTS studio_projects (
    story_id INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    part INTEGER NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(story_id, part)
);
CREATE TABLE IF NOT EXISTS studio_tasks (
    id TEXT PRIMARY KEY,
    story_id INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS animation_jobs (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS voice_audio (track_id INTEGER PRIMARY KEY REFERENCES voicetracks(id) ON DELETE CASCADE, audio BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS voice_audio_original (track_id INTEGER PRIMARY KEY REFERENCES voicetracks(id) ON DELETE CASCADE, audio BLOB NOT NULL);

CREATE TABLE IF NOT EXISTS stories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    title         TEXT    NOT NULL DEFAULT '',
    status        TEXT    NOT NULL DEFAULT 'draft',   -- draft | scripted | voiced | rendered
    settings_json TEXT    NOT NULL DEFAULT '{}',       -- снимок настроек на момент генерации
    parts_json    TEXT    NOT NULL DEFAULT '{}'        -- {"1":{"script":..,"final":..},"2":..,"3":..}
);

CREATE TABLE IF NOT EXISTS ideas (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id   INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    pos        INTEGER NOT NULL,
    title      TEXT    NOT NULL,
    summary    TEXT    NOT NULL DEFAULT '',
    raw        TEXT    NOT NULL DEFAULT '',            -- исходный блок от модели
    chosen     INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ideas_story ON ideas(story_id, pos);

CREATE TABLE IF NOT EXISTS revisions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id   INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    part       INTEGER NOT NULL,                       -- 1..3
    version    INTEGER NOT NULL,
    body       TEXT    NOT NULL,
    source     TEXT    NOT NULL DEFAULT 'ai',          -- ai | edit | refine
    parent_id  INTEGER,
    is_final   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rev_story_part ON revisions(story_id, part, version);
CREATE UNIQUE INDEX IF NOT EXISTS idx_rev_story_part_version ON revisions(story_id, part, version);
CREATE UNIQUE INDEX IF NOT EXISTS idx_rev_one_final ON revisions(story_id, part) WHERE is_final=1;

CREATE TABLE IF NOT EXISTS animations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id   INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    part       INTEGER NOT NULL DEFAULT 1,
    version    INTEGER NOT NULL DEFAULT 1,
    html       TEXT    NOT NULL,
    brief      TEXT    NOT NULL DEFAULT '',            -- стиль/палитра/жанр, что сгенерил sonnet
    is_final   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_anim_story_part ON animations(story_id, part, version);
CREATE UNIQUE INDEX IF NOT EXISTS idx_anim_story_part_version ON animations(story_id, part, version);
CREATE UNIQUE INDEX IF NOT EXISTS idx_anim_one_final ON animations(story_id, part) WHERE is_final=1;

CREATE TABLE IF NOT EXISTS voices (
    id       TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    gender   TEXT NOT NULL DEFAULT '',
    role     TEXT NOT NULL DEFAULT '',
    builtin  INTEGER NOT NULL DEFAULT 1,
    pos      INTEGER NOT NULL DEFAULT 0,
    lang     TEXT NOT NULL DEFAULT 'ru',               -- категория голоса: ru | en
    ref      TEXT NOT NULL DEFAULT ''                  -- reference_id Fish Audio, если отличается от id
);

CREATE TABLE IF NOT EXISTS voicetracks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id   INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    part       INTEGER NOT NULL DEFAULT 1,
    anim_id    INTEGER REFERENCES animations(id) ON DELETE CASCADE,
    cue_key    TEXT    NOT NULL,                       -- идентификатор реплики в HTML
    voice_id   TEXT    NOT NULL,
    model      TEXT    NOT NULL DEFAULT '',
    stressed   TEXT    NOT NULL DEFAULT '',            -- текст с прописными ударными
    raw        TEXT    NOT NULL DEFAULT '',
    bytes      INTEGER NOT NULL DEFAULT 0,
    ok         INTEGER NOT NULL DEFAULT 0,
    error      TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL,
    lang       TEXT    NOT NULL DEFAULT 'ru',          -- язык реплики: ru | en
    UNIQUE(story_id, part, anim_id, cue_key, voice_id)
);
CREATE INDEX IF NOT EXISTS idx_vt_story ON voicetracks(story_id, part);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
