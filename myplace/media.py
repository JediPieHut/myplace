"""Server-side adapters for the built-in Media tab."""

from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException as HTTPClientError, HTTPSConnection
from http.cookies import CookieError, SimpleCookie
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import stat
from typing import Literal
from urllib.parse import SplitResult, quote, quote_plus, urlencode, urlsplit
from xml.etree import ElementTree

from fastapi import APIRouter, Depends, HTTPException, Response

from .registry import disk_catalog
from .store import installed


_NAMES = {'sonarr': 'Sonarr', 'radarr': 'Radarr', 'plex': 'Plex', 'qbittorrent': 'qBittorrent'}
_ARR = {'sonarr': ('/api/v3/series', 'tvdbId', 'tvdb'), 'radarr': ('/api/v3/movie', 'tmdbId', 'tmdb')}
_AUTH = {'sonarr': ('API_KEY',), 'radarr': ('API_KEY',), 'plex': ('TOKEN',), 'qbittorrent': ('USERNAME', 'PASSWORD')}
Arr = Literal['sonarr', 'radarr']
Service = Literal['sonarr', 'radarr', 'plex', 'qbittorrent']
_NO_STORE = {'Cache-Control': 'no-store'}
_CONFIG_LIMIT = 4096
_RESPONSE_LIMIT = 4 * 1024 * 1024
_ID_LIMIT = 2**31 - 1


@dataclass(frozen=True, repr=False)
class _Service:
    url: SplitResult
    auth: tuple[str, ...]
    quality: int | None = None
    root: str = ''
    search_on_add: bool = False

    @property
    def can_add(self):
        return self.quality is not None and bool(self.root)


class _UpstreamError(Exception):
    pass


def _problem(status, detail):
    return HTTPException(status, detail, headers=_NO_STORE)


def _setting(env, name, key):
    name = f'MYPLACE_MEDIA_{name.upper()}_{key}'
    location = env.get(name + '_FILE')
    value = env.get(name, '')
    if location:
        if value:
            raise ValueError('Specify either the variable or its file')
        fd = os.open(Path(location).expanduser(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as handle:
            mode = os.fstat(handle.fileno()).st_mode
            if not stat.S_ISREG(mode) or mode & 0o077:
                raise ValueError('Expected a private regular file')
            value = handle.read(_CONFIG_LIMIT + 1).decode('utf-8').rstrip('\r\n')
    if len(value) > _CONFIG_LIMIT or any(not c.isprintable() for c in value):
        raise ValueError('Invalid setting')
    return value


def _loopback(host):
    if host == 'localhost':
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _base_url(value):
    url = urlsplit(value)
    host = url.hostname
    if (url.scheme not in ('http', 'https') or not host or url.username is not None or url.port == 0
            or any(c in value for c in ('?', '#')) or value != value.strip()
            or not re.fullmatch(r'[A-Za-z0-9.:-]+', host)
            or not re.fullmatch(r'(?:/[A-Za-z0-9._~-]+)*/?', url.path)
            or {'.', '..'} & set(url.path.split('/'))
            or (url.scheme == 'http' and not _loopback(host))):
        raise ValueError('Invalid service URL')
    return url


def _service_config(env, name):
    try:
        address = _setting(env, name, 'URL')
        auth = tuple(_setting(env, name, key) for key in _AUTH[name])
        if not (address or any(auth)):
            return 'not_configured', None
        if not address or not all(auth) or (name != 'qbittorrent' and not re.fullmatch(r'[!-~]{1,512}', auth[0])):
            raise ValueError('Incomplete service settings')
        url = _base_url(address)
    except (OSError, ValueError, RuntimeError):
        return 'invalid_config', None
    if name not in _ARR:
        return 'configured', _Service(url, auth)
    try:
        quality = _setting(env, name, 'QUALITY_PROFILE_ID')
        root = _setting(env, name, 'ROOT_FOLDER')
        search = _setting(env, name, 'SEARCH_ON_ADD')
        if ((quality and (not re.fullmatch(r'[0-9]{1,10}', quality) or not _id(int(quality))))
                or search not in ('', '0', '1')):
            raise ValueError('Invalid add settings')
    except (OSError, ValueError, RuntimeError):
        # Invalid write settings do not disable search or the queue.
        return 'configured', _Service(url, auth)
    return 'configured', _Service(url, auth, int(quality) if quality else None, root, search == '1')


def _request(service, path, *, params=None, method='GET', body=None, headers=None):
    url = service.url
    # HTTPConnection does not follow redirects, forward client headers or honor proxy env vars.
    connect = HTTPSConnection if url.scheme == 'https' else HTTPConnection
    target = url.path.rstrip('/') + path
    if params:
        target += '?' + urlencode(params)
    request_headers = {'Accept': 'application/json', **(headers or {})}
    try:
        with closing(connect(url.hostname, url.port, timeout=5)) as connection:
            connection.request(method, target, body=body, headers=request_headers)
            with closing(connection.getresponse()) as result:
                if not 200 <= result.status < 300:
                    raise _UpstreamError from None
                data = result.read(_RESPONSE_LIMIT + 1)
                if len(data) > _RESPONSE_LIMIT:
                    raise _UpstreamError from None
                return data, result.getheaders()
    except (OSError, HTTPClientError, ValueError):
        raise _UpstreamError from None


def _json(service, path, expected, **kwargs):
    data, _ = _request(service, path, **kwargs)
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        raise _UpstreamError from None
    if not isinstance(value, expected):
        raise _UpstreamError
    return value


def _arr_json(service, path, expected, *, payload=None, params=None):
    headers = {'X-Api-Key': service.auth[0]}
    if payload is None:
        return _json(service, path, expected, headers=headers, params=params)
    headers['Content-Type'] = 'application/json'
    return _json(service, path, expected, method='POST', headers=headers, body=json.dumps(payload).encode())


def _id(value):
    return value if type(value) is int and 0 < value <= _ID_LIMIT else None


def _title(value):
    return value.strip() if isinstance(value, str) and value.strip() and len(value) <= 500 else None


def _text(service, value):
    value = ''.join(c for c in value if c.isprintable()).strip()
    for secret in sorted(set(service.auth), key=len, reverse=True):
        for form in {secret, quote(secret, safe=''), quote_plus(secret)}:
            value = value.replace(form, '[redacted]')
    return value[:500]


def _search(service, name, term):
    path, key, _ = _ARR[name]
    rows = _arr_json(service, path + '/lookup', list, params={'term': term})
    results = {}
    for row in rows:
        if not isinstance(row, dict) or not (provider_id := _id(row.get(key))) or not (title := _title(row.get('title'))):
            continue
        year = row.get('year')
        results.setdefault(provider_id, {'title': _text(service, title), 'id': provider_id,
                                         'year': year if type(year) is int and 1800 <= year <= 3000 else None,
                                         'already_added': _id(row.get('id')) is not None})
        if len(results) >= 25:
            break
    return {'results': list(results.values())}


def _add(service, name, provider_id):
    path, key, term = _ARR[name]
    label = _NAMES[name]
    try:
        existing = _arr_json(service, path, list, params={key: provider_id})
        if any(isinstance(row, dict) and _id(row.get(key)) == provider_id for row in existing):
            raise _problem(409, f'Already in {label}')
        results = _arr_json(service, path + '/lookup', list, params={'term': f'{term}:{provider_id}'})
    except _UpstreamError:
        raise _problem(502, f'{label} lookup is unavailable') from None
    selected = next((row for row in results if isinstance(row, dict) and _id(row.get(key)) == provider_id), None)
    title = _title(selected.get('title')) if selected else None
    if selected is None or not title:
        raise _problem(404, f'Title not found in {label}')
    payload = {key: provider_id, 'title': title, 'qualityProfileId': service.quality,
               'rootFolderPath': service.root, 'monitored': True}
    slug = selected.get('titleSlug')
    if isinstance(slug, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,200}', slug):
        payload['titleSlug'] = slug
    if type(selected.get('year')) is int and 1800 <= selected['year'] <= 3000:
        payload['year'] = selected['year']
    if name == 'sonarr':
        series_type = selected.get('seriesType')
        payload.update(seasonFolder=True, seriesType=series_type if series_type in ('standard', 'daily', 'anime') else 'standard',
                       addOptions={'monitor': 'all', 'searchForMissingEpisodes': service.search_on_add,
                                   'searchForCutoffUnmetEpisodes': False})
    else:
        payload.update(minimumAvailability='released', addOptions={'searchForMovie': service.search_on_add})
    try:
        result = _arr_json(service, path, dict, payload=payload)
        item_id = _id(result.get('id'))
        if not item_id:
            raise _UpstreamError
        confirmed = _arr_json(service, f'{path}/{item_id}', dict)
        if _id(confirmed.get(key)) != provider_id or _id(confirmed.get('id')) != item_id:
            raise _UpstreamError
    except _UpstreamError:
        raise _problem(502, f'MyPlace could not confirm the add in {label}. Check {label} before retrying.') from None
    return {'status': 'added', 'id': provider_id}


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def _queue(service, name):
    resource = 'series' if name == 'sonarr' else 'movie'
    params = {'page': 1, 'pageSize': 20, 'include' + resource.title(): 'true'}
    data = _arr_json(service, '/api/v3/queue', dict, params=params)
    rows = data.get('records')
    total = _count(data.get('totalRecords'))
    if not isinstance(rows, list) or total is None or total < len(rows):
        raise _UpstreamError
    items = []
    for row in rows[:20]:
        if not isinstance(row, dict):
            continue
        record = row.get(resource)
        title = _title(record.get('title')) if isinstance(record, dict) else None
        state = row.get('status')
        state = state if isinstance(state, str) and re.fullmatch(r'[A-Za-z]{1,32}', state) else 'unknown'
        size = _count(row.get('size'))
        left = _count(row.get('sizeleft'))
        progress = round(100 * (size - left) / size, 1) if size and left is not None and left <= size else None
        items.append({'title': _text(service, title or _title(row.get('title')) or 'Unknown title'),
                      'state': _text(service, state), 'progress': progress})
    return {'status': 'ok', 'total': total, 'items': items}


def _plex_status(service):
    data, _ = _request(service, '/library/sections', headers={'X-Plex-Token': service.auth[0]})
    try:
        if data.lstrip().startswith(b'<'):
            text = data.decode('utf-8')
            if '<!DOCTYPE' in text or '\x00' in text:
                raise _UpstreamError
            root = ElementTree.fromstring(text)
            if root.tag != 'MediaContainer':
                raise _UpstreamError
            count = len(root.findall('Directory'))
        else:
            value = json.loads(data)
            container = value.get('MediaContainer') if isinstance(value, dict) else None
            if not isinstance(container, dict):
                raise _UpstreamError
            directories = container.get('Directory', [])
            if not isinstance(directories, list):
                raise _UpstreamError
            count = len(directories)
    except (ValueError, RecursionError, ElementTree.ParseError):
        raise _UpstreamError from None
    return {'status': 'ok', 'libraries': count}


def _qbittorrent_status(service):
    origin = f'{service.url.scheme}://{service.url.netloc}'
    headers = {'Origin': origin, 'Referer': origin + service.url.path.rstrip('/') + '/'}
    body = urlencode(dict(zip(('username', 'password'), service.auth))).encode('ascii')
    content, response_headers = _request(service, '/api/v2/auth/login', method='POST', body=body,
                                         headers={**headers, 'Content-Type': 'application/x-www-form-urlencoded'})
    if content.strip() != b'Ok.':
        raise _UpstreamError
    cookie = SimpleCookie()
    try:
        for key, value in response_headers:
            if key.lower() == 'set-cookie':
                cookie.load(value)
    except CookieError:
        raise _UpstreamError from None
    sid = cookie.get('SID')
    if not sid or not re.fullmatch(r'[A-Za-z0-9._~+/-]{1,256}={0,2}', sid.value):
        raise _UpstreamError
    headers['Cookie'] = f'SID={sid.value}'
    try:
        transfer = _json(service, '/api/v2/transfer/info', dict, headers=headers)
    finally:
        try:
            _request(service, '/api/v2/auth/logout', method='POST', headers=headers)
        except _UpstreamError:
            pass  # The session was not retained locally.
    connection = transfer.get('connection_status')
    return {'status': 'ok', 'connection': connection if connection in ('connected', 'firewalled', 'disconnected') else 'unknown',
            'download_bytes_per_second': _count(transfer.get('dl_info_speed')),
            'upload_bytes_per_second': _count(transfer.get('up_info_speed'))}


def create_router(store, plugin_dir, *, env=None):
    """Use the installed snapshot to authorize a built-in Media operation."""
    env = os.environ if env is None else env

    def require_media(response: Response):
        response.headers.update(_NO_STORE)
        with store.session() as db:
            manifest, enabled = installed(db, 'media')
        available = manifest or disk_catalog(plugin_dir).get('media')
        if not available or available['kind'] != 'media':
            raise _problem(404, 'Unknown tab')
        if not enabled:
            raise _problem(409, 'Install and enable Media first')

    def require_service(name):
        status, service = _service_config(env, name)
        if service is None:
            message = 'is not configured' if status == 'not_configured' else 'settings are invalid'
            raise _problem(409, f'{_NAMES[name]} {message}')
        return service

    router = APIRouter(prefix='/api/media', dependencies=[Depends(require_media)])

    @router.get('')
    def configuration():
        services = {}
        for name in _NAMES:
            status, service = _service_config(env, name)
            services[name] = {'status': status, 'can_add': bool(service and service.can_add)}
        return {'services': services}

    @router.get('/{name}/status')
    def status(name: Service):
        service = require_service(name)
        try:
            if name in _ARR:
                return _queue(service, name)
            if name == 'plex':
                return _plex_status(service)
            return _qbittorrent_status(service)
        except _UpstreamError:
            raise _problem(502, f'{_NAMES[name]} status is unavailable') from None

    @router.get('/{name}/search')
    def search(name: Arr, q: str = ''):
        term = q.strip()
        if not 2 <= len(term) <= 160 or any(not c.isprintable() for c in term):
            raise _problem(422, 'Enter a search term between 2 and 160 characters')
        service = require_service(name)
        try:
            return _search(service, name, term)
        except _UpstreamError:
            raise _problem(502, f'{_NAMES[name]} search is unavailable') from None

    @router.post('/{name}/add/{provider_id}', status_code=201)
    def add(name: Arr, provider_id: int):
        if not _id(provider_id):
            raise _problem(422, 'Expected a positive provider ID')
        service = require_service(name)
        if not service.can_add:
            raise _problem(409, f'Configure a quality profile and root folder for {_NAMES[name]} first')
        return _add(service, name, provider_id)

    return router
