"""Media router tests. All upstream traffic is intercepted in process."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from myplace.registry import KINDS
from myplace.store import Store, save_installation


MANIFEST = dict(id='media', kind='media', name='Media', version='1.0.0',
                description='Find films and series.', api=1)


class FakeResponse(BytesIO):
    def __init__(self, value, status=200, headers=()):
        super().__init__(value if isinstance(value, bytes) else json.dumps(value).encode())
        self.status = status
        self.headers = headers

    def getheaders(self):
        return self.headers


class MediaTests(unittest.TestCase):
    def setUp(self):
        from myplace.media import create_router

        tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(tmp)
        self.plugins = self.root / 'plugins'
        self.store = Store(self.root / 'state')
        self.env = {}
        self.calls = []
        self.replies = []
        self.enterContext(patch('myplace.media.HTTPSConnection', self.connect))
        self.enterContext(patch('myplace.media.HTTPConnection', self.connect))
        # The parent task owns registration of the new built-in kind.
        self.enterContext(patch('myplace.registry.KINDS', KINDS | {'media'}))
        self.catalog = self.enterContext(patch('myplace.media.disk_catalog', return_value={'media': MANIFEST}))
        app = FastAPI()
        app.include_router(create_router(self.store, self.plugins, env=self.env))
        self.client = self.enterContext(TestClient(app))

    def connect(self, host, port=None, *, timeout):
        owner = self

        class Connection:
            def request(self, method, path, body=None, headers=None):
                owner.calls.append((host, port, method, path, body, headers))

            def getresponse(self):
                return owner.replies.pop(0)

            def close(self):
                pass

        return Connection()

    def install(self, *, kind='media', enabled=True):
        with self.store.session(write=True) as db:
            manifest = MANIFEST if kind == 'media' else dict(
                MANIFEST, kind='tracker', statuses=['Planned'], fields=[dict(key='title', label='Title', type='text')])
            save_installation(db, manifest)
            if enabled:
                db.execute("UPDATE installed SET enabled=1 WHERE id='media'")

    def test_requires_enabled_installation_of_media_kind(self):
        path = '/api/media'
        self.assertEqual(self.client.get(path).status_code, 409)
        self.install(kind='tracker')
        self.assertEqual(self.client.get(path).status_code, 404)
        self.install(enabled=False)
        self.assertEqual(self.client.get(path).status_code, 409)
        self.assertEqual(self.client.get(path + '/sonarr/search?q=sample').status_code, 409)
        self.assertEqual(self.client.post(path + '/radarr/add/123').status_code, 409)
        self.install()
        self.catalog.return_value = {}
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.json()['services']['sonarr'], {'status': 'not_configured', 'can_add': False})
        self.assertEqual(self.calls, [])

    def configure(self, name, **values):
        self.env.update({f'MYPLACE_MEDIA_{name.upper()}_{key.upper()}': value for key, value in values.items()})

    def test_sonarr_search_only_returns_display_fields_and_uses_header_secret(self):
        self.install()
        token = self.root / 'sonarr-key'
        token.write_text('fictional-sonarr-key\n')
        if os.name != 'nt':
            token.chmod(0o600)
        self.configure('sonarr', url='https://media.example.test:8443/sonarr/', api_key_file=str(token))
        self.replies.append(FakeResponse([
            {'title': 'A & B fictional-sonarr-key', 'year': 2024, 'tvdbId': 12, 'id': 0,
             'images': [{'url': 'https://hidden.example.test/?token=fictional-sonarr-key'}]},
            {'title': 'Existing', 'tvdbId': 34, 'id': 8, 'path': '/private/series'},
            {'title': 'No provider ID'},
        ]))
        response = self.client.get('/api/media/sonarr/search', params={'q': ' A & B '})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'results': [
            {'title': 'A & B [redacted]', 'year': 2024, 'id': 12, 'already_added': False},
            {'title': 'Existing', 'year': None, 'id': 34, 'already_added': True},
        ]})
        self.assertEqual(self.calls[0][:5], ('media.example.test', 8443, 'GET', '/sonarr/api/v3/series/lookup?term=A+%26+B', None))
        self.assertEqual(self.calls[0][5]['X-Api-Key'], 'fictional-sonarr-key')

    def test_rejects_bad_base_urls_before_sending_credentials(self):
        self.install()
        for url in ('https://name:pass@media.example.test/sonarr', 'https://media.example.test/?key=secret',
                    'https://media.example.test/#', 'https://media.example.test/../proxy',
                    'http://remote.example.test/sonarr', 'file:///server'):
            with self.subTest(url=url):
                self.configure('sonarr', url=url, api_key='fictional-key')
                response = self.client.get('/api/media')
                self.assertEqual(response.json()['services']['sonarr']['status'], 'invalid_config')
        self.assertEqual(self.calls, [])

    def test_upstream_redirects_are_not_followed_or_returned(self):
        self.install()
        self.configure('radarr', url='https://media.example.test/radarr', api_key='fictional-key')
        self.replies.append(FakeResponse(b'private redirect details', 302, [('Location', 'https://elsewhere.test')]))
        response = self.client.get('/api/media/radarr/search?q=sample')
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json(), {'detail': 'Radarr search is unavailable'})
        self.assertEqual(len(self.calls), 1)

    def test_arr_add_uses_server_lookup_settings_and_confirms_readback(self):
        self.install()
        for name, kind, id_key, id_term in (('radarr', 'movie', 'tmdbId', 'tmdb'),
                                             ('sonarr', 'series', 'tvdbId', 'tvdb')):
            with self.subTest(service=name):
                self.calls.clear()
                self.configure(name, url=f'https://media.example.test/{name}', api_key='fictional-key',
                               quality_profile_id='5', root_folder='/fictional/library', search_on_add='1')
                self.replies.extend([
                    FakeResponse([]),
                    FakeResponse([{'title': 'Fictional title', id_key: 42, 'year': 2024, 'id': 0,
                                   'titleSlug': 'fictional-title', 'rootFolderPath': '/not-the-root',
                                   'qualityProfileId': 99, 'path': '/private/path'}]),
                    FakeResponse({'id': 21, id_key: 42, 'apiKey': 'fictional-key'}, 201),
                    FakeResponse({'id': 21, id_key: 42}),
                ])
                response = self.client.post(f'/api/media/{name}/add/42', json={'rootFolderPath': '/not-the-root'})
                self.assertEqual(response.status_code, 201)
                self.assertEqual(response.json(), {'status': 'added', 'id': 42})
                prefix = f'/{name}/api/v3/{kind}'
                self.assertEqual([(call[2], call[3]) for call in self.calls], [
                    ('GET', f'{prefix}?{id_key}=42'), ('GET', f'{prefix}/lookup?term={id_term}%3A42'),
                    ('POST', prefix), ('GET', f'{prefix}/21'),
                ])
                body = json.loads(self.calls[2][4])
                self.assertEqual(body['qualityProfileId'], 5)
                self.assertEqual(body['rootFolderPath'], '/fictional/library')
                self.assertEqual(body[id_key], 42)
                self.assertTrue(body['monitored'])
                self.assertTrue(body['addOptions']['searchForMovie' if name == 'radarr' else 'searchForMissingEpisodes'])
                self.assertNotIn('path', body)

    def test_add_existing_title_does_not_send_a_write(self):
        self.install()
        self.configure('sonarr', url='https://media.example.test', api_key='fictional-key',
                       quality_profile_id='5', root_folder='/fictional/library')
        self.replies.append(FakeResponse([{'title': 'Fictional title', 'tvdbId': 42, 'id': 21}]))
        self.assertEqual(self.client.post('/api/media/sonarr/add/42').status_code, 409)
        self.assertEqual([call[2] for call in self.calls], ['GET'])

    def test_add_requires_both_settings_and_a_positive_provider_id(self):
        self.install()
        self.configure('radarr', url='https://media.example.test', api_key='fictional-key', quality_profile_id='5')
        self.assertEqual(self.client.post('/api/media/radarr/add/42').status_code, 409)
        self.assertEqual(self.client.post('/api/media/radarr/add/0').status_code, 422)
        self.assertEqual(self.calls, [])

    def test_failed_add_readback_is_reported_as_unconfirmed(self):
        self.install()
        self.configure('radarr', url='https://media.example.test', api_key='fictional-key',
                       quality_profile_id='5', root_folder='/fictional/library')
        self.replies.extend([FakeResponse([]), FakeResponse([{'title': 'Example', 'tmdbId': 42}]),
                             FakeResponse({'id': 21}, 201), FakeResponse({'id': 21, 'tmdbId': 99})])
        response = self.client.post('/api/media/radarr/add/42')
        self.assertEqual(response.status_code, 502)
        self.assertIn('could not confirm', response.json()['detail'])
        self.assertFalse(json.loads(self.calls[2][4])['addOptions']['searchForMovie'])
        self.assertEqual([call[2] for call in self.calls].count('POST'), 1)

    def test_arr_queue_reports_progress_without_raw_paths_or_messages(self):
        self.install()
        for name, resource in (('radarr', 'movie'), ('sonarr', 'series')):
            with self.subTest(service=name):
                self.configure(name, url=f'https://media.example.test/{name}', api_key='fictional-key')
                self.replies.append(FakeResponse({'totalRecords': 99, 'records': [
                    {resource: {'title': 'Fictional title'}, 'size': 100, 'sizeleft': 25,
                     'status': 'downloading', 'outputPath': '/private/path', 'errorMessage': 'fictional-key'},
                ]}))
                response = self.client.get(f'/api/media/{name}/status')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {'status': 'ok', 'total': 99, 'items': [
                    {'title': 'Fictional title', 'state': 'downloading', 'progress': 75},
                ]})
                self.assertIn(f'/{name}/api/v3/queue?page=1&pageSize=20', self.calls[-1][3])
                self.assertIn(f'include{resource.title()}=true', self.calls[-1][3])

    def test_plex_status_counts_libraries_using_header_token(self):
        self.install()
        self.configure('plex', url='https://media.example.test/plex', token='fictional-plex-token')
        fixtures = (
            FakeResponse({'MediaContainer': {'size': 1, 'Directory': [{'title': 'Private library'}]}}),
            FakeResponse(b'<MediaContainer size="1"><Directory title="Private library"/></MediaContainer>'),
        )
        for reply in fixtures:
            self.replies.append(reply)
            response = self.client.get('/api/media/plex/status')
            self.assertEqual(response.json(), {'status': 'ok', 'libraries': 1})
            self.assertEqual(self.calls[-1][3], '/plex/library/sections')
            self.assertEqual(self.calls[-1][5]['X-Plex-Token'], 'fictional-plex-token')

    def test_qbittorrent_status_uses_scoped_session_and_ends_it(self):
        self.install()
        self.configure('qbittorrent', url='https://media.example.test/qbit', username='some user',
                       password='fictional&password')
        self.replies.extend([
            FakeResponse(b'Ok.', headers=[('Set-Cookie', 'SID=fictional-session; HttpOnly'), ('Set-Cookie', 'other=private')]),
            FakeResponse({'connection_status': 'connected', 'dl_info_speed': 12000, 'up_info_speed': 42,
                          'cookie': 'fictional-session'}),
            FakeResponse(b''),
        ])
        response = self.client.get('/api/media/qbittorrent/status')
        self.assertEqual(response.json(), {'status': 'ok', 'connection': 'connected',
                                            'download_bytes_per_second': 12000, 'upload_bytes_per_second': 42})
        login, transfer, logout = self.calls
        self.assertEqual(login[2:5], ('POST', '/qbit/api/v2/auth/login', b'username=some+user&password=fictional%26password'))
        self.assertEqual(login[5]['Origin'], 'https://media.example.test')
        self.assertEqual(login[5]['Referer'], 'https://media.example.test/qbit/')
        self.assertEqual(transfer[2:4], ('GET', '/qbit/api/v2/transfer/info'))
        self.assertEqual(logout[2:4], ('POST', '/qbit/api/v2/auth/logout'))
        self.assertEqual(transfer[5]['Cookie'], 'SID=fictional-session')
        self.assertEqual(logout[5]['Cookie'], transfer[5]['Cookie'])

    def test_qbittorrent_login_failure_does_not_query_transfer_status(self):
        self.install()
        self.configure('qbittorrent', url='https://media.example.test', username='some user', password='fictional&password')
        self.replies.append(FakeResponse(b'Fails. Private detail'))
        response = self.client.get('/api/media/qbittorrent/status')
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json(), {'detail': 'qBittorrent status is unavailable'})
        self.assertEqual(len(self.calls), 1)

    @unittest.skipIf(os.name == 'nt', 'POSIX permission bits are not Windows ACLs')
    def test_config_ignores_no_service_and_rejects_non_private_secret_files(self):
        self.install()
        token = self.root / 'insecure-key'
        token.write_text('fictional-key')
        token.chmod(0o644)
        self.configure('sonarr', url='https://media.example.test', api_key_file=str(token))
        response = self.client.get('/api/media')
        self.assertEqual(response.json()['services']['sonarr']['status'], 'invalid_config')
        self.assertEqual(response.json()['services']['plex']['status'], 'not_configured')
        self.assertNotIn(str(token), response.text)
        self.assertEqual(self.calls, [])
