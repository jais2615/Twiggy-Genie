"""Prepare a writable subdirectory on a fresh volume, then drop privileges."""
import os
import pwd
from pathlib import Path

if os.geteuid() == 0:
    account = pwd.getpwnam("nobody")
    state = Path("/store/state")
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.is_symlink():
        raise RuntimeError("Refusing symlinked state directory")
    os.chown(state, account.pw_uid, account.pw_gid)
    # libpq looks for optional TLS client files under HOME after setuid.
    os.environ["HOME"] = str(state)
    os.setgroups([])
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)

os.execvp("sh", ["sh", "run"])
