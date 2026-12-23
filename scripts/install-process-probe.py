#!/usr/bin/python3 -I
"""Provision an optional root-owned read-only probe; invoke explicitly as root."""
import argparse
import inspect
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import tempfile


def install(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    for parent in (path.parent, *path.parent.parents):
        info = parent.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            raise RuntimeError('Installation ancestors must be protected by root')
    if path.is_symlink():
        raise RuntimeError('Refuse symlink installation path')
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), mode)
            os.fchown(stream.fileno(), 0, 0)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


PROBE = Path('/usr/local/libexec/chromiumQ-process-probe')
REPLACE = Path('/usr/local/libexec/chromiumQ-replace-probe')


def rules(user):
    return ''.join(f'{user} ALL=(root) NOPASSWD: {command} ""\n'
                   for command in (PROBE, REPLACE))


def replacement_helper(data):
    # Freeze the approved payload and destination at provisioning time.
    return (f"""#!/usr/bin/python3 -I
import os
from pathlib import Path
import stat
import sys
import tempfile

APPROVED = {data!r}

{inspect.getsource(install)}

if __name__ == '__main__':
    if len(sys.argv) != 1 or os.geteuid() != 0:
        raise SystemExit('Requires root and no arguments')
    install(Path('{PROBE}'), APPROVED, 0o755)
""").encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user', required=True)
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit('Run this installer explicitly as root')
    account = pwd.getpwnam(args.user)
    if account.pw_uid == 0 or not args.user.replace('_', '').replace('-', '').isalnum():
        raise SystemExit('Require a named non-root account')
    home = Path(account.pw_dir)
    config = {'uid': account.pw_uid, 'roots': [
        str(home / '.local/state/chromiumQ/automation/builds'),
        str(home / '.local/share/chromiumQ'),
        str(home / '.local/state/chromium-stealthcdp/automation/builds'),
        str(home / '.local/share/chromium-stealthcdp')]}
    probe = PROBE
    config_path = Path('/etc/chromiumQ/process-census.json')
    rule = rules(args.user)
    # Validate the exact no-arguments rule before installing privilege policy.
    with tempfile.NamedTemporaryFile(mode='w') as stream:
        stream.write(rule)
        stream.flush()
        subprocess.run(['/usr/sbin/visudo', '-cf', stream.name], check=True)
    install(config_path, (json.dumps(config, indent=2) + '\n').encode(), 0o644)
    data = Path(__file__).with_name('automation_process_probe.py').read_bytes()
    install(REPLACE, replacement_helper(data), 0o755)
    install(probe, data, 0o755)
    install(Path('/etc/sudoers.d/chromiumQ-process-probe'), rule.encode(), 0o440)
    print(json.dumps({'probe': str(probe), 'config': str(config_path), 'uid': account.pw_uid}))


if __name__ == '__main__':
    main()
