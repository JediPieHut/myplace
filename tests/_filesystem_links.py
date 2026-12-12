"""Create filesystem links without requiring Windows Developer Mode for junctions."""

import os
import subprocess


def directory_link(link, target):
    if os.name == 'nt':
        env = os.environ | {'MYPLACE_TEST_LINK': str(link), 'MYPLACE_TEST_TARGET': str(target)}
        subprocess.run('cmd.exe /d /c mklink /J "%MYPLACE_TEST_LINK%" "%MYPLACE_TEST_TARGET%"',
                       env=env, check=True, capture_output=True, timeout=10)
    else:
        link.symlink_to(target, target_is_directory=True)


def file_link(case, link, target):
    try:
        link.symlink_to(target)
    except OSError as exc:
        if os.name != 'nt' or exc.winerror != 1314:
            raise
        case.skipTest('Creating file symlinks requires Windows Developer Mode or elevation')
