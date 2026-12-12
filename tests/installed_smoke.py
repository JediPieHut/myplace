"""Run with python -I after a non-editable install, not from the source tree."""

import io
import os
import platform
import tempfile
import zipfile
from pathlib import Path


def main(root):
    os.environ['HERMES_HOME'] = str(root / 'hermes')
    os.environ['MYPLACE_DATA_DIR'] = str(root / 'state')
    for key in list(os.environ):
        if key.startswith('MYPLACE_') and key != 'MYPLACE_DATA_DIR':
            del os.environ[key]
    home = Path(os.environ['HERMES_HOME'])
    home.mkdir()
    (home / 'config.yaml').write_text('model: example\n')
    from fastapi.testclient import TestClient
    from myplace.app import app, asset_root

    assert asset_root().name == 'assets', 'Expected installed wheel'
    url = 'http://127.0.0.1:8000'
    with TestClient(app, base_url=url, headers={'Origin': url}) as client:
        assert client.get('/').status_code == 200
        assert (asset_root() / 'skills/myplace-tools/SKILL.md').is_file()
        assert (asset_root() / 'examples/camera-prices/build_snapshot.py').is_file()
        assert client.get('/api/hermes/status').json()['detected']
        import subprocess
        import sys
        import json
        package = json.loads((asset_root() / 'packages/camera-prices.tool.json').read_bytes())
        package['definition']['title'] = '日本語 Café'
        fixture = root / 'unicode.tool.json'
        fixture.write_text(json.dumps(package), encoding='utf-8')
        for action in (['install', str(fixture)], ['export', 'camera-prices']):
            raw = subprocess.check_output([sys.executable, '-m', 'myplace.tools', *action], cwd=root,
                                          env=os.environ | {'PYTHONIOENCODING': 'cp1252', 'PYTHONPATH': ''})
            assert '日本語 Café' in str(json.loads(raw.decode('utf-8')))
        import hashlib
        for entry in client.get('/api/extensions/community').json()['entries']:
            data = client.get(entry['path'])
            assert data.status_code == 200 and hashlib.sha256(data.content).hexdigest() == entry['sha256']
        tabs = client.get('/api/tabs').json()['tabs']
        assert len(tabs) == 10 and not any(tab['installed'] for tab in tabs)
        for tab in tabs:
            key = tab['id']
            response = client.get(f'/api/extensions/{key}/source.zip')
            assert response.status_code == 200, (key, response.text[:100])
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                assert archive.testzip() is None and 'preview.html' in archive.namelist()
        for action in ('install', 'enable'):
            assert client.post('/api/tabs/system/' + action).status_code == 200
        assert client.get('/api/system').json()['platform'] == platform.system()
        for action in ('install', 'enable'):
            assert client.post('/api/tabs/agents/' + action).status_code == 200
        assert client.get('/api/hermes/overview').status_code == 409
        assert client.put('/api/setup', json={'completed': True, 'hermes_opt_in': 1}).status_code == 422
        assert client.put('/api/setup', json={'completed': True, 'hermes_opt_in': True}).status_code == 200
        status = client.get('/api/hermes/overview').json()
        assert status['status'] == 'connected' and status['processes']['status'] == 'ok'
        assert client.put('/api/setup', json={'completed': True, 'hermes_opt_in': False}).status_code == 200
        assert client.get('/api/hermes/overview').status_code == 409
        print('Installed wheel:', platform.system(), len(tabs), 'tabs, source archives and System OK')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as work:
        main(Path(work))
