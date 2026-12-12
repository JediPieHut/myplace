import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class HermesBridgeTests(unittest.TestCase):
    def test_metadata_only_discovery_respects_pinned_profile(self):
        from myplace.hermes_bridge import discover, status

        with TemporaryDirectory() as tmp:
            home = Path(tmp) / 'private-home'
            root = home / '.hermes'
            selected = root / 'profiles' / 'research'
            selected.mkdir(parents=True)
            (root / 'config.yaml').touch()
            (selected / 'profile.yaml').touch()
            (selected.parent / 'empty').mkdir()
            with patch('myplace.hermes_bridge.shutil.which', return_value=None), \
                 patch('pathlib.Path.open', side_effect=AssertionError('Status must not read file contents')):
                found = discover({'HERMES_HOME': str(selected)}, home=home)
                self.assertEqual(status(found), {
                    'detected': True, 'enabled': False, 'opted_in': False, 'status': 'detected',
                    'profile_count': 1, 'cli_available': False,
                })
                self.assertEqual(status(found, enabled=True, opted_in=True)['status'], 'connected')
            self.assertEqual(found.active.name, 'research')
            self.assertNotIn('private-home', json.dumps(status(found)))
            self.assertNotIn('research', json.dumps(status(found)))

    def test_linked_profiles_and_sibling_metadata_are_not_disclosed(self):
        from _filesystem_links import directory_link
        from myplace.hermes_bridge import discover, inventory
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / '.hermes'
            work = root / 'profiles' / 'work'
            sibling = work.parent / 'private'
            for path in (work, sibling):
                path.mkdir(parents=True)
                (path / 'config.yaml').write_text('mcp_servers: {' + path.name + ': {}}')
            selected = discover({'HERMES_HOME': str(work)})
            self.assertNotIn('private', json.dumps(inventory(selected)))
            target = root.parent / 'outside'
            work.parent.rename(target)
            directory_link(root / 'profiles', target)
            self.assertFalse(discover({'HERMES_HOME': str(work)}).profiles)
            self.assertFalse(discover({}, home=root.parent, system='Linux').profiles)

    def test_explicit_overrides_never_fall_back_to_another_home(self):
        from myplace.hermes_bridge import discover, status

        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            root = home / '.hermes'
            root.mkdir()
            (root / 'config.yaml').touch()
            external = home / 'local-install'
            active = external / 'profiles' / 'desk'
            active.mkdir(parents=True)
            (active / 'state.db').touch()
            with patch('myplace.hermes_bridge.shutil.which', return_value=None):
                missing = discover({'MYPLACE_HERMES_HOME': str(home / 'missing')}, home=home)
                self.assertFalse(status(missing)['detected'])
                selected = discover({'MYPLACE_HERMES_HOME': str(external),
                                     'MYPLACE_HERMES_PROFILE': 'desk'}, home=home)
                self.assertEqual(selected.active.name, 'desk')
                invalid = discover({'MYPLACE_HERMES_PROFILE': '../missing'}, home=home)
                self.assertIsNone(invalid.active)
                only_db = discover({'MYPLACE_HERMES_STATE_DB': str(active / 'state.db')}, home=home / 'isolated')
                self.assertTrue(status(only_db)['detected'])
                native = discover({'LOCALAPPDATA': str(home)}, home=home / 'isolated', system='Windows')
                self.assertFalse(status(native)['detected'])
                (home / 'hermes').mkdir()
                (home / 'hermes' / 'config.yaml').touch()
                native = discover({'LOCALAPPDATA': str(home)}, home=home / 'isolated', system='Windows')
                self.assertEqual(native.active.home, home / 'hermes')

    def test_platform_defaults_respect_hermes_data_directory_suffix(self):
        from myplace.hermes_bridge import discover

        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            for system, root in (('Windows', home / 'AppData' / 'Local' / 'hermes-dev'),
                                 ('Darwin', home / '.hermes-dev')):
                root.mkdir(parents=True)
                (root / 'config.yaml').touch()
                found = discover({'HERMES_DATA_DIR_SUFFIX': '-dev'}, home=home, system=system)
                self.assertEqual(found.active.home, root)

    def test_inventory_uses_only_profile_capability_and_schedule_metadata(self):
        from myplace.hermes_bridge import discover, inventory, resolve_active

        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            root = home / '.hermes'
            desk = root / 'profiles' / 'desk'
            (desk / 'skills' / 'productivity' / 'weather-help').mkdir(parents=True)
            (desk / 'cron').mkdir()
            (root / 'active_profile').write_text('desk\n', encoding='utf-8')
            (root / 'config.yaml').write_text('toolsets: [hermes-cli]\n', encoding='utf-8')
            (desk / 'config.yaml').write_text('''
platform_toolsets:
  cli: [web, terminal, /private-tool-path]
agent:
  disabled_toolsets: [terminal]
mcp_servers:
  sample-server:
    command: private-command
    env: {TOKEN: private-mcp-token}
  paused-server:
    enabled: false
''', encoding='utf-8')
            (desk / 'skills' / 'productivity' / 'weather-help' / 'SKILL.md').write_text('private-skill-body')
            (desk / 'skills' / '.archive' / 'old').mkdir(parents=True)
            (desk / 'skills' / '.archive' / 'old' / 'SKILL.md').touch()
            (desk / '.env').write_text('PRIVATE_TOKEN=never-read')
            (desk / 'cron' / 'jobs.json').write_text(json.dumps({'jobs': [
                {'name': 'private-job', 'prompt': 'private-prompt', 'enabled': True,
                 'schedule': {'kind': 'cron', 'expr': '0 9 * * MON-FRI', 'display': 'private-display'},
                 'next_run_at': '2026-03-01T10:00:00+00:00', 'deliver': 'private-destination'},
                {'enabled': True, 'state': 'paused', 'schedule': {'kind': 'interval', 'minutes': 30},
                 'next_run_at': 'private-bad-date'},
                {'schedule': {'kind': 'cron', 'expr': 'private expr 0 * *'}},
            ]}), encoding='utf-8')
            found = resolve_active(discover({}, home=home, system='Linux'))
            self.assertEqual(found.active.name, 'desk')
            result = inventory(found)
            self.assertEqual(result['agents']['items'], [
                {'name': 'default', 'active': False, 'source': 'default'},
                {'name': 'desk', 'active': True, 'source': 'default'},
            ])
            self.assertEqual(result['skills']['items'], [{'name': 'weather-help', 'profile': 'desk'}])
            self.assertEqual(result['tools']['items'], [
                {'name': 'hermes-cli', 'kind': 'toolset', 'profile': 'default'},
                {'name': 'sample-server', 'kind': 'mcp', 'profile': 'desk'},
                {'name': 'web', 'kind': 'toolset', 'profile': 'desk'},
            ])
            self.assertEqual(result['cron']['items'], [
                {'profile': 'desk', 'schedule': '0 9 * * MON-FRI', 'enabled': True,
                 'next_run_at': '2026-03-01T10:00:00+00:00'},
                {'profile': 'desk', 'schedule': 'every 30m', 'enabled': False, 'next_run_at': None},
            ])
            self.assertNotIn('private-', json.dumps(result))
            self.assertNotIn(tmp, json.dumps(result))

    def test_bad_inventory_sources_degrade_independently(self):
        from myplace.hermes_bridge import discover, inventory

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / '.hermes'
            (root / 'cron').mkdir(parents=True)
            (root / 'config.yaml').write_text('toolsets: [', encoding='utf-8')
            (root / 'cron' / 'jobs.json').write_text('{bad json', encoding='utf-8')
            result = inventory(discover({}, home=Path(tmp), system='Linux'))
            self.assertEqual(result['agents']['status'], 'ok')
            self.assertEqual(result['tools'], {'status': 'unavailable', 'items': []})
            self.assertEqual(result['cron'], {'status': 'unavailable', 'items': []})
