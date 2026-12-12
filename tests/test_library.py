import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from _filesystem_links import directory_link

class LibraryTests(unittest.TestCase):
    def setUp(self):
        from myplace.library import create_router
        from myplace.store import Store, save_installation

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / 'state'
        self.plugins = Path(tmp.name) / 'plugins'
        self.store = Store(self.state)
        with self.store.session(write=True) as db:
            for kind in ('ideas', 'research'):
                manifest = {'id': kind, 'kind': kind, 'name': kind.title(), 'version': '1.0.0',
                            'description': 'Disposable fixture', 'api': 1}
                folder = self.plugins / kind
                folder.mkdir(parents=True)
                (folder / 'manifest.json').write_text(json.dumps(manifest))
                save_installation(db, manifest)
                db.execute('UPDATE installed SET enabled=1 WHERE id=?', (kind,))
        app = FastAPI()
        app.include_router(create_router(self.store, self.plugins))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def tab(self, kind, enabled):
        with self.store.session(write=True) as db:
            db.execute('UPDATE installed SET enabled=? WHERE id=?', (enabled, kind))

    def endpoint(self, kind='ideas', suffix=''):
        return f'/api/library/{kind}{suffix}'

    def save(self, kind='ideas', **fields):
        payload = {'title': 'A test idea', 'markdown': '# Fixture\n\nSome content.\n'} | fields
        response = self.client.post(self.endpoint(kind), json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_round_trip_import_search_and_links_with_backlinks(self):
        idea = self.save(title='First prototype', tags=['Berlin', ' BERLIN ', 'transit'])
        report_md = '---\ntitle: Source metadata\n---\n# Findings\n\nStraße and *raw* <b>HTML</b>\r\n'
        response = self.client.post(self.endpoint('research', '/import'), json={
            'filename': 'Fictional report.MD', 'format': 'report', 'summary': 'A pilot worked.',
            'markdown': report_md, 'tags': ['Transit'], 'links': [idea['id']],
        })
        self.assertEqual(response.status_code, 201, response.text)
        report = response.json()
        self.assertEqual(report['title'], 'Findings')
        self.assertEqual(report['links'][0]['title'], 'First prototype')
        detail = self.client.get(self.endpoint('research', '/' + report['id']))
        self.assertEqual(detail.json()['markdown'], report_md)
        self.assertEqual(detail.json()['summary'], 'A pilot worked.')
        self.assertEqual(detail.headers['cache-control'], 'no-store')
        detail = self.client.get(self.endpoint('ideas', '/' + idea['id'])).json()
        self.assertEqual(detail['tags'], ['berlin', 'transit'])
        self.assertEqual(detail['backlinks'][0]['id'], report['id'])
        query = {'q': 'STRASSE pilot', 'tag': 'TRANSIT', 'scope': 'all'}
        hits = self.client.get(self.endpoint(), params=query).json()['items']
        self.assertEqual([hit['id'] for hit in hits], [report['id']])
        self.assertNotIn('markdown', hits[0])
        self.assertEqual(self.client.get(self.endpoint('ideas', '/' + report['id'])).status_code, 404)
        summary = self.save('research', format='summary', title='Pilot summary')
        hits = self.client.get(self.endpoint('research'), params={'format': 'summary'}).json()['items']
        self.assertEqual([hit['id'] for hit in hits], [summary['id']])

    def test_gates_hide_other_kind_and_reject_wrong_plugin_snapshot(self):
        idea = self.save()
        report = self.save('research', links=[idea['id']])
        self.tab('research', False)
        items = self.client.get(self.endpoint(), params={'scope': 'all'}).json()
        self.assertEqual(items['available_kinds'], ['ideas'])
        self.assertEqual([row['id'] for row in items['items']], [idea['id']])
        self.assertEqual(self.client.get(self.endpoint('ideas', '/' + idea['id'])).json()['backlinks'], [])
        self.assertEqual(self.client.get(self.endpoint('research', '/' + report['id'])).status_code, 409)
        self.assertEqual(self.client.post(self.endpoint(), json={
            'title': 'No link', 'links': [report['id']],
        }).status_code, 422)
        with self.store.session(write=True) as db:
            db.execute('DELETE FROM installed WHERE id=?', ('ideas',))
        self.assertEqual(self.client.get(self.endpoint()).status_code, 409)
        with self.store.session(write=True) as db:
            db.execute('INSERT INTO installed VALUES (?, ?, 1)', ('ideas', json.dumps({
                'id': 'ideas', 'kind': 'tracker', 'name': 'Different kind', 'description': 'Fixture',
                'version': '1.0.0', 'api': 1, 'fields': [{'key': 'title', 'label': 'Title', 'type': 'text'}],
                'statuses': ['New'],
            })))
        self.assertEqual(self.client.get(self.endpoint()).status_code, 404)
        self.assertEqual(self.client.get(self.endpoint('tracker')).status_code, 404)

    def test_edit_requires_revision_and_preserves_links_to_disabled_view(self):
        report = self.save('research')
        idea = self.save(links=[report['id']])
        url = self.endpoint('ideas', '/' + idea['id'])
        before = self.client.get(url)
        body = {'title': 'Revised title', 'markdown': 'Updated Markdown.', 'links': []}
        self.assertEqual(self.client.put(url, json=body).status_code, 428)
        self.tab('research', False)
        edited = self.client.put(url, json=body, headers={'If-Match': before.headers['etag']})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertNotEqual(before.headers['etag'], edited.headers['etag'])
        self.assertEqual(edited.json()['links'], [])
        self.assertEqual(self.client.put(url, json=body, headers={'If-Match': before.headers['etag']}).status_code, 412)
        self.tab('research', True)
        current = self.client.get(url).json()
        self.assertEqual(current['title'], 'Revised title')
        self.assertEqual(current['links'][0]['id'], report['id'])
        # A draft opened while Research was disabled doesn't send the links field.
        unchanged_links = self.client.put(url, json={'title': 'No link changes'}, headers={'If-Match': edited.headers['etag']})
        self.assertEqual(unchanged_links.json()['links'][0]['id'], report['id'])

    def test_rejects_paths_oversize_payloads_bad_links_and_malformed_text(self):
        url = self.endpoint()
        for fields in ({'filename': '../outside.md', 'markdown': 'text'},
                       {'filename': 'outside.pdf', 'markdown': 'text'},
                       {'filename': 'blank.md', 'markdown': '   '},
                       {'filename': 'outside.md', 'path': str(self.state.parent / 'outside.md')}):
            self.assertEqual(self.client.post(url + '/import', json=fields).status_code, 422)
        for fields in ({'links': [uuid4().hex]}, {'title': '\ud800'}, {'markdown': 'text\x00'},
                       {'format': 'report'}, {'markdown': 'é' * 300_000}):
            response = self.client.post(url, content=json.dumps({'title': 'Demo'} | fields),
                                        headers={'Content-Type': 'application/json'})
            self.assertEqual(response.status_code, 422, response.text[:200])
        self.assertEqual(self.client.post(url, content='{}').status_code, 415)
        self.assertEqual(self.client.post(url, json={'markdown': '\n' * 1_700_000}).status_code, 413)
        self.assertEqual(self.client.get(url + '/not-an-id').status_code, 404)
        self.assertEqual(self.client.get(url).json()['items'], [])

    def test_agent_cli_opt_in_and_web_read_write_same_library(self):
        env = os.environ.copy()
        env.pop('MYPLACE_LIBRARY_AGENT_STATE_DIR', None)
        env['MYPLACE_DATA_DIR'] = str(self.state)

        def cli(*args, payload=None):
            return subprocess.run([sys.executable, '-m', 'myplace.library', *args], env=env,
                                  input=payload, encoding='utf-8', capture_output=True, timeout=10)

        refused = cli('list', 'ideas')
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('MYPLACE_LIBRARY_AGENT_STATE_DIR', refused.stderr)
        env['MYPLACE_LIBRARY_AGENT_STATE_DIR'] = str(self.state / 'missing')
        self.assertNotEqual(cli('list', 'ideas').returncode, 0)
        self.assertFalse((self.state / 'missing').exists())
        empty = self.state / 'not-a-library'
        empty.mkdir(mode=0o700)
        empty_db = empty / 'state.sqlite3'
        empty_db.touch(mode=0o600)
        env['MYPLACE_LIBRARY_AGENT_STATE_DIR'] = str(empty)
        self.assertNotEqual(cli('list', 'ideas').returncode, 0)
        self.assertEqual(empty_db.stat().st_size, 0)
        alias = self.state.parent / 'linked-state-dir'
        directory_link(alias, self.state)
        env['MYPLACE_LIBRARY_AGENT_STATE_DIR'] = str(alias)
        self.assertNotEqual(cli('list', 'ideas').returncode, 0)
        env['MYPLACE_LIBRARY_AGENT_STATE_DIR'] = str(self.state)
        result = cli('add', 'ideas', payload=json.dumps({'title': 'Agent note', 'markdown': '# Local\n'}))
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = json.loads(result.stdout)
        self.assertEqual(self.client.get(self.endpoint('ideas', '/' + entry['id'])).json(), entry)
        saved = self.save('research', summary='From the browser')
        result = cli('show', 'research', saved['id'], '--markdown')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, saved['markdown'])
        self.tab('research', False)
        self.assertNotEqual(cli('show', 'research', saved['id']).returncode, 0)
