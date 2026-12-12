import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from myplace.app import create_app


BASE = 'http://127.0.0.1:8000'
ORIGIN = {'Origin': BASE}
TRACKER = {
    'id': 'shared-tracker', 'name': 'Trip planner', 'description': 'Manual travel tracker.',
    'version': '1.0.0', 'kind': 'tracker', 'api': 1,
    'fields': [
        {'key': 'title', 'label': 'Trip', 'type': 'text'},
        {'key': 'price', 'label': 'Price', 'type': 'number'},
        {'key': 'booking-link', 'label': 'Booking link', 'type': 'url'},
        {'key': 'departure', 'label': 'Departure', 'type': 'date'},
        {'key': 'details', 'label': 'Details', 'type': 'textarea'},
    ],
    'statuses': ['Planned', 'Booked'],
}


class TrackerTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.plugins = self.root / 'plugins'
        self.client = self.new_client(self.plugins, 'state')

    def new_client(self, plugins, state):
        client = TestClient(create_app(plugins, state_dir=self.root / state), base_url=BASE)
        self.addCleanup(client.close)
        return client

    def test_tracker_manifest_round_trip_excludes_saved_data(self):
        key = TRACKER['id']
        manifest_path = self.plugins / key / 'manifest.json'
        manifest_path.parent.mkdir(parents=True)
        manifest_path.write_text(json.dumps(TRACKER), encoding='utf-8')
        manifest_url = f'/api/tabs/{key}/manifest'
        data_url = f'/api/data/{key}'
        available = TRACKER | {'installed': False, 'enabled': False}
        self.assertEqual(self.client.get('/api/tabs').json(), {'tabs': [available | {'community': False}]})

        for action in ('install', 'enable'):
            self.assertEqual(self.client.post(f'/api/tabs/{key}/{action}', headers=ORIGIN).status_code, 200)
        data = {'records': [{'id': 'test-entry', 'status': 'Planned',
                             'values': {'title': 'Fictional private entry'}}]}
        headers = ORIGIN.copy()
        current = self.client.get(data_url)
        if 'etag' in current.headers:
            headers['If-Match'] = current.headers['etag']
        self.assertEqual(self.client.put(data_url, headers=headers, json=data).status_code, 200)
        self.assertEqual(self.client.get(data_url).json(), data)
        # Export the installed snapshot, not a newer manifest on disk.
        manifest_path.write_text(json.dumps(TRACKER | {'version': '2.0.0'}), encoding='utf-8')
        download = self.client.get(manifest_url)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.headers['content-disposition'], f'attachment; filename="{key}.json"')
        self.assertEqual(download.json(), TRACKER)

        other_plugins = self.root / 'other-plugins'
        receiver = self.new_client(other_plugins, 'other-state')
        upload = receiver.post('/api/import', headers=ORIGIN, json=download.json())
        self.assertEqual(upload.status_code, 201)
        self.assertEqual(upload.json(), available)
        receiver = self.new_client(other_plugins, 'other-state')
        self.assertEqual(receiver.get('/api/tabs').json(), {'tabs': [available | {'community': True}]})
        self.assertEqual(receiver.get(manifest_url).json(), TRACKER)
        self.assertEqual(receiver.get(data_url).status_code, 409)
        for action in ('install', 'enable'):
            self.assertEqual(receiver.post(f'/api/tabs/{key}/{action}', headers=ORIGIN).status_code, 200)
        self.assertEqual(receiver.get('/api/tabs').json(), {
            'tabs': [TRACKER | {'installed': True, 'enabled': True, 'community': True}],
        })
        self.assertEqual(receiver.get(data_url).json(), {})

    def test_bundled_tabs_have_distinct_native_manifests(self):
        expected = {'system', 'budget', 'games', 'agents', 'media', 'ideas', 'research', 'todoist', 'listings', 'recipes'}
        client = self.new_client(Path(__file__).resolve().parents[1] / 'plugins', 'catalog-state')
        tabs = client.get('/api/tabs').json()['tabs']
        self.assertEqual({tab['id']: tab['kind'] for tab in tabs}, {k:k for k in expected})
        for tab in tabs:
            self.assertFalse(tab['community'] or tab['installed'] or tab['enabled'])
            manifest = json.loads((Path(__file__).resolve().parents[1] / 'plugins' / tab['id'] / 'manifest.json').read_text())
            self.assertEqual(manifest, {k:v for k,v in tab.items() if k not in {'community','installed','enabled'}})
            self.assertEqual(client.get(f"/api/tabs/{tab['id']}/manifest").status_code, 404)

    def test_tracker_accepts_schema_at_limits(self):
        fields = TRACKER['fields'] + [
            {'key': f'{i}-' + 'x' * 62, 'label': 'x' * 120, 'type': 'text'} for i in range(7)
        ]
        statuses = [f'{i:02d}' + 'x' * 58 for i in range(12)]
        manifest = TRACKER | {'fields': fields, 'statuses': statuses}
        response = self.client.post('/api/import', headers=ORIGIN, json=manifest)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.client.get('/api/tabs/shared-tracker/manifest').json(), manifest)

    def test_malformed_tracker_manifests_are_rejected_on_disk_and_import(self):
        fields = TRACKER['fields']
        title = fields[0]
        variants = [
            {k: v for k, v in TRACKER.items() if k != required}
            for required in ('fields', 'statuses')
        ]
        variants.extend(TRACKER | invalid for invalid in (
            {'fields': {}}, {'fields': []}, {'fields': fields * 3}, {'fields': ['title']},
            {'fields': [fields[1], title]}, {'fields': [title | {'type': 'textarea'}]},
            {'fields': [title, title | {'label': 'Duplicate'}]},
            {'fields': [title, {'key': 'other', 'type': 'text'}]},
            {'fields': [title, fields[1] | {'type': ['number']}]},
            {'fields': [title, fields[1] | {'type': 'html'}]},
            {'fields': [title, fields[1] | {'key': 'Unsafe.key'}]},
            {'fields': [title, fields[1] | {'key': '__proto__'}]},
            {'fields': [title, fields[1] | {'key': 'constructor'}]},
            {'fields': [title, fields[1] | {'key': 'x' * 65}]},
            {'fields': [title, fields[1] | {'label': '  '}]},
            {'fields': [title, fields[1] | {'label': 'x' * 121}]},
            {'fields': [title, fields[2] | {'default': 'https://example.test/'}]},
            {'statuses': {}}, {'statuses': []}, {'statuses': [str(i) for i in range(13)]},
            {'statuses': ['Open', 'Open']}, {'statuses': ['  ']}, {'statuses': ['Open ']},
            {'statuses': ['x' * 61]}, {'statuses': [1]}, {'statuses': [['Open']]},
            {'script': 'code.js'}, {'endpoint': 'https://example.test/'}, {'items': []},
        ))
        for i, variant in enumerate(variants):
            with self.subTest(payload=variant):
                manifest = variant | {'id': f'bad-{i}'}
                result = self.client.post('/api/import', headers=ORIGIN, json=manifest)
                self.assertEqual(result.status_code, 422)
                target = self.plugins / manifest['id'] / 'manifest.json'
                target.parent.mkdir(parents=True)
                target.write_text(json.dumps(manifest), encoding='utf-8')
        with self.assertLogs('myplace.registry', level='WARNING'):
            self.assertEqual(self.client.get('/api/tabs').json(), {'tabs': []})