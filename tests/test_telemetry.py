from contextlib import nullcontext
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import sqlite3
import subprocess
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient


class TelemetryTests(unittest.TestCase):
    def test_routes_check_installation_and_kind_before_touching_sources(self):
        from myplace.telemetry import create_router

        with TemporaryDirectory() as tmp:
            store = Mock()
            store.path = Path(tmp)
            store.session.side_effect = nullcontext
            store.setup_completed.return_value = True
            store.hermes_opted_in.return_value = True
            metrics, agents = Mock(return_value={"sample": True}), Mock(return_value={"status": "off"})
            app = FastAPI()
            with patch('myplace.telemetry.installed') as installed, patch('myplace.telemetry.disk_catalog') as catalog:
                catalog.return_value = {key: {'kind': key} for key in ('system', 'agents')}
                app.include_router(create_router(store, Path(tmp), metrics=metrics, agents=agents,
                                                 env={'MYPLACE_HERMES_HOME': tmp}))
                with TestClient(app) as client:
                    for key, collector in (('system', metrics), ('agents', agents)):
                        with self.subTest(tab=key):
                            installed.return_value = (None, False)
                            self.assertEqual(client.get(f'/api/{key}').status_code, 409)
                            installed.return_value = ({'kind': 'tracker'}, True)
                            self.assertEqual(client.get(f'/api/{key}').status_code, 404)
                            installed.return_value = ({'kind': key}, False)
                            self.assertEqual(client.get(f'/api/{key}').status_code, 409)
                            collector.assert_not_called()
                            installed.return_value = ({'kind': key}, True)
                            response = client.get(f'/api/{key}')
                            self.assertEqual(response.status_code, 200)
                            self.assertEqual(response.headers['cache-control'], 'no-store')
                            collector.assert_called_once()
                            self.assertEqual(client.post(f'/api/{key}').status_code, 405)

    def test_hermes_detection_precedes_consent_and_all_reads_require_it(self):
        from myplace.telemetry import create_router

        with TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.db'
            with sqlite3.connect(state) as db:
                db.executescript('''
                    CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, started_at REAL,
                        input_tokens INTEGER, output_tokens INTEGER, hidden INTEGER, title TEXT);
                    INSERT INTO sessions VALUES ('private-id', 'sample-model', unixepoch('now'), 5, 2, 0, 'private-title');
                ''')
            db.close()
            store = Mock()
            store.session.side_effect = nullcontext
            store.path = Path(tmp)
            app = FastAPI()
            app.include_router(create_router(store, Path(tmp), env={'MYPLACE_HERMES_HOME': tmp}))
            paths = ('/api/hermes/overview', '/api/agents', '/api/agents/balances')
            with TestClient(app) as client, patch('myplace.telemetry.installed') as installed, \
                 patch('myplace.telemetry.disk_catalog', return_value={'agents': {'kind': 'agents'}}):
                with patch('myplace.telemetry._read_db', side_effect=AssertionError('Consent required')), \
                     patch('pathlib.Path.open', side_effect=AssertionError('Consent required')):
                    for completed, opted_in, enabled in ((False, False, False), (False, True, True),
                                                         (True, False, True), (True, True, False)):
                        installed.return_value = ({'kind': 'agents'}, enabled)
                        store.setup_completed.return_value = completed
                        store.hermes_opted_in.return_value = opted_in
                        summary = client.get('/api/hermes/status')
                        self.assertEqual(summary.status_code, 200)
                        self.assertEqual(summary.headers['cache-control'], 'no-store')
                        self.assertTrue(summary.json()['detected'])
                        self.assertEqual(summary.json()['enabled'], enabled)
                        self.assertEqual(summary.json()['opted_in'], completed and opted_in)
                        self.assertEqual(summary.json()['status'], 'detected')
                        for path in paths:
                            self.assertEqual(client.get(path).status_code, 409)
                installed.return_value = ({'kind': 'agents'}, True)
                result = client.get('/api/hermes/overview?days=7')
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers['cache-control'], 'no-store')
                self.assertEqual(result.json()['status'], 'connected')
                self.assertEqual(result.json()['usage']['days'], 7)
                self.assertEqual(result.json()['usage']['totals']['sessions'], 1)
                self.assertEqual(result.json()['usage']['models'][0]['model'], 'sample-model')
                self.assertEqual(result.json()['agents']['items'][0]['name'], 'default')
                self.assertNotIn('private-', result.text)
                self.assertNotIn(tmp, result.text)
                self.assertEqual(client.get('/api/agents').json()['usage']['totals']['sessions'], 1)
                with patch('myplace.telemetry._read_db', side_effect=AssertionError('No session query for balances')):
                    balances = client.get('/api/agents/balances')
                    self.assertEqual(balances.status_code, 200)
                    self.assertEqual(balances.headers['cache-control'], 'no-store')
                    self.assertNotIn('usage', balances.json())
                self.assertEqual(client.get('/api/hermes/overview?days=0').status_code, 422)
                self.assertEqual(client.post('/api/hermes/overview').status_code, 405)

    def test_system_samples_deltas_and_exposes_only_selected_metadata(self):
        from myplace.telemetry import collect_system

        disks = [SimpleNamespace(mountpoint='/', fstype='ext4', device='private-source', opts='secret-option'),
                 SimpleNamespace(mountpoint='/media/sample', fstype='ext4')]
        ram = SimpleNamespace(total=100, available=40, used=52, percent=60)
        disk = SimpleNamespace(total=100, used=75, free=25, percent=75)
        before = {1: (1, 2, 20, 'one', True), 2: (1, 5, 95, 'two', False)}
        after = {1: (1, 2.5, 20, 'one', True), 2: (1, 5.2, 95, 'two', False), 3: (1, 80, 10, 'new', False)}
        unit = {'unit': 'demo@private-instance.service', 'active': 'active', 'sub': 'running',
                'load': 'loaded', 'description': 'private-description'}
        with patch('myplace.telemetry.platform.system', return_value='Linux'), \
             patch('myplace.telemetry.psutil') as ps, patch('myplace.telemetry._processes', side_effect=(before, after)), \
             patch('myplace.telemetry.time.monotonic', side_effect=(10, 10, 11, 11)), \
             patch('myplace.telemetry.os.getuid', return_value=1000, create=True), \
             patch('myplace.telemetry.shutil.which', return_value='/usr/bin/systemctl'), \
             patch('myplace.telemetry.subprocess.run') as run:
            ps.cpu_count.return_value = 4
            ps.cpu_percent.return_value = 35
            ps.virtual_memory.return_value = ram
            ps.disk_partitions.return_value = disks
            ps.disk_usage.return_value = disk
            ps.net_io_counters.side_effect = ({'eth0': SimpleNamespace(bytes_recv=5, bytes_sent=10)},
                                             {'eth0': SimpleNamespace(bytes_recv=15, bytes_sent=30)})
            ps.boot_time.return_value = 1000
            run.side_effect = (SimpleNamespace(stdout=json.dumps([unit])), subprocess.TimeoutExpired('systemctl', 1))
            result = collect_system('/')
        self.assertEqual(result['cpu'], {'percent': 35, 'count': 4})
        self.assertEqual(result['memory']['used'], 60)
        self.assertEqual([row['mount'] for row in result['disks']], ['/', '/media/sample'])
        self.assertEqual(result['network'][0]['receive_bytes_per_second'], 10)
        self.assertEqual(result['processes']['by_cpu'][0]['pid'], 1)
        self.assertIsNone(next(row for row in result['processes']['by_cpu'] if row['pid'] == 3)['cpu_percent'])
        self.assertEqual(result['processes']['by_memory'][0]['pid'], 2)
        self.assertEqual(result['processes']['hermes'], [result['processes']['by_cpu'][0]])
        self.assertTrue(result['processes']['hermes'][0]['is_hermes'])
        self.assertEqual(result['services']['system']['units'][0]['name'], 'demo@….service')
        self.assertEqual(result['services']['user']['status'], 'unavailable')
        self.assertNotIn('private-', json.dumps(result))
        self.assertNotIn('secret-option', json.dumps(result))

    def test_windows_and_macos_metrics_do_not_assume_linux(self):
        from myplace.telemetry import collect_system

        for system, state, root, load in (
            ('Windows', PureWindowsPath('D:/fixture/state'), 'D:\\', None),
            ('Darwin', Path('/fixture/state'), '/', [1.0, 2.0, 3.0]),
        ):
            with self.subTest(system=system), patch('myplace.telemetry.platform.system', return_value=system), \
                 patch('myplace.telemetry.os.getloadavg', create=True, side_effect=(
                     OSError() if load is None else None), return_value=load), \
                 patch('myplace.telemetry.psutil') as ps, patch('myplace.telemetry.subprocess.run') as run:
                ps.process_iter.return_value = []
                ps.disk_partitions.return_value = []
                ps.net_io_counters.return_value = None
                ps.virtual_memory.return_value = SimpleNamespace(total=100, available=40, percent=60)
                ps.boot_time.return_value = 1000
                result = collect_system(state)
                self.assertEqual(result['platform'], system)
                self.assertEqual(result['load'], load)
                self.assertEqual(result['network'], [])
                self.assertEqual([disk['mount'] for disk in result['disks']], [root])
                self.assertEqual(result['services']['system']['status'], 'unavailable')
                run.assert_not_called()

    def test_hermes_process_classification_uses_only_known_launch_signatures(self):
        from myplace.telemetry import _processes

        signatures = [
            ('/usr/bin/python3.14', ['python', '-I', '-c', 'private-arg'], True),
            ('/usr/bin/python3.13', ['python', '-m', 'hermes_cli.main', 'gateway', 'private-arg'], True),
            (r'C:\Apps\Hermes Agent.exe', [], True),
            ('/usr/bin/python3', ['python', '-m', 'another_app', 'hermes'], False),
            ('/usr/bin/node', ['node', '/srv/unrelated/cli.js', 'hermes'], False),
            ('/usr/bin/python3', ['python', '/opt/hermes-agent/hermes_cli/main.py', 'private-arg'], True),
            ('/usr/bin/python3', ['python', '/private-work/hermes_cli/main.py'], False),
        ]
        processes = []
        for pid, (exe, args, _) in enumerate(signatures):
            process = Mock(pid=pid)
            process.oneshot.side_effect = nullcontext
            process.name.return_value = 'hermes' if pid == 0 else 'other'
            process.exe.return_value = exe
            process.cmdline.return_value = args
            process.cpu_times.return_value = SimpleNamespace(user=1, system=2)
            process.memory_info.return_value = SimpleNamespace(rss=5000)
            process.create_time.return_value = 1000
            processes.append(process)
        with patch('myplace.telemetry.psutil.process_iter', return_value=processes):
            result = _processes()
        self.assertEqual([row[-1] for row in result.values()], [known for _, _, known in signatures])
        self.assertNotIn('private-', json.dumps(result))
        processes[0].cmdline.assert_not_called()
        processes[2].cmdline.assert_not_called()

    def test_hermes_usage_reads_wal_groups_projects_and_models_without_double_counting(self):
        from myplace.telemetry import collect_agents

        with TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state #sample.db'
            projects = Path(tmp) / 'projects.db'
            with sqlite3.connect(projects) as db:
                db.executescript('''
                    CREATE TABLE projects (id TEXT, slug TEXT, primary_path TEXT, archived INTEGER);
                    CREATE TABLE project_folders (project_id TEXT, path TEXT);
                    INSERT INTO projects VALUES ('p_sample', 'demo-project', '/private-path/demo', 0);
                ''')
            db.close()
            db = sqlite3.connect(state)
            self.addCleanup(db.close)
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, project_id TEXT, cwd TEXT,
                    started_at REAL, input_tokens INTEGER, output_tokens INTEGER, actual_cost_usd REAL,
                    estimated_cost_usd REAL, cost_status TEXT, title TEXT, system_prompt TEXT);
                CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT,
                    input_tokens INTEGER, output_tokens INTEGER, actual_cost_usd REAL NOT NULL DEFAULT 0,
                    estimated_cost_usd REAL, cost_status TEXT, billing_base_url TEXT);
                INSERT INTO sessions VALUES ('private-id', 'first', 'p_sample', '/private-path/elsewhere',
                    999999, 110, 30, 0.6, 0.7, 'estimated', 'private-title', 'private-prompt');
                INSERT INTO sessions VALUES ('legacy-id', 'legacy', NULL, '/private-path/demo/subdir',
                    999995, 10, 5, NULL, 0.1, 'estimated', 'another-private-title', 'another-private-prompt');
                INSERT INTO sessions VALUES ('outside-window', 'legacy', NULL, NULL, 1, 2000, 0, NULL, 2, NULL, '', '');
                INSERT INTO session_model_usage VALUES ('private-id', 'first', 'sample-provider', 60, 10,
                    0.6, 0.5, 'final', 'https://private-url.invalid');
                INSERT INTO session_model_usage VALUES ('private-id', 'second', 'sample-provider', 40, 20,
                    0, 0.2, 'estimated', 'https://private-url.invalid');
            ''')
            initial = state.read_bytes()
            result = collect_agents({'MYPLACE_HERMES_STATE_DB': str(state),
                                     'MYPLACE_HERMES_PROJECTS_DB': str(projects)}, now=1_000_000, days=7)
            self.assertEqual(state.read_bytes(), initial)
            db.close()
        usage = result['usage']
        self.assertEqual(usage['status'], 'ok')
        self.assertEqual(usage['totals']['sessions'], 2)
        self.assertEqual(usage['totals']['input_tokens'], 120)
        self.assertAlmostEqual(usage['totals']['actual_cost_usd'], 0.6)
        self.assertAlmostEqual(usage['totals']['estimated_cost_usd'], 0.8)
        self.assertEqual([(row['project'], row['sessions']) for row in usage['projects']], [('demo-project', 2)])
        models = {row['model']: row for row in usage['models']}
        self.assertEqual(models['first']['input_tokens'], 70)
        self.assertEqual(models['second']['input_tokens'], 40)
        self.assertIsNone(models['second']['actual_cost_usd'])
        self.assertEqual(usage['sessions'][0]['models'], ['first', 'second'])
        self.assertNotIn('private-', json.dumps(result))

    def test_usage_matches_windows_project_paths_case_insensitively(self):
        from myplace.telemetry import collect_agents

        with TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.db'
            projects = Path(tmp) / 'projects.db'
            with sqlite3.connect(state) as db:
                db.execute('CREATE TABLE sessions (id TEXT, model TEXT, started_at REAL, input_tokens INTEGER, cwd TEXT)')
                db.execute('INSERT INTO sessions VALUES (?, ?, ?, ?, ?)',
                           ('sample-id', 'sample-model', 1000, 5, r'C:\PRIVATE-FOLDER\Example\Subfolder'))
            db.close()
            with sqlite3.connect(projects) as db:
                db.execute('CREATE TABLE projects (id TEXT, slug TEXT, primary_path TEXT)')
                db.execute('INSERT INTO projects VALUES (?, ?, ?)', ('p_sample', 'sample', 'c:/private-folder/example'))
            db.close()
            usage = collect_agents({'MYPLACE_HERMES_STATE_DB': str(state),
                                    'MYPLACE_HERMES_PROJECTS_DB': str(projects)}, now=1001)['usage']
        self.assertEqual(usage['sessions'][0]['project'], 'sample')
        self.assertNotIn('private-folder', json.dumps(usage).lower())

    def test_usage_redacts_model_paths_before_grouping_without_losing_usage(self):
        from myplace.telemetry import collect_agents

        paths = (
            '/home/example/private-project/model', '//host/private-project/model',
            r'C:\Users\example\private-project\model', r'\\host\share\private-project\model',
            'C:/private-project/model', 'C:private-model', r'private-project\model',
            '../private-project/model', './private-project/model', '~/private-project/model',
            'private-project/models/model', 'private-project/model', 'openai/../model',
            'openai//model', 'openai/model/', 'private-model.gguf',
            'file:private-model', 'file:///home/example/private-project/model',
        )
        qualified = 'anthropic/claude-sonnet-4.5:thinking'
        bare = 'gpt-5.2-codex'
        with TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.db'
            with sqlite3.connect(state) as db:
                db.executescript('''
                    CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, started_at REAL,
                        input_tokens INTEGER, output_tokens INTEGER, api_call_count INTEGER);
                    CREATE TABLE session_model_usage (session_id TEXT, model TEXT, input_tokens INTEGER,
                        output_tokens INTEGER, api_call_count INTEGER);
                ''')
                db.executemany('INSERT INTO sessions VALUES (?, ?, 999999, 1, 2, 1)',
                               [(f'path-{i}', path) for i, path in enumerate(paths)] + [('bare', bare)])
                db.execute('INSERT INTO sessions VALUES (?, ?, 1000000, 20, 10, 4)', ('mixed', paths[0]))
                db.executemany('INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?)', [
                    ('mixed', paths[1], 3, 1, 1), ('mixed', paths[2], 5, 2, 1), ('mixed', qualified, 7, 4, 1),
                ])
            db.close()
            usage = collect_agents({'MYPLACE_HERMES_STATE_DB': str(state)}, now=1_000_000)['usage']

        self.assertEqual(usage['status'], 'ok')
        models = {row['model']: row for row in usage['models']}
        self.assertEqual(set(models), {bare, qualified, 'Unknown model'})
        self.assertEqual(usage['sessions'][0]['models'], ['Unknown model', qualified])
        self.assertEqual(models['Unknown model']['sessions'], len(paths) + 1)
        self.assertEqual(models['Unknown model']['input_tokens'], len(paths) + 13)
        self.assertEqual(models['Unknown model']['output_tokens'], 2 * len(paths) + 6)
        self.assertEqual(models['Unknown model']['api_call_count'], len(paths) + 3)
        self.assertEqual(models[qualified]['input_tokens'], 7)
        self.assertEqual(usage['totals']['input_tokens'], len(paths) + 21)
        self.assertEqual(usage['totals']['output_tokens'], 2 * len(paths) + 12)
        self.assertEqual(usage['totals']['api_call_count'], len(paths) + 5)
        self.assertNotIn('private-project', json.dumps(usage))

    def test_hermes_does_not_discover_or_create_unconfigured_database(self):
        from myplace.telemetry import collect_agents

        with TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'missing.db'
            self.assertEqual(collect_agents({'HERMES_HOME': tmp})['usage']['status'], 'not_configured')
            result = collect_agents({'MYPLACE_HERMES_STATE_DB': str(missing)})
            self.assertEqual(result['usage']['status'], 'unavailable')
            self.assertNotIn(tmp, json.dumps(result))
            self.assertFalse(missing.exists())

    def test_explicit_header_snapshots_allowlist_values_and_mark_stale(self):
        from myplace.telemetry import collect_agents

        with TemporaryDirectory() as tmp:
            codex, claude = (Path(tmp) / name for name in ('codex.json', 'claude.json'))
            codex.write_text(json.dumps({'observed_at': 100000, 'headers': {
                'X-Codex-Primary-Used-Percent': '40.5', 'x-codex-primary-window-minutes': '300',
                'x-codex-primary-reset-at': '101000', 'authorization': 'fixture-not-a-credential'}}))
            claude.write_text(json.dumps({'observed_at': 1000, 'headers': {
                'anthropic-ratelimit-unified-5h-utilization': '0.61',
                'anthropic-ratelimit-unified-5h-reset': '1200',
                'anthropic-ratelimit-unified-7d-utilization': 'NaN'}}))
            result = collect_agents({'MYPLACE_CODEX_HEADERS_FILE': str(codex),
                                     'MYPLACE_ANTHROPIC_HEADERS_FILE': str(claude)}, now=100010)
            self.assertEqual(result['allowances']['codex']['windows'], [
                {'name': 'Primary', 'used_percent': 40.5, 'window_minutes': 300, 'resets_at': 101000,
                 'stale': False}])
            self.assertEqual(len(result['allowances']['anthropic']['windows']), 1)
            self.assertTrue(result['allowances']['anthropic']['windows'][0]['stale'])
            self.assertNotIn('fixture-not-a-credential', json.dumps(result))
            self.assertNotIn(tmp, json.dumps(result))
            codex.write_bytes(b' ' * 65537)
            self.assertEqual(collect_agents({'MYPLACE_CODEX_HEADERS_FILE': str(codex)})
                             ['allowances']['codex']['status'], 'unavailable')

    def test_openrouter_requires_explicit_opt_in_and_returns_only_credit_numbers(self):
        from myplace.telemetry import collect_agents

        env = {'MYPLACE_OPENROUTER_MANAGEMENT_KEY': 'fixture-not-a-credential'}
        with patch('myplace.telemetry.HTTPSConnection') as connect:
            self.assertEqual(collect_agents(env)['credits']['openrouter']['status'], 'not_configured')
            self.assertEqual(collect_agents({'MYPLACE_OPENROUTER_CREDITS': '1'})
                             ['credits']['openrouter']['status'], 'not_configured')
            connect.assert_not_called()
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"data":{"total_credits":40,"total_usage":12.5,"ignored":"private-value"}}'
            result = collect_agents(env | {'MYPLACE_OPENROUTER_CREDITS': '1'})
            self.assertEqual(result['credits']['openrouter'], dict(status='ok', remaining_usd=27.5,
                                                                   total_usd=40, used_usd=12.5))
            self.assertNotIn('private-value', json.dumps(result))
            self.assertNotIn('fixture-not-a-credential', json.dumps(result))
            connect.assert_called_once_with('openrouter.ai', timeout=2)
            connect.return_value.request.assert_called_once_with('GET', '/api/v1/credits', headers={
                'Authorization': 'Bearer fixture-not-a-credential', 'Accept': 'application/json'})
            response.status = 302
            self.assertEqual(collect_agents(env | {'MYPLACE_OPENROUTER_CREDITS': '1'})
                             ['credits']['openrouter']['status'], 'unavailable')
