from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import platform
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from _filesystem_links import directory_link, file_link

BASE = 'http://127.0.0.1:8000'
ORIGIN = {'Origin': BASE}


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.scratch = TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.plugins = self.root / 'plugins'
        self.plugins.mkdir()
        self.static = self.root / 'static'
        self.static.mkdir()
        (self.static / 'index.html').write_text('<h1>MyPlace</h1>', encoding='utf-8')
        (self.static / 'ui.js').write_text('void 0;', encoding='utf-8')
        self.manifest('community')
        self.client = self.new_client()

    def new_client(self):
        from myplace.app import create_app

        client = TestClient(create_app(self.plugins, self.static, self.root / 'state'), base_url=BASE)
        self.addCleanup(client.close)
        return client

    def tracker(self, key, **overrides):
        return dict(id=key, name=key.title(), description='Sample tab', version='1.0.0',
                    kind='tracker', api=1, fields=[{'key': 'title', 'label': 'Title', 'type': 'text'}],
                    statuses=['Open', 'Done']) | overrides

    def manifest(self, key, *, kind='tracker', **overrides):
        target = self.plugins / key / 'manifest.json'
        target.parent.mkdir(exist_ok=True)
        if kind == 'tracker':
            data = self.tracker(key, **overrides)
        else:
            data = dict(id=key, name=key.title(), description='Sample tab', version='1.0.0', kind=kind, api=1) | overrides
        target.write_text(json.dumps(data), encoding='utf-8')
        return target

    def activate_system(self):
        self.manifest('system', kind='system')
        self.assertEqual(self.action('install', 'system').status_code, 200)
        self.assertEqual(self.action('enable', 'system').status_code, 200)

    def action(self, verb, key='community'):
        return self.client.post(f'/api/tabs/{key}/{verb}', headers=ORIGIN)

    def listing(self):
        response = self.client.get('/api/tabs')
        self.assertEqual(response.status_code, 200)
        return {tab['id']: tab for tab in response.json()['tabs']}

    def test_setup_completion_persists_without_installing_tabs(self):
        self.manifest('system', kind='system')
        initial = self.client.get('/api/setup')
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json(), {'completed': False})
        expected = {'community': (False, False), 'system': (False, False)}
        self.assertEqual({key: (tab['installed'], tab['enabled']) for key, tab in self.listing().items()}, expected)
        for _ in range(2):
            response = self.client.put('/api/setup', headers=ORIGIN, json={'completed': True})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'completed': True})
        self.client = self.new_client()
        self.assertEqual(self.client.get('/api/setup').json(), {'completed': True})
        self.assertEqual({key: (tab['installed'], tab['enabled']) for key, tab in self.listing().items()}, expected)

    def test_setup_rejects_non_origin_and_invalid_writes(self):
        url = '/api/setup'
        for headers in ({}, {'Origin': 'http://localhost:8000'}, ORIGIN | {'Sec-Fetch-Site': 'cross-site'}):
            self.assertEqual(self.client.put(url, headers=headers, json={'completed': True}).status_code, 403)
        for body in ({}, {'completed': False}, {'completed': 1}, {'completed': 'true'},
                     {'completed': True, 'extra': True}):
            with self.subTest(body=body):
                self.assertEqual(self.client.put(url, headers=ORIGIN, json=body).status_code, 422)
        self.assertEqual(self.client.put(url, headers=ORIGIN, content='{}').status_code, 415)
        self.assertEqual(self.client.get(url).json(), {'completed': False})

    def test_version_two_database_archives_retired_manifests_before_id_reuse(self):
        state = self.root / 'state'
        state.mkdir(mode=0o700)
        legacy = dict(id='retired', name='Retired', description='A sample', kind='obsolete', api=1)
        imported_snapshot = json.dumps(legacy | {'version': '1.0.0'}, indent=2)
        installed_snapshot = json.dumps(legacy | {'version': '2.0.0'}, indent=2)
        archive_sql = 'SELECT source, manifest, enabled FROM retired_manifests WHERE id = ? ORDER BY source'
        archived = [('imports', imported_snapshot, None), ('installed', installed_snapshot, 1)]
        system = self.manifest('system', kind='system').read_text(encoding='utf-8')
        with sqlite3.connect(state / 'state.sqlite3') as db:
            db.executescript('''
                CREATE TABLE imports (id TEXT PRIMARY KEY, manifest TEXT NOT NULL);
                CREATE TABLE installed (id TEXT PRIMARY KEY, manifest TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)));
                CREATE TABLE data (id TEXT, kind TEXT, value TEXT NOT NULL,
                    revision TEXT NOT NULL, PRIMARY KEY (id, kind));
                PRAGMA user_version = 2;
            ''')
            db.execute('INSERT INTO imports VALUES (?, ?)', ('retired', imported_snapshot))
            db.execute('INSERT INTO installed VALUES (?, ?, ?)', ('retired', installed_snapshot, 1))
            db.execute('INSERT INTO installed VALUES (?, ?, ?)', ('system', system, 1))
            db.execute('INSERT INTO data VALUES (?, ?, ?, ?)', ('retired', 'obsolete', '{"keep":true}', 'original'))
        db.close()

        self.assertNotIn('retired', self.listing())
        self.assertTrue(self.listing()['system']['enabled'])
        self.assertEqual(self.client.get('/api/setup').json(), {'completed': False})
        self.assertEqual(self.client.get('/api/tabs/retired/manifest').status_code, 404)
        self.assertEqual(self.client.get('/api/data/retired').status_code, 404)
        self.assertEqual(self.client.put('/api/data/retired', headers=ORIGIN, json={}).status_code, 404)
        for action in ('install', 'enable', 'disable', 'uninstall'):
            self.assertEqual(self.action(action, 'retired').status_code, 404)
        with sqlite3.connect(state / 'state.sqlite3') as db:
            self.assertEqual(db.execute(archive_sql, ('retired',)).fetchall(), archived)
            self.assertEqual(db.execute('SELECT DISTINCT id FROM retired_manifests').fetchall(), [('retired',)])
        db.close()
        retired_tracker = self.tracker('retired')
        self.assertEqual(self.client.post('/api/import', headers=ORIGIN, json=retired_tracker).status_code, 201)
        self.assertFalse(self.listing()['retired']['installed'])
        self.assertEqual(self.client.get('/api/tabs/retired/manifest').json(), retired_tracker)
        self.assertEqual(self.action('install', 'retired').status_code, 200)
        self.assertEqual(self.action('enable', 'retired').status_code, 200)
        self.client = self.new_client()
        self.assertEqual(self.client.get('/api/tabs/retired/manifest').json(), retired_tracker)
        self.assertEqual(self.client.get('/api/data/retired').json(), {})
        with sqlite3.connect(state / 'state.sqlite3') as db:
            self.assertEqual(db.execute(archive_sql, ('retired',)).fetchall(), archived)
            self.assertEqual(db.execute('SELECT value, revision FROM data WHERE id = ? AND kind = ?',
                                        ('retired', 'obsolete')).fetchone(), ('{"keep":true}', 'original'))
        db.close()

    def test_version_three_database_archives_retired_manifest_without_resetting_setup(self):
        from myplace.store import Store

        store = Store(self.root / 'state')
        store.path.mkdir(mode=0o700)
        snapshot = '{"id":"legacy-calendar","kind":"legacy-calendar","name":"Legacy Calendar","version":"1.0.0","description":"Sample","api":1}'
        with sqlite3.connect(store.db) as db:
            db.executescript('''
                CREATE TABLE imports (id TEXT PRIMARY KEY, manifest TEXT NOT NULL);
                CREATE TABLE installed (id TEXT PRIMARY KEY, manifest TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)));
                CREATE TABLE data (id TEXT, kind TEXT, value TEXT NOT NULL,
                    revision TEXT NOT NULL, PRIMARY KEY (id, kind));
                CREATE TABLE setup (id INTEGER PRIMARY KEY, completed INTEGER NOT NULL);
                INSERT INTO setup VALUES (1, 1);
                PRAGMA user_version = 3;
            ''')
            db.execute('INSERT INTO installed VALUES (?, ?, ?)', ('legacy-calendar', snapshot, 0))
        db.close()

        self.assertNotIn('legacy-calendar', self.listing())
        self.assertTrue(store.setup_completed())
        with store.session() as db:
            self.assertEqual(db.execute('SELECT id, manifest, enabled FROM retired_manifests').fetchall(),
                             [('legacy-calendar', snapshot, 0)])

    def test_tab_lifecycle_and_data_survive_restart(self):
        data_url = '/api/data/community'
        entry = self.listing()['community']
        self.assertEqual(entry, self.tracker('community') | {'installed': False, 'enabled': False, 'community': False})
        self.assertEqual(self.action('enable').status_code, 409)
        self.assertEqual(self.client.get(data_url).status_code, 409)
        self.assertEqual(self.action('install').json()['enabled'], False)
        self.assertEqual(self.action('enable').json()['enabled'], True)
        empty = self.client.get(data_url)
        self.assertEqual(empty.json(), {})
        data = {'records': [{'id': 'example', 'status': 'Open', 'values': {'title': 'Hello'}}]}
        put = self.client.put(data_url, headers=ORIGIN | {'If-Match': empty.headers['etag']}, json=data)
        self.assertEqual(put.status_code, 200)
        self.assertEqual(put.json(), data)
        self.client = self.new_client()
        saved = self.client.get(data_url)
        self.assertEqual(saved.json(), data)
        self.assertEqual(saved.headers['etag'], put.headers['etag'])
        self.assertEqual(self.action('disable').json()['enabled'], False)
        self.assertEqual(self.client.get(data_url).status_code, 409)
        self.assertEqual(self.action('uninstall').json()['installed'], False)
        self.assertEqual(self.action('install').status_code, 200)
        self.assertEqual(self.action('enable').status_code, 200)
        self.assertEqual(self.client.get(data_url).json(), data)

    def test_tab_data_rejects_missing_or_noncurrent_etag(self):
        self.manifest('other')
        for key in ('community', 'other'):
            self.action('install', key)
            self.action('enable', key)
        url = '/api/data/community'
        self.assertEqual(self.client.put(url, headers=ORIGIN, json={}).status_code, 428)
        empty = self.client.get(url)
        tag = empty.headers.get('etag', '')
        self.assertEqual(empty.json(), {})
        self.assertRegex(tag, r'^"[^"\s]+"$')
        other = self.client.get('/api/data/other').headers['etag']
        for invalid in ('*', f'W/{tag}', tag[1:-1], f'{tag}, {other}', other):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.put(url, headers=ORIGIN | {'If-Match': invalid}, json={}).status_code, 412)
        self.assertEqual(self.client.get(url).headers['etag'], tag)

        # A successful save issues a new revision even for identical JSON bytes.
        saved = self.client.put(url, headers=ORIGIN | {'If-Match': tag}, json={})
        self.assertEqual(saved.status_code, 200)
        self.assertNotEqual(saved.headers['etag'], tag)
        self.assertEqual(self.client.put(url, headers=ORIGIN | {'If-Match': tag}, json={}).status_code, 412)
        self.assertEqual(self.client.get('/api/data/other').headers['etag'], other)

    def test_concurrent_tab_data_writes_from_two_clients_do_not_overwrite(self):
        self.action('install')
        self.action('enable')
        url = '/api/data/community'
        clients = (self.client, self.new_client())
        ready = Barrier(len(clients), timeout=5)

        def save(client, value):
            initial = client.get(url)
            ready.wait()
            return initial, client.put(url, headers=ORIGIN | {'If-Match': initial.headers['etag']}, json=value)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, clients, ({'value': 'first'}, {'value': 'second'})))
        self.assertEqual([initial.json() for initial, _ in results], [{}, {}])
        self.assertEqual(sorted(result.status_code for _, result in results), [200, 412])
        self.assertEqual(results[0][0].headers['etag'], results[1][0].headers['etag'])
        winner = next(result for _, result in results if result.status_code == 200)
        latest = self.client.get(url)
        self.assertEqual(latest.json(), winner.json())
        self.assertEqual(latest.headers['etag'], winner.headers['etag'])

    def test_tab_data_etag_covers_exact_round_trip_bytes(self):
        self.action('install')
        self.action('enable')
        url = '/api/data/community'
        # The data API preserves nested values and the original JSON representation.
        body = (' { "title": "café", "count": 1e1, '
                '"items": ["hello", {"amount": 3.14, "x": null}], "enabled": false }\n').encode('utf-8')
        initial = self.client.get(url)
        headers = ORIGIN | {'Content-Type': 'application/json', 'If-Match': initial.headers['etag']}
        saved = self.client.put(url, headers=headers, content=body)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.content, body)
        fetched = self.new_client().get(url)
        self.assertEqual(fetched.content, body)
        self.assertEqual(fetched.headers['etag'], saved.headers['etag'])

    def test_version_one_database_retains_data_and_gets_a_persistent_etag(self):
        state = self.root / 'state'
        state.mkdir(mode=0o700)
        data = {'records': [{'id': 'migrated', 'status': 'Done', 'values': {'title': 'Legacy entry'}}]}
        with sqlite3.connect(state / 'state.sqlite3') as db:
            db.executescript('''
                CREATE TABLE imports (id TEXT PRIMARY KEY, manifest TEXT NOT NULL);
                CREATE TABLE installed (id TEXT PRIMARY KEY, manifest TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)));
                CREATE TABLE data (id TEXT, kind TEXT, value TEXT NOT NULL, PRIMARY KEY (id, kind));
                PRAGMA user_version = 1;
            ''')
            manifest = (self.plugins / 'community' / 'manifest.json').read_text(encoding='utf-8')
            db.execute('INSERT INTO installed VALUES (?, ?, ?)', ('community', manifest, 1))
            db.execute('INSERT INTO data VALUES (?, ?, ?)', ('community', 'tracker', json.dumps(data)))
        db.close()

        url = '/api/data/community'
        legacy = self.client.get(url)
        self.assertEqual(legacy.json(), data)
        tag = legacy.headers.get('etag', '')
        self.assertRegex(tag, r'^"[^"\s]+"$')
        restarted = self.new_client()
        self.assertEqual(restarted.get(url).headers['etag'], tag)
        self.assertEqual(restarted.put(url, headers=ORIGIN | {'If-Match': tag}, json={}).status_code, 200)

    def test_import_persists_without_installing_or_overwriting(self):
        manifest = self.tracker('shared-tracker', name='Shared Tracker', description='A sample', version='1.2.3')
        key = manifest['id']
        result = self.client.post('/api/import', headers=ORIGIN, json=manifest)
        self.assertEqual(result.status_code, 201)
        entry = manifest | {'installed': False, 'enabled': False}
        self.assertEqual(result.json(), entry)
        self.client = self.new_client()
        self.assertEqual(self.listing()[key], entry | {'community': True})
        downloaded = self.client.get(f'/api/tabs/{key}/manifest')
        self.assertEqual(downloaded.json(), manifest)
        self.assertIn('attachment', downloaded.headers['content-disposition'])
        for duplicate in (key, 'community'):
            self.assertEqual(self.client.post('/api/import', headers=ORIGIN, json=manifest | {'id': duplicate}).status_code, 409)
        self.assertEqual(self.listing()[key], entry | {'community': True})
        self.assertEqual(self.action('install', key).status_code, 200)
        self.assertEqual(self.action('enable', key).status_code, 200)

    def test_concurrent_imports_never_overwrite(self):
        manifest = self.tracker('shared-tracker')
        entries = [manifest | {'name': name} for name in ('First', 'Second')]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda value: self.client.post('/api/import', headers=ORIGIN, json=value), entries))
        self.assertEqual(sorted(result.status_code for result in results), [201, 409])
        winner = next(result.json() for result in results if result.status_code == 201)
        self.assertEqual(self.listing()[manifest['id']], winner | {'community': True})

    def test_system_stays_optional_across_restarts(self):
        self.manifest('system', kind='system')
        self.assertFalse(self.listing()['system']['installed'])
        self.assertFalse(self.listing()['system']['enabled'])
        self.assertEqual(self.client.get('/api/system').status_code, 409)
        self.assertEqual(self.action('enable', 'system').status_code, 409)
        installed = self.action('install', 'system')
        self.assertEqual(installed.status_code, 200)
        self.assertTrue(installed.json()['installed'])
        self.assertFalse(installed.json()['enabled'])
        self.assertEqual(self.client.get('/api/system').status_code, 409)
        self.assertEqual(self.action('enable', 'system').status_code, 200)
        self.client = self.new_client()
        self.assertTrue(self.listing()['system']['enabled'])
        self.assertEqual(self.action('uninstall', 'system').status_code, 200)
        self.client = self.new_client()
        self.assertFalse(self.listing()['system']['installed'])
        self.assertEqual(self.client.get('/api/system').status_code, 409)

    def test_disabled_system_does_not_collect_metrics(self):
        self.activate_system()
        self.assertTrue(self.listing()['system']['enabled'])
        self.assertEqual(self.action('disable', 'system').status_code, 200)
        with patch('myplace.telemetry.psutil.cpu_percent') as cpu_percent:
            self.assertEqual(self.new_client().get('/api/system').status_code, 409)
            cpu_percent.assert_not_called()

    def test_system_without_system_manifest_is_unknown(self):
        self.manifest('system')
        self.assertEqual(self.action('install', 'system').status_code, 200)
        self.assertEqual(self.action('enable', 'system').status_code, 200)
        self.assertEqual(self.client.get('/api/system').status_code, 404)

    def test_import_only_accepts_bounded_declarative_manifests(self):
        manifest = self.tracker('shared-tracker', name='Shared Tracker', version='1.2.3')
        link = {'key': 'link', 'label': 'Link', 'type': 'url'}
        for fields in ({'id': '../unsafe'}, {'id': 'BAD'}, {'api': True}, {'api': 2},
                       {'version': '2'}, {'script': 'code.js'},
                       {'fields': [*manifest['fields'], link | {'default': 'javascript:0'}]}):
            with self.subTest(fields=fields):
                self.assertEqual(self.client.post('/api/import', headers=ORIGIN, json=manifest | fields).status_code, 422)
        builtin = {field: value for field, value in manifest.items() if field not in {'fields', 'statuses'}}
        for kind in ('system', 'budget', 'games'):
            with self.subTest(kind=kind):
                self.assertEqual(self.client.post('/api/import', headers=ORIGIN, json=builtin | {'kind': kind}).status_code, 422)
        self.assertEqual(self.client.post('/api/import', headers=ORIGIN, json=manifest | {'description': 'x' * 65536}).status_code, 413)
        self.assertEqual(self.client.post('/api/import', headers={'Origin': 'http://example.test'}, json=manifest).status_code, 403)
        self.assertEqual(self.client.post('/api/import', json=manifest).status_code, 403)
        tracker = manifest | {'fields': [*manifest['fields'], link]}
        result = self.client.post('/api/import', headers=ORIGIN, json=tracker)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()['fields'], tracker['fields'])

    def test_disk_discovery_rejects_bad_manifests_and_pins_installed_version(self):
        self.manifest('bad', kind='unknown')
        self.manifest('misnamed', id='different')
        with self.assertLogs('myplace.registry', level='WARNING'):
            self.assertEqual(set(self.listing()), {'community'})
            self.action('install')
            manifest = self.manifest('community', version='2.0.0')
            item = self.listing()['community']
            self.assertEqual((item['version'], item['available_version']), ('1.0.0', '2.0.0'))
            manifest.unlink()
            self.assertEqual(self.listing()['community']['version'], '1.0.0')
            self.assertEqual(self.action('uninstall').json()['installed'], False)
            self.assertEqual(self.action('install').status_code, 404)

    def test_disk_discovery_rejects_linked_plugin_directory(self):
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'manifest.json').write_text(json.dumps(self.tracker('alias')), encoding='utf-8')
        directory_link(self.plugins / 'alias', outside)
        self.assertEqual(set(self.listing()), {'community'})

    def test_disk_discovery_rejects_linked_manifest(self):
        linked = self.plugins / 'linked'
        linked.mkdir()
        outside = self.root / 'outside.json'
        outside.write_text(json.dumps(self.tracker('linked')), encoding='utf-8')
        file_link(self, linked / 'manifest.json', outside)
        self.assertEqual(set(self.listing()), {'community'})

    def test_host_origin_and_json_guards(self):
        self.assertEqual(self.client.get('/api/tabs', headers={'Host': 'remote.test'}).status_code, 400)
        self.assertEqual(self.client.post('/api/tabs/community/install', headers={'Origin': 'http://localhost:8000'}).status_code, 403)
        self.assertEqual(self.client.get('/api/tabs', headers={'Origin': 'null'}).status_code, 403)
        self.assertEqual(self.client.get('/api/tabs', headers=[('Host', '127.0.0.1:8000'), ('Host', 'localhost:8000')]).status_code, 400)
        self.assertEqual(self.action('unknown').status_code, 404)
        self.assertEqual(self.client.post('/api/tabs/community/install', headers={'Origin': 'http://127.0.0.1:8001', 'X-Forwarded-Host': '127.0.0.1:8001'}).status_code, 403)
        self.assertEqual(self.client.post('/api/tabs/community/install', headers=ORIGIN | {'Sec-Fetch-Site': 'cross-site'}).status_code, 403)
        self.action('install')
        self.action('enable')
        url = '/api/data/community'
        headers = ORIGIN | {'If-Match': self.client.get(url).headers['etag']}
        for body in (b'null', b'[]', b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1e9999}', b'{"a":"\\ud800"}', b'{' + b'"x":[' * 5000):
            self.assertEqual(self.client.put(url, headers=headers | {'Content-Type': 'application/json'}, content=body).status_code, 422)
        self.assertEqual(self.client.put(url, headers=headers, content='{}').status_code, 415)
        self.assertEqual(self.client.get(url).json(), {})

    def test_static_and_real_metrics(self):
        import psutil

        self.activate_system()
        self.assertEqual(self.client.get('/').text, '<h1>MyPlace</h1>')
        self.assertEqual(self.client.get('/static/ui.js').text, 'void 0;')
        self.assertEqual(self.client.get('/static/../state/state.sqlite3').status_code, 404)
        response = self.client.get('/api/system')
        self.assertEqual(response.status_code, 200)
        metrics = response.json()
        self.assertEqual(metrics['cpu']['count'], psutil.cpu_count())
        self.assertEqual(metrics['memory']['total'], psutil.virtual_memory().total)
        self.assertEqual(metrics['disk']['total'], psutil.disk_usage(str(self.root)).total)
        if platform.system() == 'Windows':
            self.assertIsNone(metrics['load'])  # No native Unix load average.
        else:
            self.assertEqual(len(metrics['load']), 3)
        self.assertGreater(metrics['uptime_seconds'], 0)
        self.assertEqual(metrics['platform'], platform.system())


if __name__ == '__main__':
    unittest.main()