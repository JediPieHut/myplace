"""The Budget bundle uses the same conditional state API as other MyPlace tabs."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from myplace.app import create_app


BASE = 'http://127.0.0.1:8000'
ROOT = Path(__file__).resolve().parents[1]


class BudgetStorageTests(unittest.TestCase):
    def test_budget_assets_use_local_tab_data_with_stale_write_protection(self):
        with TemporaryDirectory() as state:
            with TestClient(create_app(ROOT / 'plugins', state_dir=Path(state)), base_url=BASE) as writer, \
                    TestClient(create_app(ROOT / 'plugins', state_dir=Path(state)), base_url=BASE) as stale:
                for name in ('core.js', 'budget.js', 'budget.css'):
                    response = writer.get(f'/static/paycycle/{name}')
                    self.assertEqual(response.status_code, 200)
                    self.assertGreater(len(response.content), 50)
                path = '/api/data/budget'
                for action in ('install', 'enable'):
                    self.assertEqual(writer.post(f'/api/tabs/budget/{action}', headers={'Origin': BASE}).status_code, 200)
                original = stale.get(path)
                self.assertEqual(original.json(), {})
                headers = {'If-Match': original.headers['ETag'], 'Origin': BASE}
                data = {'paycycle': {'version': 1, 'schedules': [{
                    'id': 'main', 'name': 'Fictional schedule', 'cadence': 'monthly', 'day': 1,
                    'anchor': '2025-01-01', 'currency': 'EUR', 'income': None, 'reserve': 0,
                    'rows': [], 'bills': [], 'rules': [], 'categories': [],
                }]}}
                saved = writer.put(path, headers=headers, json=data)
                self.assertEqual(saved.status_code, 200)
                self.assertNotEqual(saved.headers['ETag'], original.headers['ETag'])
                self.assertEqual(stale.put(path, headers=headers, json={}).status_code, 412)
                readback = stale.get(path)
                self.assertEqual(readback.json(), data)
                self.assertEqual(readback.headers['ETag'], saved.headers['ETag'])
