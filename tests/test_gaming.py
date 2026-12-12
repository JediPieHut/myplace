import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from myplace.registry import disk_catalog
from myplace.store import Store, save_installation


PLUGINS = Path(__file__).resolve().parents[1] / 'plugins'
STEAM_ID = '76561198012345678'
KEY = 'a' * 32


@unittest.skipUnless(shutil.which('node'), 'Node is required for the Games import adapter test')
class GamesImportTests(unittest.TestCase):
    def test_imports_merge_by_profile_and_guides_preserve_progress(self):
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const context = {window: {}, crypto: require('node:crypto').webcrypto};
// Test the renderer's real data adapters, without adding a public API for them.
vm.runInNewContext(source.replace('window.MyPlaceTools = {mount}',
  'window.MyPlaceTools = {gameImport, mergeGames, gameProgress}'), context);
const {gameImport, mergeGames, gameProgress} = context.window.MyPlaceTools;
const initial = [{id:'legacy', title:'Existing', platform:'Steam', status:'Wishlist', target:1200, pinned:true, notes:'Keep'}];
const steam = {response:{games:[{appid:19, name:'Existing', playtime_forever:75},{appid:19, name:'Existing', playtime_forever:90}]}};
const first = mergeGames(initial, gameImport('steam', steam).games, 'local', false);
assert.equal(first.updated, 1);
assert.equal(first.games[0].id, 'legacy');
assert.equal(first.games[0].status, 'Wishlist');
assert.equal(first.games[0].target, 1200);
assert.equal(first.games[0].notes, 'Keep');
assert.equal(first.games[0].hours, 1.5);
const second = mergeGames(first.games, gameImport('steam', steam).games, 'separate', false);
assert.equal(second.added, 1);
assert.equal(second.games.length, 2);
assert.equal(second.games[1].profileId, 'separate');
const playstation = {trophyTitles:[{npCommunicationId:'NPWR01', trophyTitleName:'Demo', trophyTitlePlatform:'PS5',
  earnedTrophies:{bronze:1}, definedTrophies:{bronze:2}, trophies:[{trophyId:1, trophyName:'First steps', earned:true}]}]};
const third = mergeGames(second.games, gameImport('psn', playstation).games, 'local', false);
const guides = {guides:[{source:'psn', sourceId:'NPWR01', status:'Completed', hours:99, tips:'Do the side quest',
  trophies:[{id:1, tip:'Check the map', earned:false}]}, {title:'Missing', tips:'Not in library'}]};
const fourth = mergeGames(third.games, gameImport('guide', guides).games, 'local', true);
assert.equal(fourth.unmatched, 1);
assert.equal(fourth.games.length, 3);
const ps5 = fourth.games[2];
assert.equal(ps5.status, 'Backlog');
assert.equal(ps5.hours, undefined);
assert.equal(ps5.trophies[0].tip, 'Check the map');
assert.equal(ps5.trophies[0].earned, true);
assert.equal(JSON.stringify(gameProgress(ps5)), '{"total":2,"earned":1}');
const custom = gameImport('generic', {schema:1, games:[{title:'Another', source:'new-provider', sourceId:'007', target:123456}]});
assert.equal(custom.games[0].sourceId, '007');
assert.equal(custom.games[0].target, 123456);
assert.throws(() => gameImport('generic', {schema:2, games:[]}), /Unsupported/);
"""
        renderer = PLUGINS.parent / 'static' / 'tools.js'
        result = subprocess.run(['node', '-e', script, str(renderer)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


class SteamSyncTests(unittest.TestCase):
    def setUp(self):
        from myplace.gaming import create_router

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.store.prepare()
        self.env = {}
        self.calls = []
        self.upstream = {'response': {'game_count': 1, 'games': [
            {'appid': 123, 'name': 'Sample Game', 'playtime_forever': 90, 'secret': 'discard-me'},
        ]}}

        def get_owned(key, steam_id):
            self.calls.append((key, steam_id))
            if isinstance(self.upstream, Exception):
                raise self.upstream
            return self.upstream

        app = FastAPI()
        app.include_router(create_router(self.store, PLUGINS, env=self.env, get_owned=get_owned))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def install(self, enabled=True):
        with self.store.session(write=True) as db:
            save_installation(db, disk_catalog(PLUGINS)['games'])
            if enabled:
                db.execute("UPDATE installed SET enabled=1 WHERE id='games'")

    def sync(self, steam_id=STEAM_ID):
        return self.client.post('/api/games/steam', json={'steam_id': steam_id})

    def test_not_installed_or_enabled_means_no_contact(self):
        self.env['MYPLACE_STEAM_API_KEY'] = KEY
        self.assertEqual(self.sync().status_code, 409)
        self.install(enabled=False)
        self.assertEqual(self.sync().status_code, 409)
        self.assertEqual(self.calls, [])

    def test_opt_in_and_only_sync_on_post(self):
        self.install()
        self.assertEqual(self.client.get('/api/games/steam').json(), {'configured': False})
        self.assertEqual(self.sync().status_code, 503)
        self.env['MYPLACE_STEAM_API_KEY'] = KEY
        info = self.client.get('/api/games/steam')
        self.assertEqual(info.json(), {'configured': True})
        self.assertEqual(info.headers['cache-control'], 'no-store')
        self.assertEqual(self.calls, [])

    def test_valid_id_returns_only_importable_fields_without_writing(self):
        self.install()
        self.env['MYPLACE_STEAM_API_KEY'] = KEY
        result = self.sync()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.assertEqual(self.calls, [(KEY, STEAM_ID)])
        self.assertEqual(result.json(), {'response': {'games': [
            {'appid': 123, 'name': 'Sample Game', 'playtime_forever': 90},
        ]}})
        with self.store.session() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM data').fetchone()[0], 0)

    def test_rejects_noncanonical_ids_before_steam(self):
        self.install()
        self.env['MYPLACE_STEAM_API_KEY'] = KEY
        for value in (STEAM_ID + ' ', int(STEAM_ID), 'https://steam.invalid/u', '99999999999999999'):
            with self.subTest(value=value):
                self.assertEqual(self.sync(value).status_code, 422)
        invalid = self.client.post('/api/games/steam', json={'steam_id': STEAM_ID, 'key': KEY})
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn(KEY, invalid.text)
        self.assertEqual(self.calls, [])

    def test_private_and_transport_errors_do_not_expose_upstream_details(self):
        self.install()
        self.env['MYPLACE_STEAM_API_KEY'] = KEY
        self.upstream = {'response': {}}
        self.assertEqual(self.sync().status_code, 502)
        self.upstream = TimeoutError(KEY)
        failure = self.sync()
        self.assertEqual(failure.status_code, 502)
        self.assertNotIn(KEY, failure.text)
        self.upstream = {'response': {'game_count': 0}}
        self.assertEqual(self.sync().json(), {'response': {'games': []}})

    def test_transport_uses_fixed_https_origin_and_owned_games_endpoint(self):
        from myplace.gaming import fetch_owned_games

        with patch('myplace.gaming.HTTPSConnection') as connect:
            conn = connect.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = json.dumps(self.upstream).encode()
            self.assertEqual(fetch_owned_games(KEY, STEAM_ID), self.upstream)
            self.assertEqual(connect.call_args.args, ('api.steampowered.com',))
            method, target = conn.request.call_args.args[:2]
            self.assertEqual(method, 'GET')
            parsed = urlsplit(target)
            self.assertEqual(parsed.path, '/IPlayerService/GetOwnedGames/v0001/')
            self.assertEqual(parse_qs(parsed.query), {
                'key': [KEY], 'steamid': [STEAM_ID], 'include_appinfo': ['1'],
                'include_played_free_games': ['1'], 'format': ['json'],
            })
            conn.close.assert_called_once()
