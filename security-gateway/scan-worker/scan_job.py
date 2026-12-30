"""Handle one keyed multipart scan request on a Linux worker host."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from selectors import DefaultSelector, EVENT_READ
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID, uuid4

MIB = 1024 * 1024
MEDIA_LIMITS = {"image/jpeg": 800 * MIB, "image/png": 800 * MIB, "image/webp": 800 * MIB, "video/mp4": 1024 * MIB}
MAX_RECORD = 16 * 1024
POLICY_VERSION = 1
HERE = Path(__file__).resolve().parent
HARDEN = (
    "--rm", "--pull", "never", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
    "--log-driver", "none", "--cpus", "1",
)
SERVICE_LABEL = "io.commerce-foundry.multipart-scan.service"


class Hold(Exception):
    def __init__(self, reason, retryable):
        self.reason = reason
        self.retryable = retryable


@dataclass(frozen=True)
class ScanRequest:
    session: str
    event_id: str
    mime: str
    size: int
    source_version_id: str | None = None


def parse_record(line):
    try:
        if len(line) > MAX_RECORD or not line.endswith(b"\n"):
            raise ValueError
        key, record = line.split(b"\t", 1)
        event = json.loads(record)
        payload = event["payload"]
        session = payload["sessionId"]
        event_id = event["eventId"]
        mime = payload["expectedContentType"]
        size = payload["expectedBytes"]
        schema_version = event["schemaVersion"]
        if (
            str(UUID(session)) != session or str(UUID(event_id)) != event_id
            or session.encode("ascii") != key or event["aggregateId"] != session
            or event["eventType"] != "multipart-upload-scan-requested" or event["producer"] != "product"
            or event["aggregateType"] != "multipart-upload"
            or type(schema_version) is not int or schema_version not in (1, 2)
            or "sourceVersionId" in event
            or payload["objectKey"] != f"quarantine/{session}"
            or type(size) is not int or not 0 < size <= MEDIA_LIMITS[mime]
        ):
            raise ValueError
        version_id = None
        if schema_version == 2:
            version_id = payload["sourceVersionId"]
            # This MinIO release returns UUIDs. Reject the S3 null-version sentinel and malformed values.
            if not isinstance(version_id, str) or str(UUID(version_id)) != version_id:
                raise ValueError
        elif "sourceVersionId" in payload:
            raise ValueError
        return ScanRequest(session, event_id, mime, size, version_id)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Hold("invalid-event", False) from error


def private_dir(path):
    path = Path(path).resolve(strict=True)
    info = path.stat()
    if not path.is_dir() or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise Hold("unsafe-directory", True)
    return path


def minio_dir(path):
    path = private_dir(path)
    config = path / "config.json"
    info = config.stat()
    if config.is_symlink() or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise Hold("unsafe-client-config", True)
    endpoint = urlsplit(json.loads(config.read_text(encoding="utf-8"))["aliases"]["quarantine"]["url"])
    if not (
        endpoint.scheme == "https" and endpoint.hostname and endpoint.path in ("", "/")
        and not (endpoint.username or endpoint.password or endpoint.query or endpoint.fragment)
    ):
        raise Hold("unsafe-minio-endpoint", True)
    return path


def remove_container(name):
    subprocess.run(["docker", "rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=10)


def mount(source, target):
    return ["--mount", f"type=bind,src={source},dst={target},readonly"]


def service_label():
    service = os.environ.get("MULTIPART_SCAN_SERVICE")
    return ["--label", f"{SERVICE_LABEL}={service}"] if service else []


def download(args, config, request, target):
    name = f"multipart-read-{uuid4().hex}"
    version_flag = ["--version-id", request.source_version_id] if request.source_version_id is not None else []
    cmd = [
        "docker", "run", *HARDEN, *service_label(), "--name", name, "--memory", "128m", "--memory-swap", "128m", "--pids-limit", "64",
        "--network", args.network, "--user", f"{os.getuid()}:{os.getgid()}", "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
        *mount(config, "/run/minio"), args.mc_image, "--config-dir", "/run/minio", "--no-color", "--quiet",
        "cat", *version_flag, f"quarantine/{args.bucket}/quarantine/{request.session}",
    ]
    digest = sha256()
    remaining = request.size
    deadline = monotonic() + 150
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                with target.open("xb") as staged, DefaultSelector() as reader:
                    reader.register(proc.stdout, EVENT_READ)
                    while True:
                        wait = deadline - monotonic()
                        if wait <= 0 or not reader.select(wait):
                            raise Hold("read-deadline", True)
                        chunk = os.read(proc.stdout.fileno(), min(MIB, remaining + 1))
                        if not chunk:
                            break
                        if len(chunk) > remaining:
                            raise Hold("size-mismatch", False)
                        remaining -= len(chunk)
                        digest.update(chunk)
                        staged.write(chunk)
                if proc.wait(timeout=max(0.1, deadline - monotonic())) != 0:
                    raise Hold("object-read-failed", True)
                if remaining != 0:
                    raise Hold("size-mismatch", False)
            finally:
                if proc.poll() is None:
                    proc.kill()
    finally:
        remove_container(name)
    return digest.hexdigest()


def snapshot(root):
    response = subprocess.run(
        [sys.executable, str(HERE.parent / "scanner-signatures/snapshot.py"), "check", str(root)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=False, timeout=15,
    )
    if response.returncode != 0:
        raise Hold("signature-unavailable", True)
    return Path(json.loads(response.stdout)["path"])


def inspect_file(args, database, target, mime):
    name = f"multipart-scan-{uuid4().hex}"
    cmd = [
        "docker", "run", *HARDEN, *service_label(), "--name", name, "--memory", "3584m", "--memory-swap", "3584m",
        "--pids-limit", "96", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=128m", "--entrypoint", "/usr/bin/python3",
        *mount(database, "/var/lib/clamav"), *mount(target, "/scan/input"),
        args.scanner_image, "-B", "/opt/scan-lab/scan_object.py", mime,
    ]
    try:
        response = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=False, timeout=320)
    finally:
        remove_container(name)
    reason = response.stdout.strip()
    if response.returncode != 0:
        raise Hold("scanner-runtime", True)
    if reason == "clean":
        return
    if reason in ("mime-mismatch", "media-policy", "decode-failed", "detection", "limit"):
        raise Hold(reason, False)
    if reason in ("deadline", "incomplete", "signature-age", "scan-error"):
        raise Hold(reason, True)
    raise Hold("scanner-response", True)


def process(args, result, request):
    import fcntl

    workspace = private_dir(args.workspace)
    config = minio_dir(args.mc_config)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", args.bucket):
        raise Hold("invalid-bucket-config", True)
    with (workspace / "worker.lock").open("a", encoding="ascii") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Hold("worker-busy", True) from error
        if shutil.disk_usage(workspace).free < request.size + 512 * MIB:
            raise Hold("staging-space", True)
        snapshot(args.signatures)
        with TemporaryDirectory(prefix="scan-", dir=workspace) as scratch:
            target = Path(scratch) / "object"
            digest = download(args, config, request, target)
            inspect_file(args, snapshot(args.signatures), target, request.mime)
    result.update(decision="PASS", reason="clean", contentSha256=digest, bytes=request.size, contentType=request.mime)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("workspace", "mc-config", "signatures", "bucket", "network", "mc-image", "scanner-image"):
        parser.add_argument(f"--{flag}", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    result = {"policyVersion": POLICY_VERSION}
    try:
        request = parse_record(sys.stdin.buffer.readline(MAX_RECORD + 1))
        if sys.stdin.buffer.read(1):
            raise Hold("invalid-event", False)
        result.update(eventId=request.event_id, sessionId=request.session)
        if request.source_version_id is not None:
            result["sourceVersionId"] = request.source_version_id
        process(args, result, request)
    except Hold as error:
        result.update(decision="RETRY" if error.retryable else "REJECT", reason=error.reason)
    except subprocess.TimeoutExpired:
        result.update(decision="RETRY", reason="container-deadline")
    except (OSError, ValueError, KeyError):
        result.update(decision="RETRY", reason="worker-runtime")
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
