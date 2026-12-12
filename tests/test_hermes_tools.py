import json
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from typing import Any
import unittest
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
BASE = '/api/hermes-tools'
KEY = 'reading-queue'
PACKAGE: dict[str, Any] = {
    'format': 'myplace-tool', 'version': 1,
    'definition': {
        'id': KEY, 'title': 'Reading queue', 'description': 'Track the fictional reading queue.',
        'metrics': [{'key': 'queued', 'label': 'Queued'}],
        'columns': [{'key': 'book', 'label': 'Book'}],
    },
    'setup': ['Ask your Hermes to count the titles in your approved reading list.'],
}
RESULT = {
    'metrics': {'queued': 1}, 'rows': [{'book': 'PRIVATE-FICTIONAL-BOOK'}],
    'alerts': [{'level': 'warning', 'message': 'PRIVATE-FICTIONAL-ALERT'}],
}


class ToolTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / 'state'
        self.definition = self.root / 'package.json'
        self.definition.write_text(json.dumps(PACKAGE), encoding='utf-8')
        self.result = self.root / 'result.json'
        self.result.write_text(json.dumps(RESULT), encoding='utf-8')

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, '-m', 'myplace.tools', '--data-dir', str(self.state),
                                 *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=15)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('Traceback', result.stderr)
        return result.stderr

    def client(self):
        from myplace.store import Store
        from myplace.tools import create_router

        app = FastAPI()
        app.include_router(create_router(Store(self.state), ROOT / 'plugins'))
        client = TestClient(app)
        self.addCleanup(client.close)
        return client

    def test_create_generates_portable_package_without_installing(self):
        path = self.root / 'new.json'
        args = ('create', 'book-notes', '--title', 'Book notes', '--metric', 'total=Total', '--column', 'book=Book')
        package = self.cli(*args, '--output', path)
        duplicate = self.root / 'other.json'
        self.cli(*args, '--output', duplicate)
        self.cli(*args, '--output', path, success=False)
        self.assertEqual(path.read_bytes(), duplicate.read_bytes())
        self.assertEqual(package, json.loads(path.read_text(encoding='utf-8')))
        self.assertEqual(package['definition']['metrics'], [{'key': 'total', 'label': 'Total'}])
        self.assertFalse(self.state.exists())
        self.cli('install', path)
        self.assertEqual(self.cli('list'), [package['definition']])

    def test_installed_tool_reads_cli_results_and_exports_no_results(self):
        self.cli('install', self.definition)
        client = self.client()
        self.assertEqual(client.get(BASE).json(), {'tools': [PACKAGE['definition']]})
        self.assertIsNone(client.get(f'{BASE}/{KEY}').json()['snapshot'])
        self.cli('publish', KEY, self.result)
        detail = client.get(f'{BASE}/{KEY}').json()
        self.assertEqual(detail['snapshot'], RESULT)
        self.assertTrue(detail['published_at'].endswith('+00:00'))
        expected = client.get(f'{BASE}/{KEY}/export')
        self.assertEqual(expected.status_code, 200)
        self.assertIn('attachment', expected.headers['content-disposition'])
        self.assertEqual(expected.json(), PACKAGE)
        self.assertEqual(self.cli('export', KEY), PACKAGE)
        self.assertNotIn('PRIVATE-FICTIONAL', expected.text)

    def test_update_preserves_results_unless_explicitly_cleared(self):
        self.cli('install', self.definition)
        self.cli('publish', KEY, self.result)
        label = PACKAGE['definition'] | {'title': 'Queued books'}
        self.definition.write_text(json.dumps(PACKAGE | {'definition': label}), encoding='utf-8')
        self.cli('update', self.definition)
        client = self.client()
        self.assertEqual(client.get(f'{BASE}/{KEY}').json()['snapshot'], RESULT)
        columns = label | {'columns': [{'key': 'name', 'label': 'Name'}]}
        self.definition.write_text(json.dumps(PACKAGE | {'definition': columns}), encoding='utf-8')
        self.assertIn('--clear-results', self.cli('update', self.definition, success=False))
        self.assertEqual(client.get(f'{BASE}/{KEY}').json()['definition'], label)
        self.cli('update', self.definition, '--clear-results')
        self.assertIsNone(client.get(f'{BASE}/{KEY}').json()['snapshot'])

    def test_browser_preview_has_no_side_effect_and_import_has_no_results(self):
        client = self.client()
        self.assertEqual(client.post(f'{BASE}/preview', json=PACKAGE).json(),
                         {'package': PACKAGE, 'installed': False})
        self.assertEqual(client.get(BASE).json(), {'tools': []})
        self.assertEqual(client.post(f'{BASE}/import', json=PACKAGE).status_code, 201)
        self.assertIsNone(client.get(f'{BASE}/{KEY}').json()['snapshot'])
        self.assertEqual(client.post(f'{BASE}/import', json=PACKAGE).status_code, 409)
        self.assertEqual(client.post(f'{BASE}/preview', json=PACKAGE).json()['installed'], True)

    def test_rejects_nonportable_and_invalid_packages(self):
        client = self.client()
        variants = [PACKAGE | {'snapshot': RESULT}, PACKAGE | {'script': 'untrusted text'},
                    PACKAGE | {'version': True}, PACKAGE | {'setup': [{'cmd': 'untrusted text'}]},
                    PACKAGE | {'definition': PACKAGE['definition'] | {'id': '../reading'}},
                    PACKAGE | {'definition': PACKAGE['definition'] | {'columns': [{'key': 'b', 'label': 'B'}] * 2}}]
        for package in variants:
            with self.subTest(package=package):
                self.assertEqual(client.post(f'{BASE}/import', json=package).status_code, 422)
        self.assertEqual(client.post(f'{BASE}/import', content=b'{"version":1,"version":1}',
                                     headers={'content-type': 'application/json'}).status_code, 422)
        self.assertEqual(client.post(f'{BASE}/import', content=b' ' * 65537,
                                     headers={'content-type': 'application/json'}).status_code, 413)
        self.assertEqual(client.post(f'{BASE}/import', content=b'{}').status_code, 415)
        self.assertEqual(client.get(BASE).json(), {'tools': []})

    def test_cli_rejects_invalid_results_without_replacing_saved_snapshot(self):
        self.cli('install', self.definition)
        self.cli('publish', KEY, self.result)
        for candidate in [RESULT | {'rows': [{'other': 1}]}, RESULT | {'metrics': {'queued': []}},
                          RESULT | {'metrics': {'queued': float('nan')}},
                          RESULT | {'alerts': [{'level': [], 'message': 'wrong'}]}]:
            self.result.write_text(json.dumps(candidate), encoding='utf-8')
            self.cli('publish', KEY, self.result, success=False)
        self.assertEqual(self.client().get(f'{BASE}/{KEY}').json()['snapshot'], RESULT)

    def test_bundled_camera_prices_producer_publishes_to_the_indexed_definition(self):
        index = json.loads((ROOT / 'packages/community.json').read_text(encoding='utf-8'))
        entry, = [item for item in index['entries'] if item['kind'] == 'tool']
        package = ROOT / 'packages' / entry['file']
        self.assertEqual(sha256(package.read_bytes()).hexdigest(), entry['sha256'])
        producer = ROOT / 'examples/camera-prices'
        with self.result.open('w', encoding='utf-8') as output:
            subprocess.run([sys.executable, producer / 'build_snapshot.py', producer / 'sample-listings.json',
                            '--ceiling', '350'], stdout=output, check=True, timeout=15)
        key = entry['id']
        self.cli('install', package)
        self.cli('publish', key, self.result)
        snapshot = self.cli('show', key)['snapshot']
        self.assertEqual(snapshot['metrics'], {'listings': 3, 'lowest': 310, 'under-ceiling': 1})
        self.assertEqual([row['price'] for row in snapshot['rows']], [310, 375, 420])
        self.assertEqual(snapshot['alerts'], [{'level': 'info', 'message': '1 listing at or below 350 EUR.'}])
        self.assertEqual(self.cli('export', key), json.loads(package.read_bytes()))
