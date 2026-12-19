import logging
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "migrations"
log = logging.getLogger("uvicorn.error")


@contextmanager
def connect(path):
    with closing(sqlite3.connect(path, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise RuntimeError("WAL required")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        with db:
            yield db


def initialize(path):
    with connect(path) as db:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='shots'").fetchone():
            db.executescript((SQL / "schema.sql").read_text(encoding="utf-8"))
        version = db.execute("PRAGMA user_version").fetchone()[0]
        migrations = {2: "002_jobs.sql", 3: "003_operations.sql", 4: "004_story.sql",
                      5: "005_render.sql", 6: "006_sources.sql", 7: "007_tools.sql",
                      8: "008_direction.sql", 9: "009_quality.sql", 10: "010_video.sql",
                      11: "011_casting.sql", 12: "012_composition.sql", 13: "013_workbench.sql",
                      14: "014_feedback.sql", 15: "015_screening.sql", 16: "016_automation.sql", 17: "017_recipes.sql", 18: "018_studio.sql", 19: "019_reviews.sql", 20: "020_director.sql", 21: "021_model_context.sql", 22: "022_workflow_imports.sql", 23: "023_presets.sql", 24: "024_video_consent.sql", 25: "025_review_order.sql", 26: "026_competition.sql", 27: "027_rounds.sql"}
        if version > max(migrations):
            raise RuntimeError("Newer database detected")
        for target, filename in migrations.items():
            if version >= target:
                continue
            backup = Path(path).with_suffix(f".pre-v{target}-{time.time_ns()}.db")
            backup.touch(mode=0o600, exist_ok=False)
            with closing(sqlite3.connect(backup)) as dest:
                db.backup(dest)
                if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("Invalid backup")
            sql = (SQL / filename).read_text(encoding="utf-8")
            db.executescript("BEGIN IMMEDIATE;\n" + sql)
            if db.execute("PRAGMA foreign_key_check").fetchone() or db.execute(
                    "PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Migration failed")
            db.commit()


def sweep(path):
    # Match whole state tokens only. Preserve the checkpoint and retry budget.
    with connect(path) as db:
        rows = db.execute("""
            UPDATE shots SET status=CASE
                WHEN status='PROCESSING' THEN 'PENDING'
                WHEN status GLOB '*_PROCESSING' THEN substr(status,1,length(status)-10)||'PENDING'
                ELSE 'PENDING'||substr(status,11) END,
                lock_token=NULL, lock_until=NULL, updated_at=unixepoch()
            WHERE (lock_token IS NULL OR lock_until<=unixepoch())
              AND (status='PROCESSING' OR status GLOB '*_PROCESSING'
                   OR status GLOB 'PROCESSING_*')
            RETURNING id,status
        """).fetchall()
    for row in rows:
        log.warning("Startup Sweeper recovered shot=%s state=%s", *row)
    return len(rows)


def settings(path):
    with connect(path) as db:
        return dict(db.execute("SELECT key,value FROM system_settings"))
