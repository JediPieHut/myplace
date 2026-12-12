from base64 import b64encode
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from _filesystem_links import directory_link, file_link

ROOT = Path(__file__).resolve().parents[1]
RENDERERS = {
    'agents': ('telemetry.js', 'telemetry.css'),
    'budget': ('paycycle/core.js', 'paycycle/budget.js', 'paycycle/budget.css'),
    'games': ('tools.js', 'tools.css'),
    'ideas': ('library.js', 'library.css'),
    'listings': ('watches.js', 'watches.css'),
    'media': ('media.js', 'media.css'),
    'recipes': ('life.js', 'life.css'),
    'research': ('library.js', 'library.css'),
    'system': ('telemetry.js', 'telemetry.css'),
    'todoist': ('life.js', 'life.css'),
}


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        from myplace.extensions import extension_router

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        app = FastAPI()
        app.include_router(extension_router(ROOT, ROOT / 'static', self.root))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_all_ten_sources_download_with_real_assets(self):
        entries = self.client.get('/api/extensions').json()['tabs']
        self.assertEqual({entry['id'] for entry in entries}, set(RENDERERS))
        shared = {'manifest.json', 'plugin.js', 'plugin.css', 'README.md', 'preview.html',
                  'fixture.json', 'extension.json', 'LICENSE', 'harness.js', 'base.css'}
        for entry in entries:
            key = entry['id']
            with self.subTest(tab=key):
                result = self.client.get(entry['source'])
                self.assertEqual(result.status_code, 200)
                self.assertIn('attachment', result.headers['content-disposition'])
                with ZipFile(io.BytesIO(result.content)) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertEqual(set(archive.namelist()), shared | set(RENDERERS[key]))
                    self.assertEqual(archive.read('manifest.json'), (ROOT / 'plugins' / key / 'manifest.json').read_bytes())
                    self.assertEqual(json.loads(archive.read('manifest.json'))['kind'], key)
                    self.assertEqual(archive.read('base.css'), (ROOT / 'static' / 'style.css').read_bytes())
                    for asset in RENDERERS[key]:
                        self.assertEqual(archive.read(asset), (ROOT / 'static' / asset).read_bytes())
                    preview = archive.read('preview.html')
                    self.assertIn(b'<iframe sandbox="allow-scripts allow-forms"', preview)
                    self.assertNotIn(b'allow-same-origin', preview)
                    self.assertIn(b"connect-src &#x27;none&#x27;", preview)
                    for asset in (*RENDERERS[key], 'base.css', 'plugin.css', 'harness.js', 'plugin.js'):
                        self.assertIn(b64encode(archive.read(asset)), preview)
                    scripts = [b64encode(archive.read(asset)) for asset in RENDERERS[key] if asset.endswith('.js')]
                    offsets = [preview.index(script) for script in scripts]
                    self.assertEqual(offsets, sorted(offsets))
                context = self.client.get(entry['context'])
                self.assertEqual(context.status_code, 200)
                self.assertEqual(context.json()['source_sha256'], hashlib.sha256(result.content).hexdigest())
                self.assertEqual(set(context.json()['source_files']), shared | set(RENDERERS[key]))
        self.assertEqual(self.client.get('/api/extensions/unknown/source.zip').status_code, 404)

    def test_review_snapshot_is_opt_in_content_addressed_and_isolated(self):
        from myplace.extensions import LocalExtensions, pack_directory

        raw = self.client.get('/api/extensions/ideas/source.zip').content
        source = self.root / 'work'
        with ZipFile(io.BytesIO(raw)) as archive:
            archive.extractall(source)
        (source / 'plugin.js').write_text("document.querySelector('main').textContent = 'Reviewed local';")
        digest = hashlib.sha256(pack_directory(source)).hexdigest()
        extensions = LocalExtensions(self.root)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            extensions.install(source, '0' * 64)
        self.assertEqual(extensions.install(source, digest), ('ideas', digest))
        frame_url = f'/api/extensions/ideas/frame/{digest}'
        self.assertEqual(self.client.get(frame_url).status_code, 404)
        extensions.activate('ideas', digest)
        self.assertEqual(self.client.get('/api/extensions/ideas/local').json()['frame'], frame_url)
        frame = self.client.get(frame_url)
        self.assertEqual(frame.status_code, 200)
        self.assertIn('sandbox allow-scripts allow-forms', frame.headers['content-security-policy'])
        self.assertNotIn('allow-same-origin', frame.headers['content-security-policy'])
        self.assertIn("connect-src 'none'", frame.headers['content-security-policy'])
        (source / 'plugin.js').write_text('throw new Error("unreviewed");')
        self.assertEqual(self.client.get(frame_url).content, frame.content)
        extensions.deactivate('ideas')
        self.assertEqual(self.client.get(frame_url).status_code, 404)
        extensions.activate('ideas', digest)
        self.assertEqual(self.client.get(frame_url).content, frame.content)

    def test_extra_source_files_fail_closed(self):
        from myplace.extensions import pack_directory

        raw = self.client.get('/api/extensions/ideas/source.zip').content
        source = self.root / 'work'
        with ZipFile(io.BytesIO(raw)) as archive:
            archive.extractall(source)
        (source / 'credentials.txt').touch()
        with self.assertRaises(ValueError):
            pack_directory(source)

    def test_symlink_source_files_fail_closed(self):
        from myplace.extensions import pack_directory

        raw = self.client.get('/api/extensions/ideas/source.zip').content
        source = self.root / 'work'
        with ZipFile(io.BytesIO(raw)) as archive:
            archive.extractall(source)
        (source / 'plugin.js').unlink()
        file_link(self, source / 'plugin.js', ROOT / 'static' / 'app.js')
        with self.assertRaises(ValueError):
            pack_directory(source)

    def test_budget_pack_regenerates_with_edits_and_rejects_extra_renderer_files(self):
        from myplace.extensions import main, pack_directory

        result = self.client.get('/api/extensions/budget/source.zip')
        self.assertEqual(result.status_code, 200)
        source = self.root / 'budget'
        with ZipFile(io.BytesIO(result.content)) as archive:
            archive.extractall(source)
        self.assertEqual(pack_directory(source), result.content)
        edit = b'document.title = "Edited locally";\n'
        (source / 'plugin.js').write_bytes(edit)
        self.assertNotIn(b64encode(edit), (source / 'preview.html').read_bytes())
        main(['--state-dir', str(self.root), 'preview', str(source)])
        self.assertIn(b64encode(edit), (source / 'preview.html').read_bytes())
        (source / 'paycycle' / 'unused.js').touch()
        with self.assertRaises(ValueError):
            pack_directory(source)
        (source / 'paycycle' / 'unused.js').unlink()
        real = source / 'paycycle'
        moved = real.rename(self.root / 'paycycle-copy')
        directory_link(real, moved)
        with self.assertRaises(ValueError):
            pack_directory(source)

    def test_bundled_community_index_verifies_real_tracker(self):
        index = self.client.get('/api/extensions/community').json()
        self.assertEqual(index['schema'], 1)
        entry = next(row for row in index['entries'] if row['kind'] == 'tracker')
        response = self.client.get(entry['path'])
        self.assertEqual(hashlib.sha256(response.content).hexdigest(), entry['sha256'])
        self.assertEqual(response.json()['id'], entry['id'])
        self.assertEqual(response.json()['kind'], 'tracker')

    def test_remote_tracker_must_match_expected_hash_before_download(self):
        raw = (ROOT / 'packages' / 'garden.json').read_bytes()
        url = f'https://raw.githubusercontent.com/owner/repo/{"a" * 40}/garden.json'
        payload = {'url': url, 'kind': 'tracker', 'digest': hashlib.sha256(raw).hexdigest()}
        with patch('myplace.extensions.fetch_public_file', return_value=raw):
            path = '/api/extensions/github'
            self.assertEqual(self.client.get(path, params=payload).status_code, 405)
            result = self.client.post(path, params=payload)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.content, raw)
            self.assertIn('attachment', result.headers['content-disposition'])
            rejected = self.client.post(path, params=payload | {'digest': '0' * 64})
            self.assertEqual(rejected.status_code, 422)
            self.assertIn('SHA-256', rejected.json()['detail'])

    def test_tampering_with_stored_bytes_blocks_frame(self):
        from myplace.extensions import LocalExtensions

        raw = self.client.get('/api/extensions/ideas/source.zip').content
        source = self.root / 'work'
        with ZipFile(io.BytesIO(raw)) as archive:
            archive.extractall(source)
        digest = hashlib.sha256(raw).hexdigest()
        local = LocalExtensions(self.root)
        local.install(source, digest)
        local.activate('ideas', digest)
        path = self.root / 'extensions' / 'ideas' / f'{digest}.zip'
        path.write_bytes(raw + b'changed')
        self.assertEqual(self.client.get(f'/api/extensions/ideas/frame/{digest}').status_code, 404)
        self.assertEqual(self.client.get('/api/extensions/ideas/local').json(), {'active': False})

    def test_pinned_github_urls_do_not_accept_ambiguous_destinations(self):
        from myplace.extensions import github_url

        url = f'https://raw.githubusercontent.com/owner/repo/{"a" * 40}/nested/index.json'
        self.assertEqual(github_url(url), url)
        for bad in [url.replace('https:', 'http:'), url.replace('owner/', 'owner@/'), url + '?foo=bar',
                    url.replace('/nested/', '/../'), url.replace('/nested/', '/%2e%2e/'),
                    url.replace('a' * 40, 'main'), url.replace('.com/', '.com.evil.test/'),
                    url.replace('nested/', '//'), url.replace('.com/', '.com:443/'), url + '#x']:
            with self.subTest(url=bad), self.assertRaises(ValueError):
                github_url(bad)
