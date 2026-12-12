"""Read-only host and opt-in agent telemetry for the MyPlace router."""

from collections import defaultdict
from contextlib import closing, contextmanager
import hashlib
from http.client import HTTPException as HTTPClientError, HTTPSConnection
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import platform
import posixpath
import re
import shutil
import sqlite3
import subprocess
import time

from fastapi import APIRouter, HTTPException, Query, Response
import psutil

from . import hermes_bridge
from .registry import disk_catalog
from .store import installed


def _fields(value, *names):
    return {name: getattr(value, name) for name in names}


_HERMES_EXES = {'hermes', 'hermes-agent', 'hermes agent', 'hermes desktop', 'hermes-desktop'}
_PYTHON_EXE = re.compile(r'(?:pythonw?|pypy)(?:[0-9]+(?:\.[0-9]+)*)?')


def _is_hermes_process(process, name):
    executable = (name or '').lower().removesuffix('.exe')
    if executable in _HERMES_EXES or executable.startswith(('hermes helper (', 'hermes agent helper (')):
        return True
    if not _PYTHON_EXE.fullmatch(executable):
        return False
    try:
        # Launcher positions only, for Python wrappers whose executable name is
        # otherwise indistinguishable. Never emit argv or inspect the process env.
        launch = process.cmdline()[1:3]
    except (psutil.Error, OSError):
        return False
    if launch[:1] == ['-m']:
        return len(launch) == 2 and launch[1] in ('hermes_cli', 'hermes_cli.main')
    if not launch:
        return False
    script = launch[0].replace('\\', '/').lower()
    return (ntpath.basename(script) in ('hermes', 'hermes-script.py')
            or script.endswith(('/hermes-agent/hermes_cli/main.py', '/hermes-agent/gateway/run.py')))


def _processes():
    rows = {}
    for process in psutil.process_iter():
        try:
            with process.oneshot():
                cpu = process.cpu_times()
                rss = process.memory_info().rss
                started = process.create_time()
                try:
                    name = ntpath.basename(process.exe()) or None
                except psutil.AccessDenied:
                    name = None
                # Packaged Python launchers may use -I -c and set their own process title.
                try:
                    title = process.name()
                    if isinstance(title, str) and title.lower().removesuffix('.exe') in _HERMES_EXES:
                        name = title
                except (psutil.AccessDenied, OSError):
                    pass
                rows[process.pid] = (started, cpu.user + cpu.system, rss, name, _is_hermes_process(process, name))
        except (psutil.Error, OSError):
            continue
    return rows


def _services(system, user=False):
    if system != 'Linux':
        return {'status': 'unavailable', 'units': []}
    service_manager = shutil.which('systemctl', path='/usr/bin:/bin')
    if service_manager is None:
        return {'status': 'unavailable', 'units': []}
    scope = '--user' if user else '--system'
    try:
        result = subprocess.run(
            [service_manager, scope, 'list-units', '--type=service', '--all', '--output=json', '--no-pager'],
            timeout=1.5, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={'LANG': 'C', 'XDG_RUNTIME_DIR': f'/run/user/{os.getuid()}'},
        )
        rows = json.loads(result.stdout)
        if not isinstance(rows, list):
            raise ValueError('Not a unit list')
    except (OSError, ValueError, subprocess.SubprocessError):
        return {'status': 'unavailable', 'units': []}
    units = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get('unit')
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_.:@\\\\-]{1,255}\.service', name):
            continue
        if '@' in name:
            # systemd template instances can encode usernames, paths or arbitrary text.
            name = name.split('@', 1)[0] + '@….service'
        states = {field: value if isinstance(value, str) and re.fullmatch(r'[a-z-]{1,32}', value) else 'unknown'
                  for field in ('load', 'active', 'sub') for value in (row.get(field),)}
        units.append(dict(name=name, **states))
    units.sort(key=lambda unit: (unit['active'] != 'failed', unit['active'] != 'active', unit['name']))
    return {'status': 'ok', 'units': units[:200], 'count': len(units)}


_REMOTE_DISKS = {'nfs', 'nfs4', 'cifs', 'smb3', 'ceph', '9p', 'fuse.sshfs', 'glusterfs', 'afs', 'davfs'}


def _network_counters():
    try:
        return psutil.net_io_counters(pernic=True, nowrap=False) or {}
    except (OSError, RuntimeError):
        return {}


def _load_average():
    getloadavg = getattr(os, 'getloadavg', None)
    try:
        return list(getloadavg()) if getloadavg is not None else None
    except OSError:
        return None


def _sample_rows(previous_processes, process_start):
    current_processes = _processes()
    process_elapsed = max(time.monotonic() - process_start, 0.001)
    processes = []
    for pid, (born, cpu_seconds, rss, name, is_hermes) in current_processes.items():
        previous = previous_processes.get(pid)
        percent = None
        if previous and previous[0] == born and cpu_seconds >= previous[1]:
            percent = round(100 * (cpu_seconds - previous[1]) / process_elapsed, 1)
        processes.append(dict(pid=pid, name=name, cpu_percent=percent, rss_bytes=rss, is_hermes=is_hermes))
    return processes


def _hermes_inventory():
    previous = _processes()
    started = time.monotonic()
    time.sleep(0.1)
    items = [row for row in _sample_rows(previous, started) if row['is_hermes']]
    return {'status': 'ok', 'count': len(items), 'items': items[:64]}


def collect_system(state_path):
    """Sample host metrics without exposing launch arguments, environment or logs."""
    system = platform.system()
    previous_processes = _processes()
    process_start = time.monotonic()
    previous_net = _network_counters()
    net_start = time.monotonic()
    cpu = psutil.cpu_percent(interval=0.15)
    net = _network_counters()
    net_elapsed = max(time.monotonic() - net_start, 0.001)
    processes = _sample_rows(previous_processes, process_start)
    def cpu_order(row):
        value = row['cpu_percent']
        return (1 if value is None else -value, row['pid'])

    by_cpu = sorted(processes, key=cpu_order)
    by_memory = sorted(processes, key=lambda row: (-row['rss_bytes'], row['pid']))
    network = []
    for name, counters in sorted(net.items()):
        row = dict(interface=name, receive_bytes=counters.bytes_recv, transmit_bytes=counters.bytes_sent)
        for direction, field in (('receive', 'bytes_recv'), ('transmit', 'bytes_sent')):
            delta = getattr(counters, field) - getattr(previous_net[name], field) if name in previous_net else -1
            row[direction + '_bytes_per_second'] = round(delta / net_elapsed) if delta >= 0 else None
        network.append(row)

    def disk_usage(path):
        try:
            return _fields(psutil.disk_usage(str(path)), 'total', 'used', 'free', 'percent')
        except OSError:
            return None

    try:
        partitions = psutil.disk_partitions(all=False)
    except OSError:
        partitions = []
    mounts = {part.mountpoint: (part.fstype, 'remote' in getattr(part, 'opts', '').lower().split(','))
              for part in partitions}
    # Overlay-root containers can omit /. Windows instead uses the app's drive.
    root = PureWindowsPath(state_path).anchor if system == 'Windows' else '/'
    if root:
        mounts.setdefault(root, (None, False))
    disks = [dict(mount=path, filesystem=fstype, usage=None if remote or path.startswith('\\\\')
                  or (fstype or '').lower() in _REMOTE_DISKS else disk_usage(path))
             for path, (fstype, remote) in sorted(mounts.items())]
    memory = psutil.virtual_memory()
    return {
        'cpu': {'percent': cpu, 'count': psutil.cpu_count()},
        'memory': _fields(memory, 'total', 'available', 'percent') | {'used': memory.total - memory.available},
        'disk': disk_usage(state_path),  # Compatibility with the original /api/system.
        'disks': disks, 'network': network, 'load': _load_average(),
        'uptime_seconds': max(0, int(time.time() - psutil.boot_time())),
        'platform': system,
        'processes': {'by_cpu': by_cpu[:12], 'by_memory': by_memory[:12],
                      'hermes': [row for row in by_cpu if row['is_hermes']][:24]},
        'services': {'system': _services(system), 'user': _services(system, user=True)},
        'sampled_at': int(time.time()),
    }


_TOKEN_FIELDS = ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens', 'reasoning_tokens')
_COST_FIELDS = ('actual_cost_usd', 'estimated_cost_usd')
_USAGE_FIELDS = (*_TOKEN_FIELDS, 'api_call_count', *_COST_FIELDS)
_SESSION_LIMIT = 1000
# A two-component relative path also looks like a qualified model ID. Only
# recognize slash-qualified IDs in known model namespaces, not arbitrary folders.
_MODEL_NAMESPACES = frozenset({
    'ai21', 'alibaba', 'amazon', 'anthropic', 'arcee-ai', 'baidu', 'bytedance', 'cohere',
    'deepseek', 'google', 'ibm-granite', 'liquid', 'meta-llama', 'microsoft', 'minimax',
    'mistralai', 'moonshotai', 'nousresearch', 'nvidia', 'openai', 'openai-codex',
    'openrouter', 'perplexity', 'qwen', 'stepfun', 'tencent', 'x-ai', 'xiaomi', 'z-ai',
})
_MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]*(?:[:@][A-Za-z0-9][A-Za-z0-9._+-]*)?')
_MODEL_FILE_EXTENSIONS = (
    '.bin', '.ckpt', '.gguf', '.mlmodel', '.onnx', '.pt', '.pth', '.safetensors', '.tflite',
)


@contextmanager
def _read_db(location):
    path = Path(location).expanduser().absolute()
    if not path.is_file():
        raise OSError('Not a regular telemetry database')
    uri = path.as_uri()
    if uri.startswith('file://') and not uri.startswith('file:///'):
        uri = 'file:////' + uri[len('file://'):]
    with closing(sqlite3.connect(uri + '?mode=ro', uri=True, timeout=0.25)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema = OFF')
        db.execute('PRAGMA query_only = ON')
        deadline = time.monotonic() + 2
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
        db.execute('BEGIN')  # Both usage queries see the same SQLite snapshot.
        yield db


def _columns(db, table):
    # All callers supply compile-time table and column names.
    return {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}


def _projection(columns, names):
    return ', '.join(name if name in columns else f'NULL AS {name}' for name in names)


def _tag(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:12]


def _model(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 120:
        return 'Unknown model'
    namespace, separator, label = value.rpartition('/')
    if separator and namespace.lower() not in _MODEL_NAMESPACES:
        return 'Unknown model'
    if (not _MODEL_ID.fullmatch(label) or label.lower().endswith(_MODEL_FILE_EXTENSIONS)
            or re.match(r'(?:[a-z]|file|https?|smb|ftp|ssh):', label, re.IGNORECASE)):
        return 'Unknown model'
    return value


def _absolute_path(value):
    # Hermes databases can have been moved between hosts. Normalize by saved
    # path syntax, not the OS MyPlace happens to be running on.
    if not isinstance(value, str):
        return None
    if ntpath.splitdrive(value)[0] and ntpath.isabs(value):
        return ntpath.normcase(ntpath.normpath(value)), '\\'
    if value.startswith('/'):
        return posixpath.normpath(value), '/'
    return None


def _project_index(location):
    if not location:
        return {}, [], 'not_configured'
    try:
        with _read_db(location) as db:
            columns = _columns(db, 'projects')
            if not {'id', 'slug'} <= columns:
                raise sqlite3.DatabaseError('Unsupported project database')
            fields = _projection(columns, ('id', 'slug', 'primary_path', 'archived'))
            projects = list(db.execute(f'SELECT {fields} FROM projects LIMIT 5001'))
            folders = []
            if {'project_id', 'path'} <= _columns(db, 'project_folders'):
                folders = list(db.execute('SELECT project_id, path FROM project_folders LIMIT 10001'))
            if len(projects) > 5000 or len(folders) > 10000:
                raise sqlite3.DatabaseError('Project index too large')
    except (OSError, sqlite3.Error, ValueError, UnicodeError, RuntimeError):
        return {}, [], 'unavailable'
    names = {p['id']: p['slug'] for p in projects if isinstance(p['slug'], str)
             and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', p['slug'])}
    active = {p['id'] for p in projects if not p['archived']}
    paths = [(p['id'], p['primary_path']) for p in projects]
    paths.extend((item['project_id'], item['path']) for item in folders)
    normalized = [(path, separator, key) for key, raw in paths if key in active and key in names
                  for parsed in (_absolute_path(raw),) if parsed for path, separator in (parsed,)]
    normalized.sort(key=lambda entry: (-len(entry[0]), entry[0], names[entry[2]]))
    return names, normalized, 'ok'


def _project(row, names, roots):
    project, cwd, repo = row['project_id'], row['cwd'], row['git_repo_root']
    if isinstance(project, str) and project:
        return names.get(project) or f'Project {_tag(project)}'
    current = _absolute_path(cwd)
    if current is not None:
        cwd, separator = current
        for path, root_sep, key in roots:
            if separator == root_sep and (cwd == path or cwd.startswith(path.rstrip(separator) + separator)):
                return names[key]
    normalized_repo = _absolute_path(repo)
    if normalized_repo is not None:
        return f'Repo {_tag(normalized_repo[0])}'
    return 'Unassigned'


def _cost(value):
    return float(value) if type(value) in (float, int) and 0 <= value <= 1e12 else None


def _stats(row, *, model_usage=False):
    result = {key: value if type(value) is int and value >= 0 else 0
              for key in (*_TOKEN_FIELDS, 'api_call_count') for value in (row[key],)}
    actual = _cost(row['actual_cost_usd'])
    estimate = _cost(row['estimated_cost_usd'])
    status = row['cost_status']
    # Only the actual-cost column is authoritative. Hermes can update status
    # independently of the accumulating estimate, so don't reclassify estimates.
    if model_usage and actual == 0 and status not in ('actual', 'final'):
        actual = None
    return result | dict(actual_cost_usd=actual, estimated_cost_usd=estimate)


def _empty_stats():
    return dict.fromkeys((*_TOKEN_FIELDS, 'api_call_count'), 0) | dict.fromkeys(_COST_FIELDS)


def _add(target, stats):
    for key in _USAGE_FIELDS:
        value = stats[key]
        if value is not None:
            target[key] = (target[key] or 0) + value


def _model_rows(db, sessions):
    columns = _columns(db, 'session_model_usage')
    if not {'session_id', 'model'} <= columns:
        return {}
    fields = _projection(columns, ('session_id', 'model', *_USAGE_FIELDS, 'cost_status'))
    rows = defaultdict(list)
    ids = [row['id'] for row in sessions]
    count = 0
    for start in range(0, len(ids), 200):
        subset = ids[start:start + 200]
        marks = ','.join('?' for _ in subset)
        for row in db.execute(f'SELECT {fields} FROM session_model_usage WHERE session_id IN ({marks})', subset):
            rows[row['session_id']].append(row)
            count += 1
            if count > 20000:
                raise sqlite3.DatabaseError('Too many usage rows')
    return rows


def _read_usage(location, projects, now, days):
    since = now - days * 86400
    names, roots, project_status = _project_index(projects)
    with _read_db(location) as db:
        columns = _columns(db, 'sessions')
        if not {'id', 'started_at'} <= columns or not {'input_tokens', 'output_tokens'} & columns:
            raise sqlite3.DatabaseError('Unsupported session database')
        fields = _projection(columns, ('id', 'model', 'project_id', 'cwd', 'git_repo_root',
                                       'started_at', *_USAGE_FIELDS, 'cost_status'))
        where = 'started_at BETWEEN ? AND ?'
        if 'hidden' in columns:
            where += ' AND COALESCE(hidden, 0) = 0'
        sessions = list(db.execute(f'SELECT {fields} FROM sessions WHERE {where} '
                                   'ORDER BY started_at DESC, id LIMIT ?', (since, now, _SESSION_LIMIT + 1)))
        truncated = len(sessions) > _SESSION_LIMIT
        sessions = sessions[:_SESSION_LIMIT]
        rows = _model_rows(db, sessions)

    projects = defaultdict(_empty_stats)
    models = defaultdict(_empty_stats)
    totals = _empty_stats()
    output = []
    for session in sessions:
        if not isinstance(session['id'], str) or not session['id']:
            continue
        session_model = _model(session['model'])
        project = _project(session, names, roots)
        grouped = defaultdict(_empty_stats)
        reported = _stats(session)
        if session['id'] not in rows:
            grouped[session_model] = reported
        else:
            tracked = _empty_stats()
            for row in rows[session['id']]:
                delta = _stats(row, model_usage=True)
                _add(grouped[_model(row['model'])], delta)
                _add(tracked, delta)
            # Hermes can have session totals predating per-model rows. Attribute only the excess.
            residual = {key: None if reported[key] is None else max(0, reported[key] - (tracked[key] or 0))
                        for key in _USAGE_FIELDS}
            for key in _COST_FIELDS:
                value = residual[key]
                if not value and tracked[key] is not None:
                    residual[key] = None
                elif value is not None:
                    residual[key] = round(value, 10)
            if any(residual.values()) or any(residual[key] == 0 for key in _COST_FIELDS):
                _add(grouped[session_model], residual)
        session_stats = _empty_stats()
        for model, stats in grouped.items():
            _add(models[model], stats)
            models[model]['sessions'] = models[model].get('sessions', 0) + 1
            _add(session_stats, stats)
        _add(projects[project], session_stats)
        projects[project]['sessions'] = projects[project].get('sessions', 0) + 1
        _add(totals, session_stats)
        output.append(dict(session=_tag(session['id']), project=project, models=sorted(grouped),
                           started_at=session['started_at'], **session_stats))

    def groups(key, values):
        return sorted((dict(row, **{key: label}) for label, row in values.items()),
                      key=lambda row: (-row['input_tokens'] - row['output_tokens'], row[key]))

    return dict(status='ok', days=days, truncated=truncated, project_index=project_status,
                totals=dict(totals, sessions=len(output)), projects=groups('project', projects),
                models=groups('model', models), sessions=output)


_HEADER_WINDOWS = {
    'codex': (('Primary', 'x-codex-primary-', 'used-percent', 'reset-at', None),
              ('Secondary', 'x-codex-secondary-', 'used-percent', 'reset-at', None)),
    'anthropic': (('5 hours', 'anthropic-ratelimit-unified-5h-', 'utilization', 'reset', 300),
                  ('7 days', 'anthropic-ratelimit-unified-7d-', 'utilization', 'reset', 10080)),
}
_SOURCE_BYTES = 65536


def _header_number(value, maximum):
    if type(value) not in (int, float, str):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if 0 <= number <= maximum else None


def _timestamp(value):
    number = _header_number(value, 253402300799)
    return int(number) if number is not None else None


def _bounded_object(payload):
    if len(payload) > _SOURCE_BYTES:
        raise ValueError('Telemetry input too large')
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError('Expected an object')
    return data


def _allowances(location, provider, now):
    if not location:
        return {'status': 'not_configured', 'windows': []}
    try:
        path = Path(location).expanduser()
        if not path.is_file():
            raise OSError('Not a regular telemetry snapshot')
        with path.open('rb') as handle:
            data = _bounded_object(handle.read(_SOURCE_BYTES + 1))
        observed_at = _timestamp(data.get('observed_at'))
        if observed_at is None or observed_at > now + 60 or not isinstance(data.get('headers'), dict):
            raise ValueError('Invalid header snapshot')
        headers = {key.lower(): value for key, value in data['headers'].items()}
    except (OSError, ValueError, UnicodeError, RecursionError, RuntimeError):
        return {'status': 'unavailable', 'windows': []}
    windows = []
    for name, prefix, used, reset, duration in _HEADER_WINDOWS[provider]:
        factor = 100 if provider == 'anthropic' else 1
        percent = _header_number(headers.get(prefix + used), 100 / factor)
        if percent is None:
            continue
        resets_at = _timestamp(headers.get(prefix + reset))
        if duration is None:
            length = _header_number(headers.get(prefix + 'window-minutes'), 525600)
            duration = int(length) if length and length >= 1 else None
        stale = now - observed_at > 1800 or (resets_at is not None and resets_at <= now)
        windows.append(dict(name=name, used_percent=round(percent * factor, 2), window_minutes=duration,
                            resets_at=resets_at, stale=stale))
    return dict(status='ok' if windows else 'unavailable', observed_at=observed_at, windows=windows)


def _openrouter_credits(env):
    key = env.get('MYPLACE_OPENROUTER_MANAGEMENT_KEY')
    if env.get('MYPLACE_OPENROUTER_CREDITS') != '1' or not key:
        return {'status': 'not_configured'}
    if not re.fullmatch(r'[!-~]{1,512}', key):
        return {'status': 'unavailable'}
    try:
        # A fixed HTTPS origin. http.client does not follow redirects or use proxy env vars.
        with closing(HTTPSConnection('openrouter.ai', timeout=2)) as conn:
            conn.request('GET', '/api/v1/credits', headers={'Authorization': 'Bearer ' + key, 'Accept': 'application/json'})
            response = conn.getresponse()
            if response.status != 200:
                return {'status': 'unavailable'}
            data = _bounded_object(response.read(_SOURCE_BYTES + 1)).get('data')
        total = _cost(data.get('total_credits')) if isinstance(data, dict) else None
        used = _cost(data.get('total_usage')) if isinstance(data, dict) else None
        if total is not None and used is not None:
            return dict(status='ok', remaining_usd=round(total - used, 8), total_usd=total, used_usd=used)
    except (OSError, HTTPClientError, ValueError, UnicodeError, RecursionError):
        pass
    return {'status': 'unavailable'}


def collect_agents(env=None, *, now=None, days=30):
    """Read only explicitly configured sources. Return status, not paths or error text."""
    env = os.environ if env is None else env
    now = time.time() if now is None else now
    location = env.get('MYPLACE_HERMES_STATE_DB')
    usage = {'status': 'not_configured', 'days': days}
    if location:
        try:
            usage = _read_usage(location, env.get('MYPLACE_HERMES_PROJECTS_DB'), now, days)
        except (OSError, sqlite3.Error, ValueError, UnicodeError, RuntimeError):
            usage = {'status': 'unavailable', 'days': days}
    return {
        'usage': usage, 'sampled_at': int(now),
        'allowances': {provider: _allowances(env.get(name), provider, now) for provider, name in (
            ('codex', 'MYPLACE_CODEX_HEADERS_FILE'), ('anthropic', 'MYPLACE_ANTHROPIC_HEADERS_FILE'))},
        'credits': {'openrouter': _openrouter_credits(env)},
    }


def _hermes_usage_sources(env, installation):
    source = dict(env)
    profile = installation.active
    if not source.get('MYPLACE_HERMES_STATE_DB') and profile is not None:
        state = profile.home / 'state.db'
        if state.is_file() and not state.is_symlink():
            source['MYPLACE_HERMES_STATE_DB'] = str(state)
            projects = profile.home / 'projects.db'
            if not source.get('MYPLACE_HERMES_PROJECTS_DB') and projects.is_file() and not projects.is_symlink():
                source['MYPLACE_HERMES_PROJECTS_DB'] = str(projects)
    return source


def create_router(store, plugin_dir, *, metrics=collect_system, agents=collect_agents, env=None):
    """Use the app's installation snapshots, not the catalogue, to grant access."""
    router = APIRouter(prefix='/api')
    env = os.environ if env is None else env

    def require_tab(key):
        with store.session() as db:
            manifest, enabled = installed(db, key)
        available = manifest or disk_catalog(plugin_dir).get(key)
        if not available or available['kind'] != key:
            raise HTTPException(404, 'Unknown tab')
        if not manifest or not enabled:
            raise HTTPException(409, f'Install and enable {key.title()} to access telemetry')

    def opted_in():
        # Older stores and incomplete setups default closed. Only literal true
        # may grant access; selecting the tab is not consent to read Hermes.
        consent = getattr(store, 'hermes_opted_in', None)
        return callable(consent) and store.setup_completed() is True and consent() is True

    def require_hermes():
        require_tab('agents')
        if not opted_in():
            raise HTTPException(409, 'Opt in to local Hermes telemetry in MyPlace setup',
                                headers={'Cache-Control': 'no-store'})

    @router.get('/system')
    def system(response: Response):
        require_tab('system')
        response.headers['Cache-Control'] = 'no-store'
        return metrics(store.path)

    @router.get('/hermes/status')
    def hermes_status(response: Response):
        with store.session() as db:
            manifest, enabled = installed(db, 'agents')
        enabled = bool(enabled and manifest and manifest['kind'] == 'agents')
        response.headers['Cache-Control'] = 'no-store'
        return hermes_bridge.status(hermes_bridge.discover(env), enabled=enabled, opted_in=opted_in())

    @router.get('/hermes/overview')
    def hermes_overview(response: Response, days: int = Query(default=30, ge=1, le=90)):
        require_hermes()
        response.headers['Cache-Control'] = 'no-store'
        found = hermes_bridge.resolve_active(hermes_bridge.discover(env))
        return (hermes_bridge.status(found, enabled=True, opted_in=True) | hermes_bridge.inventory(found) | {"processes": _hermes_inventory()}
                | agents(_hermes_usage_sources(env, found), days=days))

    @router.get('/agents/balances')
    def balances(response: Response):
        require_hermes()
        response.headers['Cache-Control'] = 'no-store'
        # Never read the session database for a header refresh.
        source = dict(env)
        source.pop('MYPLACE_HERMES_STATE_DB', None)
        result = collect_agents(source)
        return {key: result[key] for key in ('allowances', 'credits', 'sampled_at')}

    @router.get('/agents')
    def agent_usage(response: Response, days: int = Query(default=30, ge=1, le=90)):
        require_hermes()
        response.headers['Cache-Control'] = 'no-store'
        found = hermes_bridge.resolve_active(hermes_bridge.discover(env))
        return agents(_hermes_usage_sources(env, found), days=days)

    return router
