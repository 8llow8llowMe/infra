"""Refresh and select an immutable local ClamAV database snapshot on Linux."""

import argparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import fcntl
import filecmp
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

IMAGE = "docker.io/clamav/clamav@sha256:46eb6eaa5c37f92e472b9347090a5bb09f6d2ed57a0fce36af0843ddea98eddd"
FAMILIES = ("daily", "main", "bytecode")


def directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or path.stat().st_mode & 0o077:
        raise ValueError(f"Expected a private directory: {path}")
    return path


def mount(source, target, readonly):
    if "," in str(source):
        raise ValueError("Mount paths cannot contain a comma")
    return f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")


def run(database, *args, update=False, writable=False, timeout=45, capture=False):
    docker = [
        "docker", "run", "--rm", "--pull", "never", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
        "--network", "bridge" if update else "none", "--cpus", "1",
        "--memory", "3072m", "--memory-swap", "3072m", "--pids-limit", "64",
        "--user", f"{os.getuid()}:{os.getgid()}",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777",
        "--mount", mount(database, "/db", readonly=not writable),
    ]
    if update:
        config = Path(__file__).resolve().with_name("freshclam.conf")
        docker.extend(("--mount", mount(config, "/run/freshclam.conf", readonly=True)))
    return subprocess.run(
        [*docker, "--entrypoint", "/bin/sh", IMAGE, "-c",
         'seconds=$1; shift; exec timeout -k 5 "$seconds" "$@"', "sh", str(timeout), *args],
        check=True, text=True, capture_output=capture, stdin=subprocess.DEVNULL,
    ).stdout


def database_files(path):
    databases = []
    for family in FAMILIES:
        files = [candidate for candidate in (path / f"{family}.cvd", path / f"{family}.cld")
                 if candidate.exists() or candidate.is_symlink()]
        if len(files) != 1 or not stat.S_ISREG(files[0].lstat().st_mode) or not files[0].stat().st_size:
            raise ValueError(f"Expected exactly one nonempty regular {family} database")
        databases.append(files[0])
    return databases


def inspect(path, max_age):
    daily = database_files(path)[0]
    info = run(path, "sigtool", "--info", f"/db/{daily.name}", capture=True)
    headers = dict(line.split(": ", 1) for line in info.splitlines() if ": " in line)
    built = parsedate_to_datetime(headers["Build time"])
    age = (datetime.now(timezone.utc) - built).total_seconds()
    if not 0 <= age <= max_age * 3600:
        raise ValueError(f"Daily database outside freshness window: {age / 3600:.1f}h, maximum {max_age}h")
    return {"path": str(path), "daily_version": int(headers["Version"]), "age_hours": round(age / 3600, 2)}


def current_snapshot(root):
    current = root / "current"
    if not current.is_symlink():
        raise ValueError("Missing current snapshot link")
    path = current.resolve(strict=True)
    if path.parent != root / "snapshots" or not path.is_dir():
        raise ValueError("Current link does not point to a snapshot")
    return path


def refresh(root, max_age):
    cache = directory(root / "updater")
    snapshots = directory(root / "snapshots")
    current = root / "current"
    with (root / ".refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = current_snapshot(root) if current.exists() or current.is_symlink() else None
        if not any(cache.iterdir()):
            run(cache, "/bin/sh", "-ec",
                'for name in daily main bytecode; do cp "/var/lib/clamav/$name.cvd" /db/; done',
                writable=True)
        run(cache, "freshclam", "--config-file=/run/freshclam.conf", "--stdout",
            update=True, writable=True, timeout=300)
        candidate = Path(tempfile.mkdtemp(prefix="db-", dir=snapshots))
        temporary_link = root / f".{candidate.name}.link"
        published = False
        try:
            for source in database_files(cache):
                shutil.copyfile(source, candidate / source.name)
            metadata = inspect(candidate, max_age)
            if previous:
                try:
                    old_files = database_files(previous)
                except (OSError, ValueError):
                    old_files = []
                if old_files and all(old.name == new.name and filecmp.cmp(old, new, shallow=False)
                                     for old, new in zip(old_files, database_files(candidate), strict=True)):
                    metadata["path"] = str(previous)
                    return metadata
            run(candidate, "/bin/sh", "-ec",
                'printf "scanner readiness fixture\\n" > /tmp/readiness.txt; '
                'exec clamscan --database=/db --no-summary /tmp/readiness.txt',
                timeout=90)
            temporary_link.symlink_to(candidate.relative_to(root))
            temporary_link.replace(current)
            published = True
            return metadata
        finally:
            temporary_link.unlink(missing_ok=True)
            if not published:
                shutil.rmtree(candidate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "refresh"))
    parser.add_argument("root", type=Path, help="Existing private directory (0700)")
    parser.add_argument("--max-age-hours", type=int, default=48)
    args = parser.parse_args()
    if not 1 <= args.max_age_hours <= 168:
        parser.error("--max-age-hours must be between 1 and 168")
    os.umask(0o077)
    try:
        root = directory(args.root.resolve(strict=True))
        if args.mode == "refresh":
            metadata = refresh(root, args.max_age_hours)
        else:
            metadata = inspect(current_snapshot(root), args.max_age_hours)
        print(json.dumps(metadata))
    except (OSError, RuntimeError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Signature snapshot blocked: {error}") from None


if __name__ == "__main__":
    main()
