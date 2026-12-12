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
    from fastapi.testclient import TestClient
    from myplace.app import app, asset_root

    assert asset_root().name == 'assets', 'Expected installed wheel'
    url = 'http://127.0.0.1:8000'
    with TestClient(app, base_url=url, headers={'Origin': url}) as client:
        assert client.get('/').status_code == 200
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
        print('Installed wheel:', platform.system(), len(tabs), 'tabs, source archives and System OK')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as work:
        main(Path(work))
