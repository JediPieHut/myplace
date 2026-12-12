"""Win32 no-follow file handles (the CRT's os.open follows reparse points)."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import msvcrt
import os
import stat

_kernel = ctypes.WinDLL('kernel32', use_last_error=True)


def _bind(name, result, *args):
    function = getattr(_kernel, name)
    function.restype = result
    function.argtypes = args
    return function


_create_file = _bind('CreateFileW', wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                     wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
_close = _bind('CloseHandle', wintypes.BOOL, wintypes.HANDLE)
_file_type = _bind('GetFileType', wintypes.DWORD, wintypes.HANDLE)
_info = _bind('GetFileInformationByHandleEx', wintypes.BOOL, wintypes.HANDLE, ctypes.c_int,
              wintypes.LPVOID, wintypes.DWORD)

_INVALID_HANDLE = ctypes.c_void_p(-1).value
_ATTRIBUTES = 0x0080  # FILE_READ_ATTRIBUTES
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_SHARE_READ_WRITE = 0x0003
_SHARE_DELETE = 0x0004
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_BACKUP_SEMANTICS = 0x02000000  # Permit opening a directory.
_OPEN_REPARSE_POINT = 0x00200000
_DISK = 1
_TAG_INFO = 9  # FileAttributeTagInfo


def _raise_last_error(path):
    error = ctypes.get_last_error()
    if error in {2, 3}:
        raise FileNotFoundError(2, 'No such file or directory', os.fspath(path), error)
    raise ctypes.WinError(error)


def validate_path(path):
    # Use the same literal names for checks and subsequent Python/SQLite calls.
    raw = os.fspath(path)
    if not path.is_absolute() or raw.startswith(('\\\\?\\', '\\\\.\\')) or any(
            ':' in part or part.endswith((' ', '.')) for part in path.parts[1:]):
        raise ValueError(f'Unsupported Windows file path: {path.name}')


def _open(path, *, directory=False, read=False, create=False, share_delete=False):
    validate_path(path)
    access = _GENERIC_READ if read else _ATTRIBUTES
    if create:
        access |= _GENERIC_WRITE
    sharing = _SHARE_READ_WRITE | (_SHARE_DELETE if share_delete else 0)
    handle = _create_file(os.fspath(path), access, sharing, None, _OPEN_ALWAYS if create else _OPEN_EXISTING,
                          _BACKUP_SEMANTICS | _OPEN_REPARSE_POINT, None)
    if handle == _INVALID_HANDLE:
        _raise_last_error(path)
    try:
        attributes = (wintypes.DWORD * 2)()
        if not _info(handle, _TAG_INFO, ctypes.byref(attributes), ctypes.sizeof(attributes)):
            _raise_last_error(path)
        if (attributes[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT or _file_type(handle) != _DISK
                or bool(attributes[0] & stat.FILE_ATTRIBUTE_DIRECTORY) != directory):
            kind = 'directory' if directory else 'regular file'
            raise ValueError(f'Expected a {kind} without reparse points: {path.name}')
        return handle
    except BaseException:
        _close(handle)
        raise


@contextmanager
def checked_handle(path, **kwargs):
    handle = _open(path, **kwargs)
    try:
        yield
    finally:
        _close(handle)


def open_reader(path):
    handle = _open(path, read=True, share_delete=True)
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        _close(handle)
        raise
