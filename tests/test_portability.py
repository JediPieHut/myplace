import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _filesystem_links import directory_link, file_link
from myplace.__main__ import main
from myplace.extensions import LocalExtensions
from myplace.store import Store

class PortabilityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_server_state_directory_flag_overrides_environment_before_startup(self):
        state = self.root / 'new state'
        self.enterContext(patch.dict(os.environ, {'MYPLACE_DATA_DIR': str(self.root / 'old')}))
        self.enterContext(patch.object(sys, 'argv', ['myplace', '--state-dir', str(state)]))
        with patch('myplace.__main__.uvicorn.run') as run:
            run.side_effect = lambda *a, **kw: self.assertEqual(os.environ['MYPLACE_DATA_DIR'], str(state))
            main()
            run.assert_called_once()
        self.assertFalse(state.exists())

    def test_extension_installation_cannot_traverse_a_linked_state_subdirectory(self):
        outside = self.root / 'outside'
        outside.mkdir()
        state = self.root / 'state'
        state.mkdir()
        directory_link(state / 'extensions', outside)
        local = LocalExtensions(state)
        from myplace.extensions import snapshot_write
        with self.assertRaises((OSError, ValueError)):
            snapshot_write(local.pointer('ideas'), b'new pointer')
        self.assertEqual(list(outside.iterdir()), [])

    def test_store_rejects_a_database_replaced_with_a_link_between_sessions(self):
        store = Store(self.root / 'state')
        store.complete_setup()
        original = store.db.with_name('original.sqlite3')
        store.db.rename(original)
        file_link(self, store.db, original)
        with self.assertRaises((OSError, ValueError)):
            store.setup_completed()

    def test_store_rejects_a_linked_sqlite_journal(self):
        store = Store(self.root / 'state')
        store.prepare()
        target = self.root / 'untouched'
        target.write_bytes(b'leave intact')
        journal = store.db.with_name(store.db.name + '-journal')
        file_link(self, journal, target)
        with self.assertRaises((OSError, ValueError)):
            store.complete_setup()
        self.assertEqual(target.read_bytes(), b'leave intact')

    @unittest.skipIf(os.name == 'nt', 'POSIX permission modes are not Windows ACLs')
    def test_new_state_keeps_private_posix_permissions(self):
        store = Store(self.root / 'state')
        store.prepare()
        self.assertEqual(store.path.stat().st_mode & 0o077, 0)
        self.assertEqual(store.db.stat().st_mode & 0o077, 0)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'Platform has no FIFO support')
    def test_feed_rejects_a_fifo_without_waiting_for_a_writer(self):
        from myplace.watches import _read_feed

        fifo = self.root / 'feed'
        os.mkfifo(fifo)
        with self.assertRaises((OSError, ValueError)):
            _read_feed(fifo)

    def test_feed_and_media_file_reject_linked_parent(self):
        from myplace.media import _setting
        from myplace.watches import _read_feed

        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'feed.json').write_bytes(b'{"offers":[]}')
        with (outside / 'key').open('wb') as key:
            key.write(b'fictional-key')
        if os.name != 'nt':
            (outside / 'key').chmod(0o600)
        alias = self.root / 'alias'
        directory_link(alias, outside)
        with self.assertRaises((OSError, ValueError)):
            _setting({'MYPLACE_MEDIA_SONARR_API_KEY_FILE': str(alias / 'key')}, 'sonarr', 'API_KEY')
        with self.assertRaises((OSError, ValueError)):
            _read_feed(str(alias / 'feed.json'))
