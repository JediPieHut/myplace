"""Local filesystem operations that reject links and non-regular files."""

from contextlib import ExitStack, contextmanager
from errno import ELOOP, ENOTDIR
import os
from pathlib import Path
import stat
import sys
from uuid import uuid4

if os.name == 'nt':
    from . import _windows_files as win


def local_path(path):
    path = Path(path).expanduser().absolute()
    if '..' in path.parts:
        raise ValueError('Parent traversal is not supported in local file paths')
    if os.name == 'nt':
        win.validate_path(path)
    if sys.platform == 'darwin' and len(path.parts) > 1 and path.parts[1] in {'tmp', 'var', 'etc'}:
        # macOS places these standard directories (including tempfile's usual
        # /var/folders) under /private. Use the actual path, not the alias.
        alias = Path(path.anchor) / path.parts[1]
        actual = Path(path.anchor) / 'private' / path.parts[1]
        if alias.is_symlink() and alias.readlink() in (Path('private') / alias.name, actual):
            path = actual.joinpath(*path.parts[2:])
    return path


def _regular(info, name):
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'Expected a regular file without symlinks: {name}')
    return info


class Directory:
    def __init__(self, path, fd=None):
        self.path = path
        self.fd = fd

    @contextmanager
    def child(self, name, *, create=False):
        path = self.path / name
        if create:
            try:
                if os.name == 'nt':
                    path.mkdir(mode=0o700)
                else:
                    os.mkdir(name, 0o700, dir_fd=self.fd)
            except FileExistsError:
                pass
        if os.name == 'nt':
            # Pin this directory by denying delete/rename until its children are no longer in use.
            with win.checked_handle(path, directory=True):
                yield Directory(path)
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            try:
                fd = os.open(name, flags, dir_fd=self.fd)
            except OSError as exc:
                if exc.errno in {ELOOP, ENOTDIR}:
                    raise ValueError(f'Expected a directory without symlinks: {name}') from exc
                raise
            try:
                yield Directory(path, fd)
            finally:
                os.close(fd)

    def names(self):
        return os.listdir(self.path if self.fd is None else self.fd)

    @contextmanager
    def reader(self, name, *, private=False):
        if os.name == 'nt':
            fd = win.open_reader(self.path / name)
        else:
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
            except OSError as exc:
                if exc.errno == ELOOP:
                    raise ValueError(f'Expected a regular file without symlinks: {name}') from exc
                raise
        with os.fdopen(fd, 'rb') as source:
            info = _regular(os.fstat(source.fileno()), name)
            # Windows CRT mode bits cannot express privacy; rely on native ACLs.
            if private and os.name != 'nt' and info.st_mode & 0o077:
                raise ValueError('Expected a private regular file')
            yield source

    @contextmanager
    def checked_file(self, name, *, create=False, share_delete=False):
        if os.name == 'nt':
            with win.checked_handle(self.path / name, create=create, share_delete=share_delete):
                yield None
        else:
            if create:
                try:
                    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=self.fd)
                except FileExistsError:
                    pass
                else:
                    os.close(fd)
            # Do not open and close a second descriptor on an open SQLite database:
            # closing it would drop the process's POSIX record locks on the inode.
            yield _regular(os.stat(name, dir_fd=self.fd, follow_symlinks=False), name)

    def unlink(self, name):
        try:
            if os.name == 'nt':
                (self.path / name).unlink()
            else:
                os.unlink(name, dir_fd=self.fd)
        except FileNotFoundError:
            pass

    def snapshot(self, name, content):
        try:
            with self.checked_file(name, share_delete=True):
                pass
        except FileNotFoundError:
            pass
        temporary = f'.myplace-{uuid4().hex}.tmp'
        if os.name == 'nt':
            # On Windows, close the temporary file before renaming it.
            target = (self.path / temporary).open('xb')
        else:
            fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=self.fd)
            target = os.fdopen(fd, 'wb')
        try:
            with target:
                target.write(content)
            if os.name == 'nt':
                (self.path / temporary).replace(self.path / name)
            else:
                os.replace(temporary, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        finally:
            self.unlink(temporary)


@contextmanager
def open_directory(path, *, create=False):
    path = local_path(path)
    with ExitStack() as stack:
        root = Path(path.anchor)
        if os.name == 'nt':
            # Validate the drive/share root as well as each named component.
            stack.enter_context(win.checked_handle(root, directory=True))
            directory = Directory(root)
        else:
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            directory = Directory(root, fd)
        for name in path.parts[1:]:
            directory = stack.enter_context(directory.child(name, create=create))
        yield directory


@contextmanager
def open_regular(path, *, private=False):
    path = local_path(path)
    with open_directory(path.parent) as directory, directory.reader(path.name, private=private) as source:
        yield source
