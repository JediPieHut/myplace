"""Local Hermes publishers and data-only MyPlace tool packages."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import os
import sqlite3
from threading import Lock

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .registry import DATA_LIMIT, MANIFEST_LIMIT, decode_object, disk_catalog, encode, text, valid_id
from .store import Store


FORMAT = 'myplace-tool'
API = '/api/hermes-tools'
DEFINITION_FIELDS = ('id', 'title', 'description', 'metrics', 'columns')
MAX_FIELDS = 16
MAX_ROWS = 1000
MAX_ALERTS = 50


class ToolError(ValueError):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def require_fields(obj, keys, message):
    if not isinstance(obj, dict) or obj.keys() != keys:
        raise ToolError(message)


def validate_tool_manifest(package):
    """Validate and return a decoded portable tool package; raise ValueError on failure."""
    require_fields(package, {'format', 'version', 'definition', 'setup'},
                   'Expected exactly format, version, definition and setup in a tool package')
    if package['format'] != FORMAT or type(package['version']) is not int or package['version'] != 1:
        raise ToolError('Unsupported MyPlace tool package format or version')
    definition = package['definition']
    require_fields(definition, set(DEFINITION_FIELDS),
                   'Expected exactly id, title, description, metrics and columns in the definition')
    if not valid_id(definition['id']):
        raise ToolError('Tool ID must be lower kebab-case and at most 64 characters')
    if not text(definition['title'], 100) or not text(definition['description'], 1000, nonempty=False):
        raise ToolError('Invalid tool title or description')
    for group in ('metrics', 'columns'):
        fields = definition[group]
        if not isinstance(fields, list) or len(fields) > MAX_FIELDS:
            raise ToolError(f'{group} must be an array of up to {MAX_FIELDS} field definitions')
        keys = set()
        for field in fields:
            require_fields(field, {'key', 'label'}, 'Each field needs exactly a key and label')
            key = field['key']
            if not valid_id(key) or key in keys or not text(field['label'], 100):
                raise ToolError('Field keys must be lower kebab-case and unique within each group; labels cannot be blank')
            keys.add(key)
    setup = package['setup']
    if not isinstance(setup, list) or len(setup) > 12 or any(not text(step, 1000) for step in setup):
        raise ToolError('Setup must be an array of up to 12 plain-text steps')
    if len(encode(package).encode('utf-8')) > MANIFEST_LIMIT:
        raise ToolError('Tool package is too large', 413)
    return package


def validate_snapshot(snapshot, definition):
    require_fields(snapshot, {'metrics', 'rows', 'alerts'}, 'Expected exactly metrics, rows and alerts in the snapshot')
    if not isinstance(snapshot['rows'], list) or len(snapshot['rows']) > MAX_ROWS:
        raise ToolError(f'rows must be an array of up to {MAX_ROWS} objects')
    if snapshot['rows'] and not definition['columns']:
        raise ToolError('Declare columns before publishing rows')
    if not isinstance(snapshot['alerts'], list) or len(snapshot['alerts']) > MAX_ALERTS:
        raise ToolError(f'alerts must be an array of up to {MAX_ALERTS} alerts')

    def values(obj, keys):
        if not isinstance(obj, dict) or obj.keys() - keys:
            raise ToolError('Metrics and rows must be objects using only field keys declared in the definition')
        for value in obj.values():
            if (value is not None and type(value) not in {str, int, float, bool}
                    or isinstance(value, str) and len(value) > 4000
                    or type(value) is int and abs(value) > 2**53 - 1
                    or type(value) is float and not math.isfinite(value)):
                raise ToolError('Metric and row values must be short text, safe numbers, booleans or null')

    values(snapshot['metrics'], {field['key'] for field in definition['metrics']})
    columns = {field['key'] for field in definition['columns']}
    for row in snapshot['rows']:
        values(row, columns)
    for alert in snapshot['alerts']:
        require_fields(alert, {'level', 'message'}, 'Each alert needs exactly a level and message')
        if alert['level'] not in ('info', 'warning', 'error') or not text(alert['message'], 1000):
            raise ToolError('Alert needs a level of info, warning or error, and a message')
    return snapshot


class Tools:
    def __init__(self, store, plugins):
        self.store = store
        self.plugins = plugins
        self._lock = Lock()
        self._ready = False

    def prepare(self):
        with self._lock:
            if not self._ready:
                with self.store.session(write=True) as db:
                    db.execute('''CREATE TABLE IF NOT EXISTS hermes_tools (
                        id TEXT PRIMARY KEY, package TEXT NOT NULL, snapshot TEXT, published_at TEXT
                    )''')
                self._ready = True

    @staticmethod
    def _row(db, key):
        row = db.execute('SELECT package, snapshot, published_at FROM hermes_tools WHERE id = ?', (key,)).fetchone()
        if not row:
            raise ToolError('Unknown tool', 404)
        return json.loads(row[0]), json.loads(row[1]) if row[1] else None, row[2]

    def listing(self):
        self.prepare()
        with self.store.session() as db:
            return [json.loads(raw)['definition'] for raw, in db.execute('SELECT package FROM hermes_tools ORDER BY id')]

    def export(self, key):
        self.prepare()
        # Export reads only the portable package column, never the owner's snapshot.
        with self.store.session() as db:
            row = db.execute('SELECT package FROM hermes_tools WHERE id = ?', (key,)).fetchone()
            if not row:
                raise ToolError('Unknown tool', 404)
            return json.loads(row[0])

    def detail(self, key):
        self.prepare()
        with self.store.session() as db:
            package, snapshot, published_at = self._row(db, key)
            return {'definition': package['definition'], 'snapshot': snapshot,
                    'published_at': published_at, 'setup': package['setup']}

    def _occupied(self, db, key):
        return (key in disk_catalog(self.plugins)
                or db.execute('SELECT 1 FROM installed WHERE id = ? UNION ALL '
                              'SELECT 1 FROM imports WHERE id = ? UNION ALL '
                              'SELECT 1 FROM hermes_tools WHERE id = ?', (key, key, key)).fetchone() is not None)

    def preview(self, package):
        validate_tool_manifest(package)
        self.prepare()
        with self.store.session() as db:
            return {'package': package, 'installed': self._occupied(db, package['definition']['id'])}

    def install(self, package):
        validate_tool_manifest(package)
        self.prepare()
        definition = package['definition']
        key = definition['id']
        with self.store.session(write=True) as db:
            if self._occupied(db, key):
                raise ToolError('A tab already uses this ID', 409)
            db.execute('INSERT INTO hermes_tools (id, package) VALUES (?, ?)', (key, encode(package)))
        return definition

    def update(self, package, *, clear_results=False):
        validate_tool_manifest(package)
        self.prepare()
        definition = package['definition']
        key = definition['id']
        with self.store.session(write=True) as db:
            _, snapshot, published_at = self._row(db, key)
            if clear_results:
                snapshot = published_at = None
            elif snapshot is not None:
                try:
                    validate_snapshot(snapshot, definition)
                except ToolError as exc:
                    raise ToolError('The saved snapshot does not fit the new definition. '
                                    'Use --clear-results only if you intend to discard it.', 409) from exc
            db.execute('UPDATE hermes_tools SET package = ?, snapshot = ?, published_at = ? WHERE id = ?',
                       (encode(package), encode(snapshot) if snapshot is not None else None, published_at, key))
        return definition

    def publish(self, key, snapshot):
        self.prepare()
        with self.store.session(write=True) as db:
            package, _, _ = self._row(db, key)
            validate_snapshot(snapshot, package['definition'])
            published_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
            db.execute('UPDATE hermes_tools SET snapshot = ?, published_at = ? WHERE id = ?',
                       (encode(snapshot), published_at, key))
        return {'id': key, 'published_at': published_at}


def create_router(store, plugins):
    from .app import read_json

    router = APIRouter(prefix=API)
    tools = Tools(store, plugins)

    def checked(fn, *args):
        try:
            return fn(*args)
        except ToolError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.get('')
    def listing():
        return {'tools': tools.listing()}

    @router.post('/preview')
    async def preview(request: Request):
        package = await read_json(request, MANIFEST_LIMIT)
        return await run_in_threadpool(checked, tools.preview, package)

    @router.post('/import', status_code=201)
    async def install(request: Request):
        package = await read_json(request, MANIFEST_LIMIT)
        return await run_in_threadpool(checked, tools.install, package)

    @router.get('/{key}/export')
    def export(key: str):
        if not valid_id(key):
            raise HTTPException(404, 'Unknown tool')
        package = checked(tools.export, key)
        return JSONResponse(package, headers={'Content-Disposition': f'attachment; filename="{key}.tool.json"'})

    @router.get('/{key}')
    def detail(key: str):
        if not valid_id(key):
            raise HTTPException(404, 'Unknown tool')
        return checked(tools.detail, key)

    return router


def read_local_json(path, limit):
    with path.open('rb') as handle:
        body = handle.read(limit + 1)
    if len(body) > limit:
        raise ValueError(f'JSON input exceeds {limit} bytes')
    return decode_object(body)


def field_arg(value):
    key, separator, label = value.partition('=')
    if not separator:
        raise argparse.ArgumentTypeError('Expected KEY=LABEL')
    return {'key': key, 'label': label}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Create, share and publish results to local MyPlace tool tabs')
    parser.add_argument('--data-dir', '--state-dir', type=Path, help='Use the same state directory as MyPlace')
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('create', help='Write a portable package without installing it')
    create.add_argument('id')
    create.add_argument('--title', required=True)
    create.add_argument('--description', default='')
    create.add_argument('--metric', dest='metrics', type=field_arg, action='append', default=[])
    create.add_argument('--column', dest='columns', type=field_arg, action='append', default=[])
    create.add_argument('--setup', action='append', default=[], help='One owner setup step; repeat for more steps')
    create.add_argument('--output', type=Path, help='Write JSON to a new file as well as stdout')
    for action in ('install', 'update'):
        command = commands.add_parser(action, help=f'{action.capitalize()} a tool from a portable package')
        command.add_argument('package', type=Path)
        if action == 'update':
            command.add_argument('--clear-results', action='store_true', help='Discard the current snapshot')
    publish = commands.add_parser('publish', help='Replace the latest private snapshot')
    publish.add_argument('id')
    publish.add_argument('snapshot', type=Path)
    export = commands.add_parser('export', help='Export the definition and setup steps only')
    export.add_argument('id')
    export.add_argument('--output', type=Path, help='Write JSON to a new file as well as stdout')
    commands.add_parser('list', help='List installed definitions')
    commands.add_parser('show', help='Read one definition and its private snapshot').add_argument('id')
    args = parser.parse_args(argv)

    try:
        if args.command == 'create':
            definition = {key: getattr(args, key) for key in DEFINITION_FIELDS}
            result = validate_tool_manifest({'format': FORMAT, 'version': 1,
                                             'definition': definition, 'setup': args.setup})
        else:
            from .app import asset_root, default_state_dir

            state = Path(args.data_dir or os.environ.get('MYPLACE_DATA_DIR') or default_state_dir()).expanduser().resolve()
            plugins = Path(os.environ.get('MYPLACE_PLUGIN_DIR') or asset_root() / 'plugins').expanduser().resolve()
            tools = Tools(Store(state), plugins)
            match args.command:
                case 'install':
                    result = tools.install(read_local_json(args.package, MANIFEST_LIMIT))
                case 'update':
                    result = tools.update(read_local_json(args.package, MANIFEST_LIMIT), clear_results=args.clear_results)
                case 'publish':
                    result = tools.publish(args.id, read_local_json(args.snapshot, DATA_LIMIT))
                case 'export':
                    result = tools.export(args.id)
                case 'show':
                    result = tools.detail(args.id)
                case 'list':
                    result = tools.listing()
        body = encode(result)
        if output := getattr(args, 'output', None):
            with output.open('x', encoding='utf-8', newline='\n') as handle:
                handle.write(body + '\n')
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(',', ':')))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f'myplace.tools: {exc}\n')


if __name__ == '__main__':
    main()
