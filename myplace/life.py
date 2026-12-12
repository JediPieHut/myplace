"""Local life-progress snapshots and personal recipe library for MyPlace."""

import base64
from collections import Counter
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import sha256
from http.client import HTTPException as HTTPClientError, HTTPSConnection
from io import BytesIO
import json
from math import isfinite
import os
import re
import stat
from struct import unpack, unpack_from
from time import monotonic
from urllib.parse import urlencode, urlsplit
from uuid import uuid4
import zipfile
import zlib

from fastapi import APIRouter, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from .registry import disk_catalog, encode
from .store import installed, read_data, replace_data


_MIB = 1024 * 1024
_ARCHIVE_LIMIT = 24 * _MIB
_MEMBER_LIMIT = 3 * _MIB
_EXPANSION_LIMIT = 64 * _MIB
_PHOTO_LIMIT = 2 * _MIB
_RECIPE_LIMIT = 2000
_COMPLETION_LIMIT = 10000
_PROGRESS_KIND = 'life-progress-v1'
_RECIPE_ID = re.compile(r'[a-f0-9]{32}')


def _limit(message):
    raise HTTPException(413, message)


async def _body(request, mime, limit):
    if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() not in mime:
        raise HTTPException(415, 'Unsupported upload format')
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            _limit('Upload is too large')
        body.extend(chunk)
    return body


def _json(raw):
    def invalid(_value):
        raise ValueError('Non-finite number')

    return json.loads(raw.decode('utf-8-sig'), parse_constant=invalid)


def _text(value, bound, *, strict=False):
    if value is None:
        return ''
    if not isinstance(value, str):
        if strict:
            raise ValueError('Expected text')
        return ''
    # Reject isolated surrogate escapes before data reaches SQLite or a JSON response.
    value = value.strip()
    if '\x00' in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError('Invalid text')
    if strict and len(value) > bound:
        raise ValueError('Text field is too long')
    return value[:bound]


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:\d{2})?)?', value, re.ASCII):
        raise ValueError('Invalid completed_at')
    stamp = datetime.fromisoformat(value)
    return (stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc))


def _completion_rows(value):
    if isinstance(value, dict):
        value = value.get('items', value.get('tasks', value.get('results')))
    if not isinstance(value, list):
        raise ValueError('Expected a list of completions (or an object with an items array)')
    if len(value) > _COMPLETION_LIMIT:
        _limit('Too many completions')
    return value


def _completion(row):
    if not isinstance(row, dict):
        raise ValueError('Expected a completion object')
    stamp = _date(row.get('completed_at', row.get('completed_date')))
    labels = row.get('labels')
    labels = labels if isinstance(labels, list) else []
    area = _text(row.get('area'), 48)
    marked = row.get('achievement') is True
    for label in labels[:100]:
        if not isinstance(label, str):
            continue
        label = label.strip()
        if label.casefold().startswith(('life_', 'life:')) and not area:
            area = _text(label[5:].replace('_', ' ') if label[4] == '_' else label[5:], 48)
        if label.casefold() == 'achievement':
            marked = True
    identity = row.get('task_id', row.get('id'))
    identity = _text(str(identity) if type(identity) is int else identity, 128)
    return identity, stamp, area, marked


def _progress(events, source, window=None):
    unique = {}
    for index, (identity, stamp, area, marked) in enumerate(events):
        key = (identity or index, stamp)
        previous_area, previous_marked = unique.get(key, ('', False))
        unique[key] = (previous_area or area, previous_marked or marked)
    areas, months, days = Counter(), Counter(), set()
    marked = 0
    for (_, stamp), (area, flag) in unique.items():
        areas[area or 'Unassigned'] += 1
        months[stamp.date().isoformat()[:7]] += 1
        days.add(stamp.date())
        marked += flag
    best = run = 0
    previous = None
    for day in sorted(days):
        run = run + 1 if previous and (day - previous).days == 1 else 1
        best = max(best, run)
        previous = day
    total = len(unique)
    milestones = [(total >= 1, 'First completion'), (total >= 10, '10 completions'),
                  (total >= 50, '50 completions'), (best >= 7, '7-day completion streak')]
    return {
        'source': source, 'window': window, 'completed': total,
        'active_days': len(days), 'longest_streak_days': best,
        'areas': [{'area': key, 'completed': count} for key, count in sorted(areas.items(), key=lambda entry: (-entry[1], entry[0]))],
        'months': [{'month': key, 'completed': count} for key, count in sorted(months.items())],
        'marked_achievements': marked,
        'milestones': [label for earned, label in milestones if earned],
    }


def _todoist_page(token, params, timeout):
    # A fixed HTTPS peer, no redirects or proxy configuration, and no credential
    # in the URL or in errors returned to clients.
    connection = HTTPSConnection('api.todoist.com', timeout=timeout)
    try:
        endpoint = '/api/v1/tasks/completed/by_completion_date?' + urlencode(params)
        connection.request('GET', endpoint, headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError('Unexpected Todoist status')
        deadline = monotonic() + timeout
        content = bytearray()
        while True:
            if monotonic() > deadline:
                raise TimeoutError('Todoist response too slow')
            block = response.read1(65536)
            if not block:
                break
            if len(content) + len(block) > 2 * _MIB:
                raise ValueError('Todoist response too large')
            content.extend(block)
        return _json(content)
    finally:
        connection.close()


def fetch_todoist(token):
    end = datetime.now(timezone.utc).replace(microsecond=0)
    start = end - timedelta(days=30)
    params = {'since': start.isoformat(), 'until': end.isoformat(), 'limit': 100}
    deadline = monotonic() + 30
    rows, seen = [], set()
    for _ in range(100):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError('Todoist took too long')
        page = _todoist_page(token, params, min(remaining, 6))
        if not isinstance(page, dict):
            raise ValueError('Unexpected Todoist response')
        batch = _completion_rows(page)
        if len(rows) + len(batch) > _COMPLETION_LIMIT:
            raise ValueError('Todoist snapshot is too large')
        # Drop upstream text, account fields and links as soon as the page is read.
        for row in batch:
            identity, stamp, area, marked = _completion(row)
            rows.append({'id': identity, 'completed_at': stamp.isoformat(), 'area': area, 'achievement': marked})
        cursor = page.get('next_cursor')
        if cursor is None:
            return rows, {'days': 30, **{key: params[key] for key in ('since', 'until')}}
        if not isinstance(cursor, str) or not 1 <= len(cursor) <= 512 or cursor in seen:
            raise ValueError('Unexpected Todoist cursor')
        seen.add(cursor)
        params['cursor'] = cursor
    raise ValueError('Too many Todoist pages')


def _origin(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Expected an origin with a place name, latitude and longitude')
    name = _text(value.get('name'), 100, strict=True)
    lat, lon = value.get('lat'), value.get('lon')
    if not (name and type(lat) in {int, float} and type(lon) in {int, float}
            and -90 <= lat <= 90 and -180 <= lon <= 180 and isfinite(lat) and isfinite(lon)):
        raise ValueError('Enter an origin name, latitude from −90 to 90 and longitude from −180 to 180')
    return {'name': name, 'lat': round(lat, 5), 'lon': round(lon, 5)}


def _lines(value):
    if value is None:
        return []
    if isinstance(value, str):
        value = _text(value, 16000, strict=True).splitlines()
    if not isinstance(value, list) or len(value) > 600:
        raise ValueError('Expected recipe lines as text or a list')
    result = []
    for line in value:
        if isinstance(line, list) and all(isinstance(char, str) and len(char) == 1 for char in line):
            line = ''.join(line)  # Some Paprika exports use an array of characters per line.
        content = _text(line, 16000, strict=True)
        if content:
            result.append(content)
    if sum(map(len, result)) > 16000:
        raise ValueError('Recipe text is too long')
    return result


def _image_type(raw):
    # Only serve passive raster formats and bound the decoded pixel dimensions.
    if raw.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR') and len(raw) >= 33:
        width, height = unpack('>II', raw[16:24])
        if 0 < width <= 4096 and 0 < height <= 4096:
            return 'image/png'
    if raw.startswith(b'\xff\xd8'):
        index = 2
        while index < len(raw) - 4 and raw[index] == 255:
            index += 1
            if raw[index] == 255:
                continue
            marker = raw[index]
            index += 1
            size = int.from_bytes(raw[index:index + 2], 'big')
            if size < 2 or index + size > len(raw):
                break
            if marker in {0xC0, 0xC1, 0xC2} and size >= 8:
                height, width = unpack('>HH', raw[index + 3:index + 7])
                if 0 < width <= 4096 and 0 < height <= 4096:
                    return 'image/jpeg'
                break
            if marker in {0xDA, 0xD9}:
                break
            index += size
    return None


def _photo(row, strict):
    encoded = row.get('photo_data')
    if not encoded:
        return None, None
    try:
        if not isinstance(encoded, str) or len(encoded) > 4 * ((_PHOTO_LIMIT + 2) // 3):
            raise ValueError('Photo too large')
        raw = base64.b64decode(encoded, validate=True)
        mime = _image_type(raw) if len(raw) <= _PHOTO_LIMIT else None
        if mime:
            return raw, mime
    except ValueError:
        pass
    if strict:
        raise ValueError('Use a PNG or JPEG up to 2 MiB and 4096 pixels per side')
    return None, None


def _recipe(row, source):
    if not isinstance(row, dict):
        raise ValueError('Expected a recipe object')
    name = _text(row.get('name'), 160, strict=True)
    if not name:
        raise ValueError('Enter a recipe name')
    ingredients = _lines(row.get('ingredients'))
    directions = _lines(row.get('directions'))
    origin = _origin(row.get('origin'))
    categories = row.get('categories')
    tags = [_text(tag, 80) for tag in categories[:64]] if isinstance(categories, list) else []
    link = _text(row.get('source_url'), 2048)
    try:
        parsed = urlsplit(link)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username is not None:
            link = ''
    except ValueError:
        link = ''
    if source == 'paprika':
        uid = _text(row.get('uid'), 256).casefold()
        key = sha256(encode(['paprika', uid or [name, ingredients, directions]]).encode()).hexdigest()[:32]
    else:
        key = uuid4().hex
    photo, mime = _photo(row, strict=source == 'personal')
    result = {'id': key, 'name': name, 'collection': source, 'ingredients': ingredients, 'directions': directions,
              'origin': origin, 'categories': [tag for tag in tags if tag], 'source_url': link,
              'photo_path': f'/api/recipes/{key}/photo' if photo else None}
    for field, bound in (('servings', 80), ('source', 200), ('notes', 5000), ('description', 2000),
                         ('prep_time', 80), ('cook_time', 80), ('total_time', 80)):
        value = row.get(field)
        result[field] = _text(str(value) if type(value) is int else value, bound, strict=True)
    return result, photo, mime


def _member_ok(entry):
    name = entry.filename.rstrip('/')
    if (not name or '\\' in name or ':' in name or '\x00' in entry.orig_filename
            or any(part in {'', '.', '..'} for part in name.split('/'))
            or entry.flag_bits & 1
            or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
            or stat.S_IFMT(entry.external_attr >> 16) not in {0, stat.S_IFREG, stat.S_IFDIR}):
        raise ValueError('Unsafe or unsupported archive entry')


def _read_member(archive, entry, budget):
    limit = min(_MEMBER_LIMIT, budget[0])
    if entry.file_size > limit:
        _limit('Expanded recipe archive is too large')
    with archive.open(entry) as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        _limit('Expanded recipe archive is too large')
    budget[0] -= len(raw)
    return raw


def _validated_zip(raw, entry_limit):
    # ZipFile materializes everything in the central directory on open. Bound
    # the directory first, even if an archive lies about its entry count.
    end = raw.rfind(b'PK\x05\x06', max(0, len(raw) - 65557))
    if end < 0 or len(raw) - end < 22:
        raise ValueError('Missing ZIP directory')
    disk, directory_disk, disk_count, count, size, offset, comment = unpack_from('<4H2IH', raw, end + 4)
    if disk or directory_disk or disk_count != count or end + 22 + comment != len(raw) or offset + size != end:
        raise ValueError('Unsupported ZIP directory')
    if count > entry_limit or size > 512 * 1024:
        _limit('Recipe archive has too many entries')
    return zipfile.ZipFile(BytesIO(raw))


def _recipe_payload(raw, budget):
    if raw.startswith(b'\x1f\x8b'):
        limit = min(_MEMBER_LIMIT, budget[0])
        with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            _limit('Expanded recipe archive is too large')
        budget[0] -= len(raw)
    elif raw.startswith(b'PK\x03\x04'):
        # Some Paprika versions put one JSON file in a nested ZIP instead of gzip.
        with _validated_zip(raw, 1) as nested:
            entries = nested.infolist()
            if len(entries) != 1 or entries[0].is_dir():
                raise ValueError('Expected one JSON file in the recipe entry')
            _member_ok(entries[0])
            raw = _read_member(nested, entries[0], budget)
    return _json(raw)


def parse_paprika(body):
    budget = [_EXPANSION_LIMIT]
    result = []
    with _validated_zip(body, _RECIPE_LIMIT) as archive:
        entries = archive.infolist()
        if len(entries) > _RECIPE_LIMIT:
            _limit('Recipe archive has too many entries')
        names = set()
        for entry in entries:
            _member_ok(entry)
            name = entry.filename.casefold()
            if name in names:
                raise ValueError('Duplicate entry in the recipe archive')
            names.add(name)
            if entry.is_dir() or name.startswith('__macosx/') or name.split('/')[-1] == '.ds_store':
                continue
            if not name.endswith('.paprikarecipe'):
                raise ValueError('Expected .paprikarecipe entries in the archive')
            raw = _read_member(archive, entry, budget)
            result.append(_recipe(_recipe_payload(raw, budget), 'paprika'))
    if not result:
        raise ValueError('No recipes found in the archive')
    return result


def _recipe_table(db, *, create=False):
    if create:
        db.execute('''CREATE TABLE IF NOT EXISTS life_recipes (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, search_text TEXT NOT NULL, value TEXT NOT NULL,
            origin_name TEXT, lat REAL, lon REAL, photo BLOB, mime TEXT)''')
        return True
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='life_recipes'").fetchone() is not None


def _library_usage(db):
    return db.execute('SELECT count(*), coalesce(sum(coalesce(length(photo), 0) + length(CAST(value AS BLOB))), 0) FROM life_recipes').fetchone()


def _save_recipes(db, rows):
    _recipe_table(db, create=True)
    count, size = _library_usage(db)
    added = 0
    for recipe, photo, mime in rows:
        origin = recipe['origin'] or {}
        value = encode(recipe)
        search = '\n'.join((recipe['name'], *recipe['ingredients'], *recipe['categories'], origin.get('name', ''))).casefold()
        cursor = db.execute('INSERT OR IGNORE INTO life_recipes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                            (recipe['id'], recipe['name'], search, value, origin.get('name'), origin.get('lat'), origin.get('lon'), photo, mime))
        if cursor.rowcount:
            added += 1
            size += len(value.encode('utf-8')) + (len(photo) if photo else 0)
            if count + added > _RECIPE_LIMIT or size > _EXPANSION_LIMIT:
                _limit('Recipe library is full')
    return added


def _recipe_query(q, lat, lon):
    tokens = q.casefold().split()
    clause = ['instr(search_text, ?) > 0' for _ in tokens]
    values = list(tokens)
    if lat is not None or lon is not None:
        if lat is None or lon is None:
            raise HTTPException(422, 'Pass both latitude and longitude')
        clause.extend(('lat = ?', 'lon = ?'))
        values.extend((lat, lon))
    return ' WHERE ' + ' AND '.join(clause) if clause else '', values


def create_router(store, plugins):
    router = APIRouter(prefix='/api')

    def require(db, key):
        manifest, enabled = installed(db, key)
        available = manifest or disk_catalog(plugins).get(key)
        if not available or available['kind'] != key:
            raise HTTPException(404, 'Unknown tab')
        if not enabled:
            raise HTTPException(409, f'Install and enable {available["name"]} first')

    def revision(key):
        with store.session() as db:
            require(db, key)
            return read_data(db, key, _PROGRESS_KIND)[1] if key == 'todoist' else None

    def update_progress(report, expected):
        with store.session(write=True) as db:
            require(db, 'todoist')
            if read_data(db, 'todoist', _PROGRESS_KIND)[1] != expected:
                raise HTTPException(409, 'Progress changed while this upload or sync was running. Try again.')
            replace_data(db, 'todoist', _PROGRESS_KIND, encode(report))
        return report

    @router.get('/todoist')
    def life_progress():
        with store.session() as db:
            require(db, 'todoist')
            value, _ = read_data(db, 'todoist', _PROGRESS_KIND)
        return {'api_configured': bool(os.environ.get('MYPLACE_TODOIST_TOKEN', '').strip()),
                'report': json.loads(value) or None}

    @router.post('/todoist/import')
    async def import_progress(request: Request):
        expected = await run_in_threadpool(revision, 'todoist')
        body = await _body(request, {'application/json'}, 4 * _MIB)

        def load():
            try:
                return _progress(map(_completion, _completion_rows(_json(body))), 'export')
            except (ValueError, RecursionError, OverflowError) as exc:
                raise HTTPException(422, 'Invalid completion export. Expected JSON records with a valid completed_at date.') from exc

        return await run_in_threadpool(lambda: update_progress(load(), expected))

    @router.post('/todoist/sync')
    def sync_progress():
        expected = revision('todoist')
        token = os.environ.get('MYPLACE_TODOIST_TOKEN', '').strip()
        if not token:
            raise HTTPException(409, 'Todoist API is not enabled on this server')
        try:
            rows, window = fetch_todoist(token)
            report = _progress(map(_completion, rows), 'todoist', window)
        except (HTTPClientError, OSError, ValueError, RecursionError, OverflowError, HTTPException) as exc:
            raise HTTPException(502, 'Todoist sync failed. Your previous report is unchanged.') from exc
        return update_progress(report, expected)

    @router.get('/recipes')
    def list_recipes(q: str = Query('', max_length=160), offset: int = Query(0, ge=0, le=_RECIPE_LIMIT),
                     limit: int = Query(24, ge=1, le=60), lat: float | None = Query(None, ge=-90, le=90),
                     lon: float | None = Query(None, ge=-180, le=180)):
        where, values = _recipe_query(q, lat, lon)
        map_where, map_values = _recipe_query(q, None, None)
        with store.session() as db:
            require(db, 'recipes')
            if not _recipe_table(db):
                return {'total': 0, 'recipes': [], 'origins': []}
            total, = db.execute('SELECT count(*) FROM life_recipes' + where, values).fetchone()
            rows = db.execute('SELECT value FROM life_recipes' + where + ' ORDER BY name COLLATE NOCASE, id LIMIT ? OFFSET ?',
                              [*values, limit, offset]).fetchall()
            origins = db.execute('SELECT origin_name, lat, lon, count(*) FROM life_recipes' + map_where
                                 + (' AND ' if map_where else ' WHERE ') + 'origin_name IS NOT NULL'
                                 ' GROUP BY origin_name, lat, lon ORDER BY origin_name, lat, lon', map_values).fetchall()
        keys = ('name', 'lat', 'lon', 'count')
        return {'total': total, 'recipes': [json.loads(row[0]) for row in rows],
                'origins': [dict(zip(keys, row)) for row in origins]}

    @router.get('/recipes/export')
    def export_recipes(q: str = Query('', max_length=160)):
        where, values = _recipe_query(q, None, None)
        with store.session() as db:
            require(db, 'recipes')
            rows = db.execute('SELECT value FROM life_recipes' + where + ' ORDER BY name COLLATE NOCASE, id', values).fetchall() if _recipe_table(db) else []
        # Stored documents are already serialized and validated. Avoid materializing
        # an additional tree for a potentially large full-library download.
        body = '{"schema_version":1,"recipes":[' + ','.join(row[0] for row in rows) + ']}'
        return Response(body, media_type='application/json', headers={'Content-Disposition': 'attachment; filename="myplace-recipes.json"'})

    @router.post('/recipes/import')
    async def import_recipes(request: Request):
        await run_in_threadpool(revision, 'recipes')
        body = await _body(request, {'application/octet-stream', 'application/zip', 'application/x-zip-compressed'}, _ARCHIVE_LIMIT)

        def load():
            try:
                rows = parse_paprika(body)
            except (ValueError, RuntimeError, RecursionError, EOFError, OSError, zipfile.BadZipFile, zlib.error) as exc:
                raise HTTPException(422, 'Invalid .paprikarecipes archive. No recipes were added.') from exc
            with store.session(write=True) as db:
                require(db, 'recipes')
                added = _save_recipes(db, rows)
            return {'added': added, 'skipped': len(rows) - added}

        return await run_in_threadpool(load)

    @router.post('/recipes', status_code=201)
    async def add_recipe(request: Request):
        await run_in_threadpool(revision, 'recipes')
        body = await _body(request, {'application/json'}, _MEMBER_LIMIT)

        def save():
            try:
                row = _recipe(_json(body), 'personal')
            except (ValueError, RecursionError) as exc:
                detail = 'Invalid recipe JSON' if isinstance(exc, (json.JSONDecodeError, UnicodeError, RecursionError)) else str(exc)
                raise HTTPException(422, detail) from exc
            with store.session(write=True) as db:
                require(db, 'recipes')
                _save_recipes(db, [row])
            return row[0]

        return await run_in_threadpool(save)

    def find_recipe(db, recipe_id, columns):
        # columns is a compile-time literal at each call site.
        if _RECIPE_ID.fullmatch(recipe_id) and _recipe_table(db):
            result = db.execute(f'SELECT {columns} FROM life_recipes WHERE id = ?', (recipe_id,)).fetchone()
            if result:
                return result
        raise HTTPException(404, 'Recipe not found')

    @router.get('/recipes/{recipe_id}/photo')
    def recipe_photo(recipe_id: str):
        with store.session() as db:
            require(db, 'recipes')
            photo, mime = find_recipe(db, recipe_id, 'photo, mime')
        if photo is None:
            raise HTTPException(404, 'Recipe photo not found')
        return Response(photo, media_type=mime, headers={'X-Content-Type-Options': 'nosniff'})

    @router.put('/recipes/{recipe_id}/origin')
    async def set_origin(recipe_id: str, request: Request):
        await run_in_threadpool(revision, 'recipes')
        body = await _body(request, {'application/json'}, 4096)
        try:
            payload = _json(body)
            if not isinstance(payload, dict) or set(payload) != {'origin'}:
                raise ValueError('Expected an origin field')
            origin = _origin(payload['origin'])
        except (ValueError, RecursionError) as exc:
            detail = 'Invalid origin JSON' if isinstance(exc, (json.JSONDecodeError, UnicodeError, RecursionError)) else str(exc)
            raise HTTPException(422, detail) from exc

        def save():
            with store.session(write=True) as db:
                require(db, 'recipes')
                raw, = find_recipe(db, recipe_id, 'value')
                recipe = json.loads(raw)
                recipe['origin'] = origin
                value = encode(recipe)
                growth = len(value.encode('utf-8')) - len(raw.encode('utf-8'))
                if growth > 0 and _library_usage(db)[1] + growth > _EXPANSION_LIMIT:
                    _limit('Recipe library is full')
                location = origin or {}
                search = '\n'.join((recipe['name'], *recipe['ingredients'], *recipe['categories'], location.get('name', ''))).casefold()
                db.execute('UPDATE life_recipes SET value = ?, search_text = ?, origin_name = ?, lat = ?, lon = ? WHERE id = ?',
                           (value, search, location.get('name'), location.get('lat'), location.get('lon'), recipe_id))
            return recipe

        return await run_in_threadpool(save)

    return router
