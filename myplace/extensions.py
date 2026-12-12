"""Editable source exports and explicit, isolated local customisations."""

import argparse
from base64 import b64encode
import hashlib
from html import escape
import io
from pathlib import Path
import re
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

from fastapi import APIRouter, HTTPException, Response

from ._local_files import local_path, open_directory, open_regular
from .registry import MANIFEST_LIMIT, decode_object, encode, valid_id, validate_manifest


BUILTIN = {
    'agents': ('MyPlaceTelemetry', ('telemetry.js',), 'telemetry.css'),
    'budget': ('MyPlaceBudget', ('paycycle/core.js', 'paycycle/budget.js'), 'paycycle/budget.css'),
    'games': ('MyPlaceTools', ('tools.js',), 'tools.css'),
    'ideas': ('MyPlaceLibrary', ('library.js',), 'library.css'),
    'listings': ('MyPlaceWatches', ('watches.js',), 'watches.css'),
    'media': ('MyPlaceMedia', ('media.js',), 'media.css'),
    'recipes': ('MyPlaceLife', ('life.js',), 'life.css'),
    'research': ('MyPlaceLibrary', ('library.js',), 'library.css'),
    'system': ('MyPlaceTelemetry', ('telemetry.js',), 'telemetry.css'),
    'todoist': ('MyPlaceLife', ('life.js',), 'life.css'),
}
COMMON_FILES = frozenset({
    'manifest.json', 'extension.json', 'README.md', 'LICENSE', 'fixture.json', 'preview.html',
    'harness.js', 'plugin.js', 'base.css', 'plugin.css',
})
MAX_FILE = 256 * 1024
MAX_PACK = 1024 * 1024
SHA = re.compile(r'[0-9a-f]{64}', re.ASCII)
GITHUB = re.compile(
    r'https://raw\.githubusercontent\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+/[0-9a-f]{40}'
    r'(?:/[A-Za-z0-9_.-]+)+', re.ASCII,
)
PREVIEW_CSP = ("default-src 'none'; script-src data:; style-src data:; img-src data:; "
               "connect-src 'none'; worker-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'")
SANDBOX = 'allow-scripts allow-forms'
FRAME_CSP = f"{PREVIEW_CSP}; frame-ancestors 'self'; sandbox {SANDBOX}"


def github_url(url):
    if (not isinstance(url, str) or len(url) > 1024 or not GITHUB.fullmatch(url)
            or {'.', '..'}.intersection(url.split('/'))):
        raise ValueError('Use a raw.githubusercontent.com URL pinned to a full commit SHA.')
    return url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_public_file(url, limit):
    # No redirect, credentials, cookies or environment proxy. Never fetch other hosts.
    request = Request(github_url(url), headers={'Accept': 'application/octet-stream'})
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=5) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError('The GitHub file is too large.')
    return body


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value):
    return (encode(value) + '\n').encode('utf-8')


def _read(source, name, limit):
    content = source.read(limit + 1)
    if len(content) > limit:
        raise ValueError(f'File is too large: {name}')
    return content


def read_file(path, limit=MAX_FILE):
    with open_regular(path) as source:
        return _read(source, path.name, limit)


def zip_bytes(files):
    out = io.BytesIO()
    with ZipFile(out, 'w', compression=ZIP_DEFLATED) as archive:
        for name, value in sorted(files.items()):
            # writestr with an explicit ZipInfo uses a fixed date, unlike passing a name.
            archive.writestr(ZipInfo(name), value, compress_type=ZIP_DEFLATED)
    return out.getvalue()


def source_layout(version_bytes, manifest_bytes):
    version = decode_object(version_bytes)
    if version.keys() != {'schema'} or type(version['schema']) is not int or version['schema'] not in {1, 2}:
        raise ValueError('Unsupported source pack format.')
    manifest = validate_manifest(decode_object(manifest_bytes))
    kind, key = manifest['kind'], manifest['id']
    if kind != 'tracker' and (key not in BUILTIN or key != kind):
        raise ValueError('Use a tracker manifest for a new tab ID.')
    if version['schema'] == 1:
        # Already reviewed v1 snapshots contain their own launch script and renderer.
        renderer = (None, ('renderer.js',), 'renderer.css')
    elif kind == 'tracker' and key not in BUILTIN:
        renderer = ('MyPlaceTracker', ('tracker.js',), 'tracker.css')
    elif key == kind:
        renderer = BUILTIN[key]
    else:
        raise ValueError('A built-in source pack must keep its tab kind.')
    return manifest, renderer


def source_names(renderer):
    _, scripts, stylesheet = renderer
    return COMMON_FILES | set(scripts) | {stylesheet}


def file_limit(name):
    # The generated HTML contains base64 copies of all assets so it opens under file://.
    return MAX_PACK if name == 'preview.html' else MANIFEST_LIMIT if name == 'manifest.json' else MAX_FILE


def check_source(files):
    if not COMMON_FILES <= files.keys() or sum(map(len, files.values())) > MAX_PACK:
        raise ValueError('Unexpected files or source pack is too large.')
    if any(len(value) > file_limit(name) for name, value in files.items()):
        raise ValueError('A source file is too large.')
    manifest, renderer = source_layout(files['extension.json'], files['manifest.json'])
    if files.keys() != source_names(renderer):
        raise ValueError('Unexpected files in the source pack.')
    for value in files.values():
        value.decode('utf-8')
    return manifest, renderer, decode_object(files['fixture.json'])


def pack_directory(path):
    def read(directory, name, filename=None):
        with directory.reader(filename or name) as source:
            return _read(source, name, file_limit(name))

    with open_directory(path) as directory:
        files = {name: read(directory, name) for name in ('extension.json', 'manifest.json')}
        _, renderer = source_layout(files['extension.json'], files['manifest.json'])
        names = source_names(renderer)
        top = {name for name in names if '/' not in name}
        directories = {name.split('/', 1)[0] for name in names - top}
        if set(directory.names()) != top | directories:
            raise ValueError('Choose a source folder with exactly the documented files.')
        files.update((name, read(directory, name)) for name in top - files.keys())
        for folder in directories:
            prefix = folder + '/'
            expected = {name[len(prefix):] for name in names if name.startswith(prefix)}
            with directory.child(folder) as child:
                if set(child.names()) != expected:
                    raise ValueError('Unexpected renderer directory contents.')
                files.update((prefix + name, read(child, prefix + name, name)) for name in expected)
    check_source(files)
    return zip_bytes(files)


def unpack(raw):
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if (len(entries) > len(COMMON_FILES) + 3 or len({e.filename for e in entries}) != len(entries)
                    or sum(e.file_size for e in entries) > MAX_PACK
                    or any(e.file_size > file_limit(e.filename) for e in entries)):
                raise ValueError('Invalid source archive.')
            files = {e.filename: archive.read(e) for e in entries}
    except (BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError('Invalid source archive.') from exc
    check_source(files)
    return files


def snapshot_write(path, value):
    path = local_path(path)
    with open_directory(path.parent, create=True) as directory:
        directory.snapshot(path.name, value)


class LocalExtensions:
    def __init__(self, state):
        self.root = Path(state) / 'extensions'

    def revision_path(self, key, digest):
        if not valid_id(key) or not isinstance(digest, str) or not SHA.fullmatch(digest):
            raise ValueError('Invalid tab ID or SHA-256.')
        return self.root / key / f'{digest}.zip'

    def pointer(self, key):
        if not valid_id(key):
            raise ValueError('Invalid tab ID.')
        return self.root / key / 'active'

    def revision(self, key, digest):
        raw = read_file(self.revision_path(key, digest), MAX_PACK + MAX_FILE)
        if sha256(raw) != digest:
            raise ValueError('Source pack no longer matches its reviewed SHA-256.')
        files = unpack(raw)
        if decode_object(files['manifest.json'])['id'] != key:
            raise ValueError('The source pack belongs to a different tab.')
        return files

    def install(self, path, digest):
        raw = pack_directory(path)
        if sha256(raw) != digest:
            raise ValueError('The source does not match the reviewed SHA-256.')
        key = decode_object(unpack(raw)['manifest.json'])['id']
        snapshot_write(self.revision_path(key, digest), raw)
        return key, digest

    def activate(self, key, digest):
        self.revision(key, digest)
        snapshot_write(self.pointer(key), (digest + '\n').encode('ascii'))

    def deactivate(self, key):
        path = self.pointer(key)
        try:
            with open_directory(path.parent) as directory:
                directory.unlink(path.name)
        except FileNotFoundError:
            pass

    def active(self, key):
        digest = read_file(self.pointer(key), 65).decode('ascii').strip()
        if not SHA.fullmatch(digest):
            raise ValueError('Invalid active SHA-256.')
        return digest


def render_preview(files, *, isolated=False):
    manifest, (renderer, modules, stylesheet), fixture = check_source(files)
    payload = {'tab': manifest, 'fixture': fixture, 'renderer': renderer}
    bootstrap = f'window.MyPlacePreview = JSON.parse({encode(encode(payload))});'.encode('utf-8')

    def uri(mime, value):
        return f'data:{mime};base64,{b64encode(value).decode("ascii")}'

    styles = ''.join(f'<link rel="stylesheet" href="{uri("text/css", files[name])}">'
                     for name in ('base.css', stylesheet, 'plugin.css'))
    scripts = ''.join(f'<script src="{uri("text/javascript", code)}"></script>'
                      for code in (bootstrap, *(files[name] for name in ('harness.js', *modules, 'plugin.js'))))
    title = escape(manifest['name'])
    head = ('<!doctype html><html lang="en" data-theme="aurora"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{title} preview</title>')
    # The server applies the sandbox in its CSP header; file:// uses a sandboxed srcdoc.
    policy = '' if isolated else f'<meta http-equiv="Content-Security-Policy" content="{escape(PREVIEW_CSP, quote=False)}">'
    frame = (f'{head}{policy}{styles}</head><body class="myplace-preview-page"><main class="myplace-preview">'
             f'<header><h1 id="plugin-title">{title}</h1><p class="muted">Fictional data. Changes reset on reload.</p>'
             '<div id="plugin-actions" class="actions"></div></header><div id="plugin-root"></div>'
             f'</main>{scripts}</body></html>')
    if isolated:
        return frame.encode('utf-8')
    return (f'{head}<style>body{{margin:0}}iframe{{display:block;border:0;width:100%;height:100vh}}</style>'
            f'</head><body><iframe sandbox="{SANDBOX}" title="{escape(manifest["name"])} preview" '
            f'srcdoc="{escape(frame)}"></iframe></body></html>').encode('utf-8')


def source_files(assets, static, key):
    packages = assets / 'packages'
    manifest_bytes = read_file(assets / 'plugins' / key / 'manifest.json', MANIFEST_LIMIT)
    manifest = validate_manifest(decode_object(manifest_bytes), expected_id=key)
    if manifest['kind'] != key:
        raise ValueError('Bundled tab kind changed.')
    _, modules, stylesheet = BUILTIN[key]
    fixtures = decode_object(read_file(packages / 'fixtures.json'))
    if not isinstance(fixtures.get(key), dict):
        raise ValueError('Missing fictional example.')
    readme = (read_file(packages / 'README.template.md').decode('utf-8')
              .replace('{{name}}', manifest['name']).replace('{{id}}', key)
              .replace('{{assets}}', ', '.join(f'`{name}`' for name in (*modules, stylesheet))))
    files = {
        'manifest.json': manifest_bytes, 'extension.json': json_bytes({'schema': 2}),
        'README.md': readme.encode('utf-8'), 'LICENSE': read_file(assets / 'LICENSE'),
        'fixture.json': json_bytes(fixtures[key]), 'preview.html': b'',
        'harness.js': read_file(packages / 'harness.js'),
        'plugin.js': read_file(packages / 'plugin.template.js'),
        'base.css': read_file(static / 'style.css'),
        'plugin.css': read_file(packages / 'plugin.template.css'),
    }
    files.update((name, read_file(static / name)) for name in (*modules, stylesheet))
    files['preview.html'] = render_preview(files)
    check_source(files)
    return files


def attachment(data, filename, media_type):
    return Response(data, media_type=media_type, headers={'Content-Disposition': f'attachment; filename="{filename}"',
                                                         'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


def extension_router(assets, static, state):
    assets, static = Path(assets), Path(static)
    router = APIRouter(prefix='/api/extensions')
    local = LocalExtensions(state)

    @router.get('')
    def catalogue():
        entries = []
        for key in BUILTIN:
            try:
                manifest = validate_manifest(decode_object(read_file(assets / 'plugins' / key / 'manifest.json', MANIFEST_LIMIT)), expected_id=key)
                if manifest['kind'] != key:
                    continue
            except (OSError, ValueError):
                continue
            entries.append({'id': key, 'name': manifest['name'], 'source': f'/api/extensions/{key}/source.zip',
                            'context': f'/api/extensions/{key}/agent-context.json'})
        return {'tabs': entries}

    def source_for(key):
        if key not in BUILTIN:
            raise HTTPException(404, 'No bundled source pack for this tab.')
        try:
            return source_files(assets, static, key)
        except (OSError, ValueError) as exc:
            raise HTTPException(503, 'Bundled source assets are unavailable.') from exc

    @router.get('/{key}/source.zip')
    def source(key: str):
        return attachment(zip_bytes(source_for(key)), f'{key}-source.zip', 'application/zip')

    @router.get('/{key}/agent-context.json')
    def context(key: str):
        files = source_for(key)
        info = {
            'manifest': decode_object(files['manifest.json']), 'source_sha256': sha256(zip_bytes(files)),
            'fictional_fixture': decode_object(files['fixture.json']),
            'source_files': sorted(files), 'source_pack': f'{key}-source.zip',
            'instructions': ('Ask what I want to change. Read this JSON and the matching source pack README. Work on an unpacked copy. '
                             'Use fictional data only. Do not read my MyPlace data directory, install, activate, upload, or run '
                             'downloaded code without my permission. Show the diff, test steps and undo command.'),
        }
        return attachment(json_bytes(info), f'{key}-agent-context.json', 'application/json')

    @router.get('/community')
    def community():
        try:
            index = decode_object(read_file(assets / 'packages' / 'community.json', MANIFEST_LIMIT))
            for entry in index['entries']:
                entry['path'] = f'/api/extensions/community/{entry["file"]}'
            return index
        except (OSError, ValueError):
            raise HTTPException(503, 'Bundled community index is unavailable.') from None

    @router.get('/community/{filename}')
    def community_file(filename: str):
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,90}(?:\.tool)?\.json', filename):
            raise HTTPException(404, 'Unknown example.')
        entry = next((e for e in community()['entries'] if e['file'] == filename), None)
        if not entry or entry['kind'] not in {'tracker', 'tool'}:
            raise HTTPException(404, 'Unknown example.')
        try:
            body = read_file(assets / 'packages' / filename, MANIFEST_LIMIT)
            if sha256(body) != entry['sha256']:
                raise ValueError('Example checksum mismatch')
            manifest = decode_object(body)
            definition = manifest.get('definition') if entry['kind'] == 'tool' else manifest
            if not isinstance(definition, dict) or definition.get('id') != entry['id']:
                raise ValueError('Unexpected example ID')
            if entry['kind'] == 'tool':
                from .tools import validate_tool_manifest
                validate_tool_manifest(manifest)
            else:
                validate_manifest(manifest, community=True)
        except (OSError, ValueError):
            raise HTTPException(503, 'Bundled example is unavailable.') from None
        return attachment(body, filename, 'application/json')

    @router.post('/github')
    def github(url: str, kind: str, digest: str = ''):
        if (kind not in {'index', 'tracker', 'tool', 'source'} or
                (kind == 'index' and digest) or (kind != 'index' and not SHA.fullmatch(digest))):
            raise HTTPException(422, 'Invalid community file type or SHA-256.')
        try:
            body = fetch_public_file(url, MAX_PACK if kind == 'source' else MANIFEST_LIMIT)
            if digest and sha256(body) != digest:
                raise ValueError('Downloaded file failed its SHA-256 check.')
            if kind == 'tracker':
                validate_manifest(decode_object(body), community=True)
            if kind == 'tool':
                from .tools import validate_tool_manifest
                validate_tool_manifest(decode_object(body))
            if kind == 'index':
                decode_object(body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (OSError, URLError):
            raise HTTPException(502, 'Could not load the pinned GitHub file.') from None
        return attachment(body, 'community-source.zip' if kind == 'source' else 'community.json', 'application/octet-stream')

    @router.get('/{key}/local')
    def local_status(key: str):
        try:
            digest = local.active(key)
            local.revision(key, digest)
        except (OSError, ValueError):
            return {'active': False}
        return {'active': True, 'sha256': digest, 'frame': f'/api/extensions/{key}/frame/{digest}'}

    @router.get('/{key}/frame/{digest}')
    def frame(key: str, digest: str):
        try:
            if local.active(key) != digest:
                raise ValueError('Not active')
            body = render_preview(local.revision(key, digest), isolated=True)
        except (OSError, ValueError):
            raise HTTPException(404, 'No active reviewed customisation.') from None
        # The app's middleware must preserve this policy and SAMEORIGIN on this response.
        return Response(body, media_type='text/html', headers={
            'Content-Security-Policy': FRAME_CSP, 'X-Frame-Options': 'SAMEORIGIN',
            'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff',
        })

    return router


def main(argv=None):
    import os

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', type=Path, default=Path(os.environ.get('MYPLACE_DATA_DIR') or
                        Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / 'myplace'))
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('preview', 'digest', 'install'):
        sub = commands.add_parser(command)
        sub.add_argument('source', type=Path)
        if command == 'install':
            sub.add_argument('--sha256', required=True)
    for command in ('activate', 'deactivate'):
        sub = commands.add_parser(command)
        sub.add_argument('id')
        if command == 'activate':
            sub.add_argument('sha256')
    args = parser.parse_args(argv)
    local = LocalExtensions(args.state_dir)
    try:
        if args.command == 'preview':
            files = unpack(pack_directory(args.source))
            files['preview.html'] = render_preview(files)
            check_source(files)
            snapshot_write(args.source / 'preview.html', files['preview.html'])
            print(args.source / 'preview.html')
        elif args.command == 'digest':
            print(sha256(pack_directory(args.source)))
        elif args.command == 'install':
            key, digest = local.install(args.source, args.sha256)
            print(f'Installed but not activated: {key} {digest}')
        elif args.command == 'activate':
            local.activate(args.id, args.sha256)
            print(f'Available to run locally: {args.id} {args.sha256}')
        else:
            local.deactivate(args.id)
            print(f'Deactivated: {args.id}')
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()