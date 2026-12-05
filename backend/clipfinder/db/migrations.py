from __future__ import annotations

import sqlite3

MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        "CREATE TABLE videos (id TEXT PRIMARY KEY, path TEXT NOT NULL UNIQUE, fingerprint TEXT, duration REAL, codec_info TEXT, indexed_status TEXT NOT NULL DEFAULT 'new', visually_indexed_status TEXT NOT NULL DEFAULT 'new', local_only INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE segments (id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE, start REAL NOT NULL, end REAL NOT NULL, status TEXT NOT NULL, checkpoint TEXT)",
        "CREATE TABLE transcript_segments (id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE, start REAL NOT NULL, end REAL NOT NULL, text TEXT NOT NULL, confidence REAL, word_timings TEXT)",
        "CREATE VIRTUAL TABLE transcript_fts USING fts5(text, content='transcript_segments', content_rowid='rowid')",
        "CREATE TABLE visual_descriptions (id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE, start REAL NOT NULL, end REAL NOT NULL, description TEXT NOT NULL, provider TEXT NOT NULL)",
        "CREATE VIRTUAL TABLE visual_fts USING fts5(description, content='visual_descriptions', content_rowid='rowid')",
        "CREATE TABLE jobs (id TEXT PRIMARY KEY, type TEXT NOT NULL, video_id TEXT REFERENCES videos(id), profile TEXT NOT NULL, state TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, error TEXT, checkpoint TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
        "CREATE TABLE searches (id TEXT PRIMARY KEY, video_id TEXT NOT NULL REFERENCES videos(id), prompt TEXT NOT NULL, prompt_type TEXT, profile TEXT NOT NULL, interpreted_query TEXT, created_at TEXT NOT NULL)",
        "CREATE TABLE candidates (id TEXT PRIMARY KEY, search_id TEXT NOT NULL REFERENCES searches(id) ON DELETE CASCADE, start REAL NOT NULL, end REAL NOT NULL, score REAL NOT NULL, reason TEXT, match_source TEXT, excerpt TEXT, visual_notes TEXT, provider TEXT, status TEXT)",
        "CREATE TABLE exports (id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL REFERENCES candidates(id), output_path TEXT NOT NULL, mode TEXT NOT NULL, size INTEGER, created_at TEXT NOT NULL)",
        "CREATE TABLE models (id TEXT PRIMARY KEY, role TEXT NOT NULL, version TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, hash TEXT NOT NULL, status TEXT NOT NULL)",
        "CREATE TABLE providers (id TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, settings TEXT NOT NULL DEFAULT '{}')",
        "CREATE TABLE usage_log (id TEXT PRIMARY KEY, job_id TEXT REFERENCES jobs(id), provider TEXT, tokens_in INTEGER, tokens_out INTEGER, estimated_cost REAL, created_at TEXT NOT NULL)",
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
        "CREATE INDEX jobs_state_created ON jobs(state, created_at)",
        "CREATE INDEX segments_video_status ON segments(video_id, status)",
        "CREATE TRIGGER transcript_segments_ai AFTER INSERT ON transcript_segments BEGIN INSERT INTO transcript_fts(rowid,text) VALUES (new.rowid,new.text); END",
        "CREATE TRIGGER transcript_segments_ad AFTER DELETE ON transcript_segments BEGIN INSERT INTO transcript_fts(transcript_fts,rowid,text) VALUES ('delete',old.rowid,old.text); END",
        "CREATE TRIGGER transcript_segments_au AFTER UPDATE ON transcript_segments BEGIN INSERT INTO transcript_fts(transcript_fts,rowid,text) VALUES ('delete',old.rowid,old.text); INSERT INTO transcript_fts(rowid,text) VALUES (new.rowid,new.text); END",
        "CREATE TRIGGER visual_descriptions_ai AFTER INSERT ON visual_descriptions BEGIN INSERT INTO visual_fts(rowid,description) VALUES (new.rowid,new.description); END",
        "CREATE TRIGGER visual_descriptions_ad AFTER DELETE ON visual_descriptions BEGIN INSERT INTO visual_fts(visual_fts,rowid,description) VALUES ('delete',old.rowid,old.description); END",
        "CREATE TRIGGER visual_descriptions_au AFTER UPDATE ON visual_descriptions BEGIN INSERT INTO visual_fts(visual_fts,rowid,description) VALUES ('delete',old.rowid,old.description); INSERT INTO visual_fts(rowid,description) VALUES (new.rowid,new.description); END",
    ),
    2: (
        """CREATE TABLE campaigns (
            id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            source_platform TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            duration REAL NOT NULL DEFAULT 0,
            prompt TEXT NOT NULL,
            provider TEXT NOT NULL,
            model_id TEXT NOT NULL,
            clip_duration_preset TEXT NOT NULL DEFAULT 'standard_30_60',
            default_layout TEXT NOT NULL DEFAULT 'auto',
            default_caption_style TEXT NOT NULL DEFAULT 'hormozi_pop',
            estimated_bytes INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL
        )""",
        """CREATE TABLE clips (
            id TEXT PRIMARY KEY,
            campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
            job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
            title TEXT NOT NULL,
            start REAL NOT NULL,
            end REAL NOT NULL,
            hook_score REAL NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '',
            transcript_text TEXT NOT NULL DEFAULT '',
            word_timings_json TEXT NOT NULL DEFAULT '[]',
            detected_layout TEXT NOT NULL DEFAULT 'cinema_blur',
            active_layout TEXT NOT NULL DEFAULT 'cinema_blur',
            crop_boxes_json TEXT NOT NULL DEFAULT '{}',
            caption_style TEXT NOT NULL DEFAULT 'hormozi_pop',
            caption_chunk_size INTEGER NOT NULL DEFAULT 2,
            source_slice_path TEXT,
            raw_vertical_path TEXT,
            edited_vertical_path TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE provider_credentials (
            provider TEXT PRIMARY KEY,
            api_key TEXT NOT NULL DEFAULT '',
            base_url TEXT,
            updated_at TEXT NOT NULL
        )""",
        "CREATE INDEX clips_campaign_score ON clips(campaign_id, hook_score DESC)",
    ),
}


def migrate(db: sqlite3.Connection) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    applied = {int(row[0]) for row in db.execute("SELECT version FROM schema_migrations")}
    for version, statements in MIGRATIONS.items():
        if version in applied:
            continue
        with db:
            for statement in statements:
                db.execute(statement)
            db.execute("INSERT INTO schema_migrations(version) VALUES (?)", (version,))
