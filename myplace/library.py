"""Shared, local Markdown library for the Ideas and Research tabs."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from .registry import decode_object, disk_catalog
from .store import installed

KINDS = ('ideas', 'research')
FORMATS = {'ideas': ('idea',), 'research': ('summary', 'report')}
ID = re.compile(r'[a-f0-9]{32}', re.ASCII)
MARKDOWN_SUFFIXES = {'.md', '.markdown'}
MARKDOWN_LIMIT = 512 * 1024
# A 512 KiB body can use up to 3 MiB when encoded as JSON escape sequences.
REQUEST_LIMIT = 3 * 1024 * 1024 + 32 * 1024
AGENT_DIR = 'MYPLACE_LIBRARY_AGENT_STATE_DIR'


def _gate(db, kind, plugins):
    if kind not in KINDS:
        raise HTTPException(404, 'Unknown library tab')
    manifest, enabled = installed(db, kind)
    available = manifest or (disk_catalog(plugins).get(kind) if plugins is not None else None)
    if available is None or available['kind'] != kind:
        raise HTTPException(404, 'Unknown library tab')
    if not enabled:
        raise HTTPException(409, f'Install and enable {kind.title()} to open this library view')
    other = KINDS[1] if kind == KINDS[0] else KINDS[0]
    peer, peer_enabled = installed(db, other)
    return KINDS if peer_enabled and peer['kind'] == other else (kind,)


def _text(value, label, maximum, *, trim=False, required=False, single_line=False):
    if not isinstance(value, str):
        raise HTTPException(422, f'{label} must be text')
    if trim:
        value = value.strip()
    try:
        valid = len(value.encode('utf-8')) <= maximum
    except UnicodeError:
        valid = False
    if (not valid or (required and not value.strip()) or '\0' in value
            or (single_line and (len(value.splitlines()) > 1 or any(ord(char) < 32 for char in value)))):
        raise HTTPException(422, f'Invalid {label.lower()} (limit: {maximum} UTF-8 bytes)')
    return value


def _payload(body, kind, importing):
    allowed = {'title', 'format', 'summary', 'markdown', 'tags', 'links'}
    if importing:
        allowed.add('filename')
    if not body.keys() <= allowed:
        raise HTTPException(422, 'Unrecognized library fields')
    default_format = 'report' if importing and kind == 'research' else FORMATS[kind][0]
    format_ = body.get('format', default_format)
    if format_ not in FORMATS[kind]:
        raise HTTPException(422, 'Invalid entry format for this view')
    markdown = _text(body.get('markdown', ''), 'Markdown', MARKDOWN_LIMIT, required=importing)
    title = body.get('title', '')
    if importing:
        filename = _text(body.get('filename'), 'Filename', 255, required=True, single_line=True)
        suffix = Path(filename).suffix.lower()
        if '/' in filename or '\\' in filename or suffix not in MARKDOWN_SUFFIXES:
            raise HTTPException(422, 'Choose a .md or .markdown file')
        if title == '':
            heading = re.search(r'^#[ \t]+([^\r\n]+)', markdown.removeprefix('\ufeff'), re.MULTILINE)
            title = re.sub(r'[ \t]+#+$', '', heading[1].strip()) if heading else ''
            title = title if title and len(title.encode('utf-8')) <= 200 else filename[:-len(suffix)]
    title = _text(title, 'Title', 200, trim=True, required=True, single_line=True)
    summary = _text(body.get('summary', ''), 'Summary', 16 * 1024)
    tags = body.get('tags', [])
    if not isinstance(tags, list) or len(tags) > 24:
        raise HTTPException(422, 'Use up to 24 tags')
    tags = [_text(tag, 'Tag', 64, trim=True, required=True, single_line=True).casefold() for tag in tags]
    tags = [_text(tag, 'Tag', 64, single_line=True) for tag in tags]
    links = body.get('links', [])
    if (not isinstance(links, list) or len(links) > 24
            or not all(isinstance(link, str) and ID.fullmatch(link) for link in links)):
        raise HTTPException(422, 'Use up to 24 valid linked entry IDs')
    return title, format_, summary, markdown, sorted(set(tags)), sorted(set(links))


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_entries'").fetchone() is not None


def _initialize(db):
    # Keep this feature's schema separate from core and legacy tracker data.
    db.execute('''CREATE TABLE IF NOT EXISTS library_entries (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, format TEXT NOT NULL, title TEXT NOT NULL,
        summary TEXT NOT NULL, markdown TEXT NOT NULL, tags TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, revision TEXT NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS library_by_kind ON library_entries(kind, updated_at DESC, id)')
    db.execute('''CREATE TABLE IF NOT EXISTS library_links (
        source TEXT NOT NULL, target TEXT NOT NULL, PRIMARY KEY (source, target))''')
    db.execute('CREATE INDEX IF NOT EXISTS library_incoming ON library_links(target, source)')


_METADATA = 'id, kind, format, title, summary, tags, created_at, updated_at'


def _row(row):
    item = dict(row)
    item['tags'] = json.loads(item['tags'])
    return item


def _ref(db, entry_id, *, incoming):
    neighbor, anchor = ('source', 'target') if incoming else ('target', 'source')
    return [dict(row) for row in db.execute(f'''
        SELECT e.id, e.kind, e.title, e.format FROM library_links AS l
        JOIN library_entries AS e ON e.id=l.{neighbor}
        WHERE l.{anchor}=? ORDER BY e.title COLLATE NOCASE, e.id''', (entry_id,))]


def _entry(db, kind, entry_id):
    if ID.fullmatch(entry_id) and _exists(db):
        row = db.execute(f'SELECT {_METADATA}, markdown, revision FROM library_entries WHERE id=? AND kind=?',
                         (entry_id, kind)).fetchone()
        if row is not None:
            return _row(row)
    raise HTTPException(404, 'Entry not found')


def _detail(db, kind, entry_id, available):
    item = _entry(db, kind, entry_id)
    etag = '"' + item.pop('revision') + '"'
    item['available_kinds'] = available
    for key in ('links', 'backlinks'):
        item[key] = _ref(db, entry_id, incoming=key == 'backlinks') if len(available) == 2 else []
    return item, etag


def _list(store, plugins, kind, *, q='', tag='', format_='', scope='view', limit=30, offset=0):
    with store.session() as db:
        available = _gate(db, kind, plugins)
        q = _text(q, 'Search query', 320, trim=True)
        tag = _text(tag, 'Tag', 64, trim=True, single_line=True).casefold()
        if scope not in ('view', 'all') or not 1 <= limit <= 100 or not 0 <= offset <= 1_000_000:
            raise HTTPException(422, 'Invalid search options')
        kinds = available if scope == 'all' else (kind,)
        if format_ and not any(format_ in FORMATS[item] for item in (KINDS if scope == 'all' else kinds)):
            raise HTTPException(422, 'Invalid format filter')
        if not _exists(db):
            return {'items': [], 'available_kinds': available, 'has_more': False}
        db.row_factory = sqlite3.Row
        db.create_function('casefold', 1, str.casefold, deterministic=True)
        filters = ['kind IN (?, ?)']
        params = [kinds[0], kinds[-1]]
        if tag:
            filters.append('EXISTS (SELECT 1 FROM json_each(library_entries.tags) WHERE value = ?)')
            params.append(tag)
        if format_:
            filters.append('format=?')
            params.append(format_)
        for term in q.casefold().split():
            filters.append('instr(casefold(title || char(10) || summary || char(10) || markdown || char(10) || tags), ?) > 0')
            params.append(term)
        where = ' AND '.join(filters)
        rows = db.execute(f'''SELECT {_METADATA} FROM library_entries WHERE {where}
                             ORDER BY updated_at DESC, id LIMIT ? OFFSET ?''', (*params, limit + 1, offset))
        items = [_row(row) for row in rows]
        for item in items:
            item['summary'] = item['summary'][:500]
        return {'items': items[:limit], 'available_kinds': available, 'has_more': len(items) > limit}


def _get(store, plugins, kind, entry_id):
    with store.session() as db:
        available = _gate(db, kind, plugins)
        db.row_factory = sqlite3.Row
        return _detail(db, kind, entry_id, available)


def _save(store, plugins, kind, body, *, importing=False, entry_id=None, if_match=None):
    with store.session(write=True) as db:
        available = _gate(db, kind, plugins)
        title, format_, summary, markdown, tags, links = _payload(body, kind, importing)
        _initialize(db)
        db.row_factory = sqlite3.Row
        for target in links:
            if len(available) < 2 or not db.execute(
                'SELECT 1 FROM library_entries WHERE id=? AND kind<>?', (target, kind)
            ).fetchone():
                raise HTTPException(422, 'Links must point to an entry in the other enabled view')
        now = datetime.now(timezone.utc).isoformat(timespec='microseconds')
        revision = uuid4().hex
        data = (format_, title, summary, markdown, json.dumps(tags, ensure_ascii=False))
        if entry_id is None:
            entry_id = uuid4().hex
            db.execute('INSERT INTO library_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (entry_id, kind, *data, now, now, revision))
        else:
            existing = _entry(db, kind, entry_id)
            if if_match is None:
                raise HTTPException(428, 'Load the entry before editing it')
            if if_match != '"' + existing['revision'] + '"':
                raise HTTPException(412, 'This entry changed since you opened it')
            db.execute('''UPDATE library_entries SET format=?, title=?, summary=?, markdown=?, tags=?,
                          updated_at=?, revision=? WHERE id=?''', (*data, now, revision, entry_id))
            # The editor cannot see hidden links. Do not lose them when the other view is disabled.
            if len(available) == 2 and 'links' in body:
                db.execute('DELETE FROM library_links WHERE source=?', (entry_id,))
        db.executemany('INSERT INTO library_links (source, target) VALUES (?, ?)',
                       ((entry_id, target) for target in links))
        return _detail(db, kind, entry_id, available)


def _decode(payload):
    try:
        return decode_object(payload)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, 'Expected a UTF-8 JSON object with unique fields') from exc


async def _read_json(request):
    if request.headers.get('content-type', '').partition(';')[0].strip().lower() != 'application/json':
        raise HTTPException(415, 'Content-Type must be application/json')
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > REQUEST_LIMIT:
            raise HTTPException(413, 'Library request is too large')
        payload.extend(chunk)
    return _decode(payload)


def create_router(store, plugins):
    router = APIRouter(prefix='/api/library')

    @router.get('/{kind}')
    def search(kind: str, response: Response, q: str = Query('', max_length=320), tag: str = Query('', max_length=64),
               format: str = Query('', max_length=12), scope: str = Query('view', max_length=4),
               limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0, le=1_000_000)):
        response.headers['Cache-Control'] = 'no-store'
        return _list(store, plugins, kind, q=q, tag=tag, format_=format, scope=scope, limit=limit, offset=offset)

    @router.get('/{kind}/{entry_id}')
    def detail(kind: str, entry_id: str, response: Response):
        item, etag = _get(store, plugins, kind, entry_id)
        response.headers.update({'ETag': etag, 'Cache-Control': 'no-store'})
        return item

    @router.post('/{kind}', status_code=201)
    @router.post('/{kind}/import', status_code=201)
    async def create(kind: str, request: Request, response: Response):
        importing = request.url.path.endswith('/import')
        body = await _read_json(request)
        item, etag = await run_in_threadpool(_save, store, plugins, kind, body, importing=importing)
        response.headers.update({'ETag': etag, 'Cache-Control': 'no-store'})
        return item

    @router.put('/{kind}/{entry_id}')
    async def update(kind: str, entry_id: str, request: Request, response: Response):
        body = await _read_json(request)
        item, etag = await run_in_threadpool(_save, store, plugins, kind, body, entry_id=entry_id,
                                             if_match=request.headers.get('if-match'))
        response.headers.update({'ETag': etag, 'Cache-Control': 'no-store'})
        return item

    return router


class _AgentStore:
    def __init__(self, path):
        self.uri = path.as_uri()

    @contextmanager
    def session(self, *, write=False):
        # Never create or migrate a core database from the CLI.
        mode = 'rw' if write else 'ro'
        with closing(sqlite3.connect(f'{self.uri}?mode={mode}', uri=True)) as db, db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db


def _agent_store():
    directory = os.environ.get(AGENT_DIR)
    if not directory or not Path(directory).is_absolute():
        raise ValueError(f'Set {AGENT_DIR} to the absolute path of an existing MyPlace state directory')
    path = Path(directory)
    folder = path.lstat()
    database = (path / 'state.sqlite3').lstat()
    if (not stat.S_ISDIR(folder.st_mode) or not stat.S_ISREG(database.st_mode)
            or folder.st_uid != os.getuid() or database.st_uid != os.getuid()
            or folder.st_mode & 0o022 or database.st_mode & 0o077):
        raise ValueError('Use a state directory and private database owned by the current user, without symlinks')
    return _AgentStore(path / 'state.sqlite3')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Read or add MyPlace entries using an explicitly opted-in local store')
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('list', 'show', 'add', 'import'):
        sub = commands.add_parser(command)
        sub.add_argument('kind', choices=KINDS)
        if command == 'list':
            sub.add_argument('--query', default='')
            sub.add_argument('--tag', default='')
            sub.add_argument('--all', action='store_true', help='search both enabled views')
            sub.add_argument('--limit', type=int, default=30)
            sub.add_argument('--offset', type=int, default=0)
        elif command == 'show':
            sub.add_argument('id')
            sub.add_argument('--markdown', action='store_true', help='print just the original Markdown body')
        else:
            sub.description = 'Read a JSON entry from stdin. No files are opened by the command.'
    args = parser.parse_args(argv)
    try:
        store = _agent_store()
        if args.command == 'list':
            result = _list(store, None, args.kind, q=args.query, tag=args.tag, limit=args.limit,
                           offset=args.offset, scope='all' if args.all else 'view')
        elif args.command == 'show':
            result, _ = _get(store, None, args.kind, args.id)
            if args.markdown:
                sys.stdout.buffer.write(result['markdown'].encode('utf-8'))
                return 0
        else:
            payload = sys.stdin.buffer.read(REQUEST_LIMIT + 1)
            if len(payload) > REQUEST_LIMIT:
                raise HTTPException(413, 'Library request is too large')
            result, _ = _save(store, None, args.kind, _decode(payload), importing=args.command == 'import')
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + '\n').encode('utf-8'))
        return 0
    except HTTPException as exc:
        parser.exit(1, f'{exc.detail}\n')
    except ValueError as exc:
        parser.exit(1, f'{exc}\n')
    except (OSError, sqlite3.Error, RuntimeError):
        parser.exit(1, 'The opted-in MyPlace database could not be opened or used\n')


if __name__ == '__main__':
    raise SystemExit(main())
