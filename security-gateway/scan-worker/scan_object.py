"""Inspect the single object mounted by the quarantine scan runner."""
import json
from pathlib import Path
import subprocess
import sys

from probe import command, scan

OBJECT = Path("/scan/input")
MAX_PIXELS = 40_000_000
FF_LIMITS = ["-v", "error", "-max_alloc", "134217728", "-protocol_whitelist", "file", "-max_pixels", str(MAX_PIXELS)]


def decode(mime):
    info = command(
        ["ffprobe", *FF_LIMITS, "-show_entries", "stream=codec_type,width,height", "-of", "json", str(OBJECT)], 15
    )
    if info.returncode:
        return "decode-failed"
    streams = json.loads(info.stdout).get("streams", [])
    video = [stream for stream in streams if stream.get("codec_type") == "video"]
    allowed_streams = ("video", "audio") if mime == "video/mp4" else ("video",)
    if len(video) != 1 or any(stream.get("codec_type") not in allowed_streams for stream in streams):
        return "media-policy"
    width = video[0].get("width", 0)
    height = video[0].get("height", 0)
    if width < 1 or height < 1 or width * height > MAX_PIXELS:
        return "media-policy"
    output = command(
        ["ffmpeg", *FF_LIMITS, "-xerror", "-nostdin", "-nostats", "-progress", "pipe:1", "-threads", "1", "-i", str(OBJECT),
         "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"], 115
    )
    progress = dict(item.split("=", 1) for item in output.stdout.splitlines() if "=" in item)
    decoded = output.returncode == 0 and progress.get("progress") == "end" and int(progress.get("frame", "0")) > 0
    return "clean" if decoded else "decode-failed"


def check(mime):
    try:
        detected = command(["file", "-b", "--mime-type", str(OBJECT)], 5)
        if detected.returncode:
            return "scan-error"
        if detected.stdout.strip() != mime:
            return "mime-mismatch"
        verdict = scan(OBJECT)
        if verdict["signature_age_warning"]:
            return "signature-age"
        if verdict["reason"] != "clean":
            return {"detection": "detection", "limit": "limit", "deadline": "deadline", "incomplete": "incomplete"}.get(
                verdict["reason"], "scan-error"
            )
        return decode(mime)
    except subprocess.TimeoutExpired:
        return "deadline"
    except (ValueError, OSError):
        return "scan-error"


if __name__ == "__main__":
    print(check(sys.argv[1]))
