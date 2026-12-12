import base64
import gzip
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient


# Fictional 1×1 PNG. Tests never use a real recipe archive or Todoist account.
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAQSkcYAAAAAASUVORK5CYII=')


def archive(*entries):
    out = BytesIO()
    with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as zipped:
        for name, row in entries:
            zipped.writestr(name, row if isinstance(row, bytes) else gzip.compress(json.dumps(row).encode()))
    return out.getvalue()


class LifeTests(unittest.TestCase):
    def setUp(self):
        from myplace.app import create_app

        tmp = self.enterContext(TemporaryDirectory())
        root = Path(tmp)
        plugins = root / 'plugins'

        for key in ('todoist', 'recipes'):
            directory = plugins / key
            directory.mkdir(parents=True)
            (directory / 'manifest.json').write_text(json.dumps({
                'id': key, 'name': key.title(), 'version': '2.0.0', 'description': 'Life test',
                'kind': key, 'api': 1,
            }))
        app = create_app(plugin_dir=plugins, state_dir=root / 'state')
        self.client = self.enterContext(TestClient(app, base_url='http://localhost', headers={'Origin': 'http://localhost'}))
        self.enterContext(patch.dict('os.environ', {'MYPLACE_TODOIST_TOKEN': ''}))

    def enable(self, key):
        for action in ('install', 'enable'):
            response = self.client.post(f'/api/tabs/{key}/{action}')
            self.assertEqual(response.status_code, 200, response.text)

    def test_requires_matching_enabled_installation(self):
        for key in ('todoist', 'recipes'):
            self.assertEqual(self.client.get(f'/api/{key}').status_code, 409)
            self.enable(key)
            response = self.client.get(f'/api/{key}')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.client.post(f'/api/tabs/{key}/disable')
            self.assertEqual(self.client.get(f'/api/{key}').status_code, 409)

    def test_local_progress_removes_titles_and_deduplicates_completion_events(self):
        self.enable('todoist')
        rows = [
            {'id': 'r1', 'content': 'Fixture content', 'completed_at': '2025-01-02T03:04:05Z', 'labels': ['life:Creative', 'achievement']},
            {'id': 'r1', 'completed_at': '2025-01-02T04:04:05+01:00'},
            {'id': 'r1', 'completed_at': '2025-01-03T03:04:05Z', 'area': 'Creative'},
            {'completed_at': '2025-02-01', 'area': 'Home'},
        ]
        response = self.client.post('/api/todoist/import', json={'items': rows})
        self.assertEqual(response.status_code, 200, response.text)
        report = self.client.get('/api/todoist').json()['report']
        self.assertEqual(report['completed'], 3)
        self.assertEqual(report['areas'], [{'area': 'Creative', 'completed': 2}, {'area': 'Home', 'completed': 1}])
        self.assertEqual(report['months'], [{'month': '2025-01', 'completed': 2}, {'month': '2025-02', 'completed': 1}])
        self.assertEqual(report['marked_achievements'], 1)
        self.assertEqual(report['longest_streak_days'], 2)
        self.assertNotIn('Fixture content', json.dumps(report))
        self.assertNotIn('r1', json.dumps(report))
        self.assertEqual(self.client.post('/api/todoist/sync').status_code, 409)
        self.assertEqual(self.client.post('/api/todoist/import', json={'items': [{'content': 'Not a completion'}]}).status_code, 422)
        self.assertEqual(self.client.get('/api/todoist').json()['report'], report)

    def test_todoist_network_is_explicit_and_opt_in(self):
        self.enable('todoist')
        with patch.dict('os.environ', {'MYPLACE_TODOIST_TOKEN': 'synthetic-only'}), patch('myplace.life.fetch_todoist') as fetch:
            fetch.return_value = ([{'completed_at': '2025-09-10', 'area': 'Home'}], {'days': 30})
            self.assertTrue(self.client.get('/api/todoist').json()['api_configured'])
            fetch.assert_not_called()
            self.assertEqual(self.client.post('/api/todoist/sync').status_code, 200)
            fetch.assert_called_once_with('synthetic-only')
        self.assertEqual(self.client.get('/api/todoist').json()['report']['source'], 'todoist')

    def test_recipe_import_search_photo_map_and_export(self):
        self.enable('recipes')
        row = {'uid': 'fixture', 'name': 'Lemon stew', 'ingredients': '1 lemon\nCanned beans', 'directions': 'Simmer.',
               'photo_data': base64.b64encode(PNG).decode(), 'image_url': 'https://example.invalid/do-not-fetch',
               'origin': {'name': 'Athens', 'lat': 37.98, 'lon': 23.73}}
        data = archive(('Stew.paprikarecipe', row))
        for expected in [1, 0]:
            response = self.client.post('/api/recipes/import', content=data, headers={'Content-Type': 'application/octet-stream'})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['added'], expected)
        response = self.client.get('/api/recipes', params={'q': 'beans lemon'}).json()
        self.assertEqual(response['total'], 1)
        self.assertEqual(response['origins'], [{'name': 'Athens', 'lat': 37.98, 'lon': 23.73, 'count': 1}])
        recipe, = response['recipes']
        self.assertEqual(recipe['ingredients'], ['1 lemon', 'Canned beans'])
        photo = self.client.get(recipe['photo_path'])
        self.assertEqual(photo.headers['content-type'], 'image/png')
        self.assertEqual(photo.content, PNG)
        exported = self.client.get('/api/recipes/export')
        self.assertIn('attachment', exported.headers['content-disposition'])
        self.assertEqual(exported.json(), {'schema_version': 1, 'recipes': [recipe]})
        self.assertNotIn('do-not-fetch', exported.text)
        self.assertEqual(self.client.get('/api/recipes', params={'q': 'garlic'}).json()['total'], 0)

    def test_personal_recipe_adds_without_archive_and_origin_can_be_changed(self):
        self.enable('recipes')
        response = self.client.post('/api/recipes', json={'name': 'Pea soup', 'ingredients': ['peas'], 'directions': ['Simmer.']})
        self.assertEqual(response.status_code, 201)
        recipe = response.json()
        endpoint = f'/api/recipes/{recipe["id"]}/origin'
        self.assertEqual(self.client.put(endpoint, json={'origin': {'name': 'North Pole', 'lat': 91, 'lon': 0}}).status_code, 422)
        self.assertEqual(self.client.put(endpoint, json={'origin': {'name': 'Helsinki', 'lat': 60.2, 'lon': 24.9}}).status_code, 200)
        self.assertEqual(self.client.get('/api/recipes').json()['origins'][0]['name'], 'Helsinki')
        self.assertEqual(self.client.put(endpoint, json={'origin': None}).status_code, 200)
        self.assertEqual(self.client.get('/api/recipes').json()['origins'], [])

    def test_archive_rejects_bad_members_without_partial_import(self):
        self.enable('recipes')
        good = ('Soup.paprikarecipe', {'name': 'Soup'})
        for bad in [('../Escape.paprikarecipe', {'name': 'Bad'}), ('Bad.paprikarecipe', b'\x1f\x8b bad'),
                    ('Large.paprikarecipe', gzip.compress(b' ' * (3 * 1024 * 1024 + 1)))]:
            response = self.client.post('/api/recipes/import', content=archive(good, bad), headers={'Content-Type': 'application/octet-stream'})
            self.assertIn(response.status_code, {413, 422}, response.text)
            self.assertEqual(self.client.get('/api/recipes').json()['total'], 0)

    def test_archive_accepts_plain_json_and_a_single_nested_zip(self):
        self.enable('recipes')
        data = archive(('Plain.paprikarecipe', b'{"name":"Plain soup"}'),
                       ('Nested.paprikarecipe', archive(('recipe.json', b'{"name":"Nested soup"}'))))
        response = self.client.post('/api/recipes/import', content=data, headers={'Content-Type': 'application/zip'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'added': 2, 'skipped': 0})
        self.assertEqual([row['name'] for row in self.client.get('/api/recipes').json()['recipes']], ['Nested soup', 'Plain soup'])

    def test_same_origin_required_for_upload(self):
        self.enable('recipes')
        response = self.client.post('/api/recipes/import', content=archive(('a.paprikarecipe', {'name': 'A'})),
                                    headers={'Origin': 'https://example.invalid', 'Content-Type': 'application/octet-stream'})
        self.assertEqual(response.status_code, 403)

    def test_library_limit_counts_text_only_recipes_already_saved(self):
        self.enable('recipes')
        with patch('myplace.life._EXPANSION_LIMIT', 1600):
            data = {'name': 'Soup', 'notes': 'x' * 700}
            self.assertEqual(self.client.post('/api/recipes', json=data).status_code, 201)
            self.assertEqual(self.client.post('/api/recipes', json=data).status_code, 413)
        self.assertEqual(self.client.get('/api/recipes').json()['total'], 1)

    def test_todoist_paginates_without_exposing_credentials_or_raw_text(self):
        from myplace.life import fetch_todoist

        requests = []

        def page(token, params, timeout):
            requests.append((token, params.copy(), timeout))
            return {'items': [{'completed_at': '2025-01-01', 'content': 'Fixture content', 'labels': ['life_home']}],
                    'next_cursor': None if params.get('cursor') else 'page.two'}

        with patch('myplace.life._todoist_page', side_effect=page):
            rows, window = fetch_todoist('synthetic-only')
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]['area'], 'home')
        self.assertNotIn('Fixture content', json.dumps(rows))
        self.assertEqual(window['days'], 30)
        self.assertEqual(requests[1][1], {**requests[0][1], 'cursor': 'page.two'})
