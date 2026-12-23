"""Exercise a scanner with generated files and no application or storage credentials."""

import argparse
import json
from pathlib import Path
import re
import resource
import subprocess
from time import monotonic, sleep

FIXTURES = Path("/fixtures")
MIB = 1024 * 1024
RAW_SIZES = (800, 1024)
TAIL = b"Infra115 controlled scan completeness marker"
DB = Path("/var/lib/clamav")
CGROUP = Path("/sys/fs/cgroup")
BYTE_UNITS = {"B": 1, "KIB": 1024, "MIB": MIB, "GIB": 1024 * MIB,
              "KB": 1024, "MB": MIB, "GB": 1024 * MIB}


def command(args, timeout):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def prepare():
    # Write bounded, materialized fixtures at about 40 MiB/s before the scan.
    block = b"\0" * (8 * MIB)
    for mib in RAW_SIZES:
        with (FIXTURES / f"capacity-{mib}.bin").open("xb") as stream:
            remaining = mib * MIB - len(TAIL)
            while remaining:
                size = min(len(block), remaining)
                stream.write(memoryview(block)[:size])
                remaining -= size
                sleep(0.2)
            stream.write(TAIL)
    (FIXTURES / "tail.ndb").write_text(f"Infra115.TailProbe:0:EOF-{len(TAIL)}:{TAIL.hex()}\n")
    for name, source, options in (
        ("image.png", "color=c=navy:s=96x64:r=1", ["-frames:v", "1"]),
        ("video.mp4", "color=c=navy:s=96x64:r=12:d=1", ["-c:v", "mpeg4"]),
    ):
        result = command(
            ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", source,
             "-threads", "1", *options, str(FIXTURES / name)], 20
        )
        if result.returncode:
            raise RuntimeError(f"Failed to generate {name}: {result.stderr.strip()}")


def scan(path, *, max_file="1100M", timeout=180, tail=False):
    args = [
        "clamscan", "--stdout", "--alert-exceeds-max=yes", "--max-scansize=1600M",
        f"--max-filesize={max_file}", "--max-scantime=120000", f"--database={DB}",
    ]
    if tail:
        args.append(f"--database={FIXTURES / 'tail.ndb'}")
    start = monotonic()
    try:
        result = command([*args, str(path)], timeout)
    except subprocess.TimeoutExpired:
        return {"verdict": "hold", "reason": "deadline", "seconds": round(monotonic() - start, 2)}

    output = result.stdout + result.stderr
    scanned = re.search(r"^Scanned files:\s+(\d+)", output, re.M)
    read = re.search(r"^Data read:[ \t]+([\d.]+)[ \t]+([A-Z]+)", output, re.M | re.I)
    read_bytes = None
    rounding = 0
    if read and (unit := BYTE_UNITS.get(read.group(2).upper())):
        number = read.group(1)
        read_bytes = float(number) * unit
        if "." in number:
            rounding = unit * 10 ** -len(number.split(".")[1]) / 2
    reason = "incomplete"
    if "Infra115.TailProbe" in output and result.returncode == 1:
        reason = "tail-marker"
    elif "Heuristics.Limits.Exceeded" in output:
        reason = "limit"
    elif result.returncode == 1:
        reason = "detection"
    elif result.returncode == 2:
        reason = "error"
    elif result.returncode == 0 and scanned and int(scanned.group(1)) == 1 and read_bytes:
        if read_bytes + rounding >= path.stat().st_size:
            reason = "clean"
    return {
        "verdict": "pass" if reason == "clean" else "hold",
        "reason": reason,
        "exit": result.returncode,
        "read_bytes": read_bytes,
        "signature_age_warning": "virus database is older" in output,
        "seconds": round(monotonic() - start, 2),
    }


def media(path, declared_size, declared_mime, dimensions):
    if path.stat().st_size != declared_size:
        return "size"
    content_type = command(["file", "-b", "--mime-type", str(path)], 5)
    if content_type.returncode or content_type.stdout.strip() != declared_mime:
        return "mime"
    info = command(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", str(path)], 8
    )
    if info.returncode:
        return "metadata"
    streams = json.loads(info.stdout).get("streams", [])
    if len(streams) != 1 or (streams[0].get("width"), streams[0].get("height")) != dimensions:
        return "metadata"
    decoded = command(
        ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-threads", "1",
         "-protocol_whitelist", "file", "-i", str(path), "-map", "0:v:0", "-f", "null", "-"], 10
    )
    return "decoded" if decoded.returncode == 0 else "decode"


def report(case, result, expected):
    print(json.dumps({"case": case, **result, "expected": expected}, sort_keys=True))
    if result["reason"] != expected:
        raise RuntimeError(f"{case}: expected {expected}, observed {result['reason']}")


def metrics():
    values = {"peak_child_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}
    for name in ("memory.peak", "io.stat", "cpu.stat"):
        file = CGROUP / name
        if file.exists():
            values[name] = file.read_text().strip()
    print(json.dumps({"metrics": values}, sort_keys=True))


def verify():
    print(command(["clamscan", "--version"], 10).stdout.strip())
    try:
        for name, mime in (("image.png", "image/png"), ("video.mp4", "video/mp4")):
            path = FIXTURES / name
            size = path.stat().st_size
            report(f"{name}-decode", {"reason": media(path, size, mime, (96, 64))}, "decoded")
            report(f"{name}-scanner", scan(path), "clean")
        image = FIXTURES / "image.png"
        size = image.stat().st_size
        for case, declared in (
            ("size", (size + 1, "image/png", (96, 64))),
            ("mime", (size, "video/mp4", (96, 64))),
            ("metadata", (size, "image/png", (97, 64))),
        ):
            report(f"{case}-mismatch", {"reason": media(image, *declared)}, case)
        for mib in RAW_SIZES:
            path = FIXTURES / f"capacity-{mib}.bin"
            if path.stat().st_size != mib * MIB:
                raise RuntimeError(f"Invalid capacity fixture for {mib} MiB")
            report(f"{mib}-mib-official-scan", scan(path), "clean")
            report(f"{mib}-mib-tail", scan(path, tail=True), "tail-marker")
        report("file-size-limit", scan(FIXTURES / "capacity-800.bin", max_file="32M"), "limit")
        report("scanner-deadline", scan(image, timeout=0.02), "deadline")
    finally:
        metrics()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "verify"))
    if parser.parse_args().mode == "prepare":
        prepare()
    else:
        verify()
