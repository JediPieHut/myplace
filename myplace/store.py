"""Transactional catalog installations and user data in local SQLite."""

from contextlib import contextmanager, closing
import json
from pathlib import Path
import os
import sqlite3
from threading import Lock
from uuid import uuid4

from ._local_files import open_directory
from .registry import KINDS, encode, validate_manifest


@contextmanager
def state_database(path, *, create=False, read_only=False, private=False):
    with open_directory(path.parent, create=create) as directory:
        # SQLite opens its own handles to the database and sidecars. Keep the
        # app directory non-writable to other users on POSIX; on Windows its
        # ACL is inherited and our no-delete handles also pin the path.
        if os.name != 'nt':
            folder = os.fstat(directory.fd)
            if folder.st_uid != os.getuid() or folder.st_mode & 0o022:
                raise ValueError('Use a state directory owned by the current user and not writable by others')
        with directory.checked_file(path.name, create=create) as info:
            if private and info is not None and (info.st_uid != os.getuid() or info.st_mode & 0o077):
                raise ValueError('Use a private database owned by the current user')
            for suffix in ('-journal', '-wal', '-shm'):
                try:
                    with directory.checked_file(path.name + suffix, share_delete=True):
                        pass
                except FileNotFoundError:
                    pass
            uri = (directory.path / path.name).as_uri()
            if uri.startswith('file://') and not uri.startswith('file:///'):
                # Encode a UNC path without handing SQLite a URI authority.
                uri = 'file:////' + uri[len('file://'):]
            mode = 'ro' if read_only else 'rw'
            with closing(sqlite3.connect(f'{uri}?mode={mode}', uri=True)) as db, db:
                yield db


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
            with state_database(self.db, create=True) as db:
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
                elif version not in {2, 3, 4, 5}:
                    raise RuntimeError(f"Unsupported MyPlace state schema: {version}")
                if version < 3:
                    db.execute("""CREATE TABLE setup (id INTEGER PRIMARY KEY CHECK (id = 1),
                                  completed INTEGER NOT NULL CHECK (completed IN (0, 1)))""")
                    db.execute("INSERT INTO setup VALUES (1, 0)")
                if version < 4:
                    archive_retired_manifests(db)
                if version < 5:
                    db.execute('ALTER TABLE setup ADD COLUMN hermes_opt_in INTEGER CHECK (hermes_opt_in IN (0, 1))')
                    db.execute("PRAGMA user_version = 5")
            self._ready = True

    @contextmanager
    def session(self, *, write=False):
        self.prepare()
        with state_database(self.db) as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def setup_completed(self):
        with self.session() as db:
            return bool(db.execute("SELECT completed FROM setup WHERE id = 1").fetchone()[0])

    def setup_state(self):
        with self.session() as db:
            done, consent = db.execute('SELECT completed, hermes_opt_in FROM setup WHERE id = 1').fetchone()
        state = {'completed': bool(done)}
        if consent is not None:
            state['hermes_opt_in'] = bool(consent)
        return state

    def hermes_opted_in(self):
        return self.setup_state().get('hermes_opt_in', False)

    def complete_setup(self, consent=None):
        with self.session(write=True) as db:
            db.execute('UPDATE setup SET completed = 1, hermes_opt_in = COALESCE(?, hermes_opt_in) WHERE id = 1', (consent,))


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
