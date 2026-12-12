"""Opt-in, read-only Steam library sync for Games."""

from contextlib import closing
from http.client import HTTPException as TransportError, HTTPSConnection
import os
import re
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from .registry import decode_object, disk_catalog
from .store import installed

_STEAM_BASE = 76561197960265728  # Public universe, individual account, desktop instance.
_UPSTREAM_LIMIT = 4 * 1024 * 1024
_GAME_LIMIT = 10000


def fetch_owned_games(key, steam_id):
    """Use a fixed TLS origin; never follow redirects or use proxy settings."""
    query = urlencode({'key': key, 'steamid': steam_id, 'include_appinfo': 1,
                       'include_played_free_games': 1, 'format': 'json'})
    with closing(HTTPSConnection('api.steampowered.com', timeout=8)) as connection:
        connection.request('GET', '/IPlayerService/GetOwnedGames/v0001/?' + query,
                           headers={'Accept': 'application/json'})
        upstream = connection.getresponse()
        if upstream.status != 200:
            raise ValueError('Non-200 response from Steam')
        payload = upstream.read(_UPSTREAM_LIMIT + 1)
        if len(payload) > _UPSTREAM_LIMIT:
            raise ValueError('Steam response is too large')
    return decode_object(payload)


def _project_library(data):
    response = data.get('response') if isinstance(data, dict) else None
    if not isinstance(response, dict):
        raise ValueError('Missing Steam response')
    games = response.get('games')
    count = response.get('game_count')
    if games is None and type(count) is int and count == 0:
        return []
    if not isinstance(games, list) or len(games) > _GAME_LIMIT or (count is not None and count != len(games)):
        raise ValueError('Steam returned a private, incomplete or oversized library')
    rows = []
    for game in games:
        if not isinstance(game, dict):
            raise ValueError('Invalid Steam game')
        app_id = game.get('appid')
        if type(app_id) is not int or not 1 <= app_id <= 0xFFFFFFFF:
            raise ValueError('Invalid Steam application ID')
        row = {'appid': app_id}
        name = game.get('name')
        if isinstance(name, str) and name.strip():
            row['name'] = name.strip()[:120]
        playtime = game.get('playtime_forever')
        if type(playtime) is int and 0 <= playtime <= 6000000:
            row['playtime_forever'] = playtime
        rows.append(row)
    return rows


def create_router(store, plugins, *, env=None, get_owned=fetch_owned_games):
    """Read Steam only on explicit request. The client handles conditional saves."""
    router = APIRouter(prefix='/api/games')
    env = os.environ if env is None else env

    def require_games():
        with store.session() as db:
            manifest, enabled = installed(db, 'games')
        available = manifest or disk_catalog(plugins).get('games')
        if not available or available['kind'] != 'games':
            raise HTTPException(404, 'Unknown tab')
        if not enabled:
            raise HTTPException(409, 'Install and enable Games first')

    def api_key():
        key = env.get('MYPLACE_STEAM_API_KEY', '').strip()
        return key if re.fullmatch(r'[0-9a-fA-F]{32}', key) else None

    @router.get('/steam')
    def steam_status(response: Response):
        require_games()
        response.headers['Cache-Control'] = 'no-store'
        return {'configured': api_key() is not None}

    def steam_library(steam_id):
        require_games()
        key = api_key()
        if key is None:
            raise HTTPException(503, 'Set MYPLACE_STEAM_API_KEY on the MyPlace host to sync Steam')
        try:
            return _project_library(get_owned(key, steam_id))
        except (OSError, ValueError, TransportError, RecursionError):
            raise HTTPException(502, 'Steam could not provide this library. Check the API key and Steam game details privacy.') from None

    @router.post('/steam')
    async def sync_steam(request: Request, response: Response):
        if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
            raise HTTPException(415, 'Content-Type must be application/json')
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > 1024:
                raise HTTPException(413, 'Steam sync request is too large')
            payload.extend(chunk)
        try:
            data = decode_object(payload)
            steam_id = data.get('steam_id')
            if (data.keys() != {'steam_id'} or not isinstance(steam_id, str)
                    or not re.fullmatch(r'[0-9]{17}', steam_id)
                    or not _STEAM_BASE < int(steam_id) <= _STEAM_BASE + 0xFFFFFFFF):
                raise ValueError('Invalid Steam ID')
        except (ValueError, RecursionError):
            raise HTTPException(422, 'Enter a 17-digit SteamID64 for a Steam account') from None
        games = await run_in_threadpool(steam_library, steam_id)
        response.headers['Cache-Control'] = 'no-store'
        return {'response': {'games': games}}

    return router
