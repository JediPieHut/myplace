"""Local Hermes discovery and read-only inventory. Never run or import Hermes."""

from dataclasses import dataclass, replace
from datetime import datetime
from itertools import islice
import json
import os
from pathlib import Path
import platform
import re
import shutil

import yaml


_IDENTITY = ('config.yaml', 'profile.yaml', 'state.db', 'SOUL.md', '.env', 'auth.json')
_NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}')
_PROFILE_LIMIT = 64
_SCAN_LIMIT = 4096
_SECTION_LIMIT = 400
_FILE_BYTES = 2 * 1024 * 1024
_MISSING = object()


@dataclass(frozen=True)
class Profile:
    name: str
    home: Path
    source: str


@dataclass(frozen=True)
class Installation:
    profiles: tuple[Profile, ...]
    active: Profile | None
    cli_available: bool
    explicit_db: bool
    root: Path | None
    pinned: bool


def _exists(path):
    try:
        return path.is_file()
    except (OSError, ValueError):
        return False


def _identity(path):
    return any(_exists(path / file) for file in _IDENTITY)


def _path(value, home):
    try:
        path = home / value[2:] if value.startswith(('~/', '~\\')) else Path(value).expanduser()
        return path.resolve()
    except (OSError, ValueError, RuntimeError):
        return None


def _children(path):
    """Bound directory enumeration and skip symlinked children."""
    with os.scandir(path) as entries:
        return sorted((entry for entry in islice(entries, _SCAN_LIMIT) if not entry.is_symlink()),
                      key=lambda entry: entry.name)


def discover(env=None, *, home=None, system=None):
    """Only inspect existence and directory entries, not any file contents."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    system = platform.system() if system is None else system
    cli = shutil.which('hermes', path=env.get('PATH', os.defpath)) is not None
    override = env.get('MYPLACE_HERMES_HOME') or env.get('HERMES_HOME')
    source = 'override' if env.get('MYPLACE_HERMES_HOME') else 'environment' if override else 'default'
    suffix = env.get('HERMES_DATA_DIR_SUFFIX', '')
    suffix = suffix if re.fullmatch(r'[A-Za-z0-9._-]{0,40}', suffix) else ''
    if system == 'Windows':
        local = env.get('LOCALAPPDATA', '').strip()
        default = (Path(local) if local else home / 'AppData' / 'Local') / ('hermes' + suffix)
    else:
        default = home / ('.hermes' + suffix)
    current = _path(override, home) if override else default
    state = env.get('MYPLACE_HERMES_STATE_DB')
    explicit = _path(state, home) if state else None
    has_state = explicit is not None and _exists(explicit)
    selected = env.get('MYPLACE_HERMES_PROFILE')
    if current is None:
        return Installation((), None, cli, has_state, None, bool(override or selected))

    nested = current.parent.name == 'profiles' and bool(_NAME.fullmatch(current.name))
    root = current.parent.parent if nested else current
    profiles = []
    if _identity(root):
        profiles.append(Profile('default', root, source))
    try:
        for entry in _children(root / 'profiles'):
            if len(profiles) >= _PROFILE_LIMIT:
                break
            if entry.name != 'default' and _NAME.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False):
                path = Path(entry.path)
                if _identity(path):
                    profiles.append(Profile(entry.name, path, source))
    except OSError:
        pass
    if nested and not any(p.home == current for p in profiles) and _identity(current):
        profiles.append(Profile(current.name, current, source))
    if selected or nested:
        name = selected or current.name
        active = next((p for p in profiles if p.name == name), None)
    else:
        active = next(iter(profiles), None)
    return Installation(tuple(profiles), active, cli, has_state, root, bool(override or selected))


def status(installation, *, enabled=False, opted_in=False):
    detected = bool(installation.profiles or installation.cli_available or installation.explicit_db)
    connected = (installation.active is not None or installation.explicit_db) and enabled and opted_in
    return dict(detected=detected, enabled=enabled, opted_in=opted_in,
                status='connected' if connected else 'detected' if detected else 'not_detected',
                profile_count=len(installation.profiles), cli_available=installation.cli_available)


def _read(path, limit):
    # Do not follow symlinked data files or read special files such as FIFOs.
    if path.is_symlink() or not path.is_file():
        return _MISSING
    with path.open('rb') as handle:
        payload = handle.read(limit + 1)
    if len(payload) > limit:
        raise ValueError('Hermes inventory input too large')
    return payload.decode('utf-8-sig')


def resolve_active(installation):
    """Check Hermes's sticky default only after opt-in and without overriding HERMES_HOME."""
    if installation.pinned or not installation.profiles or installation.root is None:
        return installation
    try:
        name = _read(installation.root / 'active_profile', 256)
        profile = next((p for p in installation.profiles if p.name == name.strip()), None) if isinstance(name, str) else None
        return replace(installation, active=profile) if profile else installation
    except (OSError, ValueError):
        return installation


def _skills(profile):
    root = profile.home / 'skills'
    if root.is_symlink():
        return []
    pending = [(root, 0)]
    names = set()
    remaining = _SCAN_LIMIT
    while pending and remaining > 0 and len(names) < _SECTION_LIMIT:
        path, depth = pending.pop()
        for entry in islice(_children(path), remaining):
            remaining -= 1
            if not _NAME.fullmatch(entry.name) or not entry.is_dir(follow_symlinks=False):
                continue
            child = Path(entry.path)
            if _exists(child / 'SKILL.md'):
                names.add(entry.name)
            elif depth < 7:
                pending.append((child, depth + 1))
    return [dict(name=name, profile=profile.name) for name in sorted(names)]


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _names(value):
    return {entry for entry in value if isinstance(entry, str) and _NAME.fullmatch(entry)} if isinstance(value, list) else set()


def _tools(profile):
    text = _read(profile.home / 'config.yaml', _FILE_BYTES)
    if text is _MISSING:
        return None
    # BaseLoader does not expand environment variables or construct custom tags,
    # timestamps, or other Python objects. This lists configured capabilities,
    # not a probe of tools or MCP servers that happen to be reachable right now.
    config = yaml.load(text, Loader=yaml.BaseLoader)
    if config is not None and not isinstance(config, dict):
        raise ValueError('Expected Hermes configuration mapping')
    config = _mapping(config)
    toolsets = _names(config.get('toolsets'))
    for saved in _mapping(config.get('platform_toolsets')).values():
        toolsets.update(_names(saved))
    toolsets -= _names(_mapping(config.get('agent')).get('disabled_toolsets'))
    toolsets.discard('no_mcp')
    mcp = {name for name, cfg in _mapping(config.get('mcp_servers')).items()
           if isinstance(name, str) and _NAME.fullmatch(name) and isinstance(cfg, dict)
           and str(cfg.get('enabled', 'true')).lower() not in ('false', 'no', 'off', '0')}
    rows = {(name, 'toolset') for name in toolsets - mcp} | {(name, 'mcp') for name in mcp}
    return [dict(name=name, profile=profile.name, kind=kind) for name, kind in sorted(rows)]


_ISO = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})?', re.ASCII)
_CRON_FIELD = re.compile(r'[\d*?,/#LWHR-]+', re.ASCII)
_MONTH_WEEK = re.compile(r'JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC|MON|TUE|WED|THU|FRI|SAT|SUN')


def _date(value):
    if isinstance(value, str) and len(value) <= 35 and _ISO.fullmatch(value):
        try:
            return datetime.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None


def _cron_expr(expr):
    if not isinstance(expr, str) or len(expr) > 128:
        return None
    fields = expr.upper().split()
    normalized = (_MONTH_WEEK.sub('1', field) if i in (3, 4) else field for i, field in enumerate(fields))
    if len(fields) in (5, 6, 7) and all(_CRON_FIELD.fullmatch(field) for field in normalized):
        return ' '.join(fields)
    return None


def _cron(profile):
    root = profile.home / 'cron'
    if root.is_symlink():
        return None
    text = _read(root / 'jobs.json', _FILE_BYTES)
    if text is _MISSING:
        return None
    jobs = _mapping(json.loads(text)).get('jobs')
    if not isinstance(jobs, list):
        raise ValueError('Expected Hermes cron job list')
    result = []
    for job in islice(jobs, _SCAN_LIMIT):
        job = _mapping(job)
        schedule = _mapping(job.get('schedule'))
        kind = schedule.get('kind')
        minutes = schedule.get('minutes')
        if kind == 'cron':
            summary = _cron_expr(schedule.get('expr'))
        elif kind == 'interval' and type(minutes) is int and 0 < minutes <= 5256000:
            summary = f'every {minutes}m'
        elif kind == 'once':
            summary = _date(schedule.get('run_at'))
        else:
            summary = None
        if summary:
            enabled = (job.get('enabled', True) is True and not job.get('paused_at')
                       and job.get('state') not in ('paused', 'completed', 'error'))
            result.append(dict(profile=profile.name, schedule=summary, enabled=enabled,
                               next_run_at=_date(job.get('next_run_at'))))
    return result


def _inventory_section(profiles, read):
    result = []
    found = failed = False
    for profile in profiles:
        try:
            rows = read(profile)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError, yaml.YAMLError):
            failed = True
            continue
        if rows is not None:
            found = True
            result.extend(rows[:_SECTION_LIMIT - len(result)])
        if len(result) >= _SECTION_LIMIT:
            break
    return dict(status='ok' if found else 'unavailable' if failed else 'not_configured', items=result)


def inventory(installation):
    profiles = installation.profiles
    return dict(agents=dict(status='ok' if profiles else 'not_configured', items=[
        dict(name=profile.name, active=profile == installation.active, source=profile.source) for profile in profiles
    ]), skills=_inventory_section(profiles, _skills), tools=_inventory_section(profiles, _tools),
        cron=_inventory_section(profiles, _cron))
