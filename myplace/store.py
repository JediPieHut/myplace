"""Transactional catalog installations and user data in local SQLite."""

from contextlib import contextmanager, closing
import json
from pathlib import Path
import os
import sqlite3
from threading import Lock
from uuid import uuid4

from .registry import KINDS, encode, validate_manifest


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.db = path / "state.sqlite3"
        self._lock = Lock()
        self._ready = False

    def prepare(self):
        with self._lock:
            if self._ready:
                return
            self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.db, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    db.execute("CREATE TABLE imports (id TEXT PRIMARY KEY, manifest TEXT NOT NULL)")
                    db.execute("""CREATE TABLE installed (id TEXT PRIMARY KEY, manifest TEXT NOT NULL,
                                  enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)))""")
                    db.execute("""CREATE TABLE data (id TEXT, kind TEXT, value TEXT NOT NULL,
                                  revision TEXT NOT NULL, PRIMARY KEY (id, kind))""")
                elif version == 1:
                    db.execute("ALTER TABLE data ADD COLUMN revision TEXT NOT NULL DEFAULT ''")
                    db.execute("UPDATE data SET revision = lower(hex(randomblob(16)))")
                elif version not in {2, 3, 4}:
                    raise RuntimeError(f"Unsupported MyPlace state schema: {version}")
                if version < 3:
                    db.execute("""CREATE TABLE setup (id INTEGER PRIMARY KEY CHECK (id = 1),
                                  completed INTEGER NOT NULL CHECK (completed IN (0, 1)))""")
                    db.execute("INSERT INTO setup VALUES (1, 0)")
                if version < 4:
                    archive_retired_manifests(db)
                    db.execute("PRAGMA user_version = 4")
            self._ready = True

    @contextmanager
    def session(self, *, write=False):
        self.prepare()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def setup_completed(self):
        with self.session() as db:
            return bool(db.execute("SELECT completed FROM setup WHERE id = 1").fetchone()[0])

    def complete_setup(self):
        with self.session(write=True) as db:
            db.execute("UPDATE setup SET completed = 1 WHERE id = 1")


def load_manifest(key, raw, *, community=False):
    # Older databases can hold kinds this release no longer serves.
    try:
        manifest = json.loads(raw)
        if isinstance(manifest, dict):
            return validate_manifest(manifest, community=community, expected_id=key)
    except (ValueError, RecursionError):
        pass
    return None


def archive_retired_manifests(db):
    # Keep raw snapshots for local export, but retire their catalogue entries so
    # the same IDs can be reused. Saved data stays in its original (id, kind).
    db.execute("""CREATE TABLE retired_manifests (source TEXT NOT NULL, id TEXT,
                  manifest TEXT NOT NULL, enabled INTEGER, PRIMARY KEY (source, id))""")
    for source, enabled_field in (("imports", "NULL"), ("installed", "enabled")):
        rows = db.execute(f"SELECT id, manifest, {enabled_field} FROM {source}")
        db.executemany("INSERT INTO retired_manifests VALUES (?, ?, ?, ?)",
                       ((source, key, raw, enabled) for key, raw, enabled in rows
                        if load_manifest(key, raw, community=source == "imports") is None))
        db.execute(f"DELETE FROM {source} WHERE id IN (SELECT id FROM retired_manifests WHERE source = ?)",
                   (source,))


def imported(db, key):
    row = db.execute("SELECT manifest FROM imports WHERE id = ?", (key,)).fetchone()
    return load_manifest(key, row[0], community=True) if row else None


def installed(db, key):
    row = db.execute("SELECT manifest, enabled FROM installed WHERE id = ?", (key,)).fetchone()
    manifest = load_manifest(key, row[0]) if row else None
    return manifest, bool(manifest and row[1])


def has_supported_data(db, key):
    return any(kind in KINDS for (kind,) in db.execute("SELECT kind FROM data WHERE id = ?", (key,)))


def save_import(db, manifest):
    db.execute("""INSERT INTO imports VALUES (?, ?)
                  ON CONFLICT(id) DO UPDATE SET manifest = excluded.manifest""",
               (manifest["id"], encode(manifest)))


def save_installation(db, manifest):
    db.execute("""INSERT INTO installed VALUES (?, ?, 0)
                  ON CONFLICT(id) DO UPDATE SET manifest = excluded.manifest, enabled = 0""",
               (manifest["id"], encode(manifest)))


def data_etag(key, kind, revision):
    return f'"{key}.{kind}.{revision}"'


def read_data(db, key, kind):
    row = db.execute("SELECT value, revision FROM data WHERE id = ? AND kind = ?", (key, kind)).fetchone()
    value, revision = row if row else ("{}", "initial")
    return value, data_etag(key, kind, revision)


def replace_data(db, key, kind, value):
    revision = uuid4().hex
    db.execute("""INSERT INTO data (id, kind, value, revision) VALUES (?, ?, ?, ?)
                  ON CONFLICT(id, kind) DO UPDATE SET value = excluded.value, revision = excluded.revision""",
               (key, kind, value, revision))
    return data_etag(key, kind, revision)


def listing(db, catalog):
    imports = {key: manifest for key, raw in db.execute("SELECT id, manifest FROM imports")
               if (manifest := load_manifest(key, raw, community=True)) is not None}
    available = catalog | imports
    active = {key: (manifest, bool(enabled)) for key, raw, enabled in db.execute("SELECT id, manifest, enabled FROM installed")
              if (manifest := load_manifest(key, raw)) is not None}
    tabs = []
    for key in sorted(available.keys() | active.keys()):
        entry = tab_entry(available.get(key), *active.get(key, (None, False)))
        entry["community"] = key in imports and entry["kind"] == "tracker"
        tabs.append(entry)
    return tabs


def tab_entry(available, manifest=None, enabled=False):
    result = (manifest or available) | {"installed": manifest is not None, "enabled": enabled}
    if available and manifest and available["version"] != manifest["version"]:
        result["available_version"] = available["version"]
    return result
