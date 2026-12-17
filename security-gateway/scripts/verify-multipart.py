#!/usr/bin/env python3
"""Send synthetic bytes to the localhost-only Compose fixture."""
import math
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

MIB = 1024 * 1024
PART_BYTES = 32 * MIB
BUCKET = "gateway-quarantine"
ORIGIN = "https://gateway.test:8444"
CONTROL = "http://127.0.0.1:19090"
BASIC = dict(region_name="us-east-1", config=Config(
    signature_version="s3v4", s3={"addressing_style": "path"},
    request_checksum_calculation="when_required", retries={"max_attempts": 0},
    connect_timeout=3, read_timeout=45,
))
TLS = ".runtime/tls.crt"


def wait_for_fixture():
    for _ in range(25):
        try:
            with urlopen(CONTROL + "/minio/health/live", timeout=2) as check:
                if check.status == 200:
                    return
        except URLError:
            time.sleep(1)
    raise RuntimeError("Fixture MinIO did not become healthy")


def send(url, path=None, method="PUT", interrupt=False):
    command = ["curl", "--silent", "--show-error", "--cacert", TLS,
               "--resolve", "gateway.test:8444:127.0.0.1", "--request", method,
               "--dump-header", "-", "--output", "/dev/null", "--config", "-"]
    if interrupt:
        command += ["--max-time", "1", "--limit-rate", "64k"]
    else:
        command += ["--max-time", "45"]
    if path is not None:
        command += ["--upload-file", str(path)]
    result = subprocess.run(command, input=f'url = "{url}"\n',
                            capture_output=True, text=True, timeout=50)
    codes = re.findall(r"^HTTP/\S+\s+(\d+)", result.stdout, flags=re.M)
    status = int(codes[-1]) if codes else 0
    etag = next((line.split(":", 1)[1].strip()
                 for line in result.stdout.splitlines() if line.lower().startswith("etag:")), None)
    if interrupt:
        assert result.returncode == 28 and status in (0, 100), "Interrupted request unexpectedly completed"
    return status, etag


def create_file(root, name, size):
    path = root / name
    with path.open("wb") as handle:
        handle.truncate(size)
    return path


def sign(client, key, upload_id, number, size, expiry=120):
    url = client.generate_presigned_url("upload_part", Params={
        "Bucket": BUCKET, "Key": key, "UploadId": upload_id, "PartNumber": number,
        "ContentLength": size,
    }, ExpiresIn=expiry, HttpMethod="PUT")
    headers = parse_qs(urlsplit(url).query)["X-Amz-SignedHeaders"][0]
    assert "content-length" in headers.split(";"), "SDK did not sign the requested size"
    return url


def verify_upload(s3, signer, root, size):
    key = "fixture/" + uuid4().hex
    request = {"Bucket": BUCKET, "Key": key}
    upload_id = s3.create_multipart_upload(**request)["UploadId"]
    pending = {**request, "UploadId": upload_id}
    full_part = create_file(root, "full", PART_BYTES)
    completed = False
    proof = []
    started = time.monotonic()
    try:
        url = sign(signer, key, upload_id, 1, PART_BYTES)
        bad_key = key.replace(key.split("/")[-1], uuid4().hex)
        assert send(url.replace(key, bad_key), full_part)[0] == 403
        assert send(url.replace("partNumber=1", "partNumber=99999"), full_part)[0] == 400
        assert send(url, create_file(root, "oversize", PART_BYTES + 1))[0] == 413
        assert send(url, create_file(root, "short", PART_BYTES - 1))[0] == 403
        assert send(f"{ORIGIN}/{BUCKET}/{key}", full_part)[0] in (400, 403)
        assert send(f"{ORIGIN}/{BUCKET}/{key}", method="GET")[0] == 405
        expired = sign(signer, key, upload_id, 1, PART_BYTES, expiry=1)
        time.sleep(2)
        assert send(expired, full_part)[0] == 403
        # Re-issue the same part after intentionally interrupting its transfer.
        send(url, full_part, interrupt=True)
        elapsed_parts = []
        count = math.ceil(size / PART_BYTES)
        for number in range(1, count + 1):
            length = min(PART_BYTES, size - (number - 1) * PART_BYTES)
            path = full_part if length == PART_BYTES else create_file(root, "last", length)
            signed = sign(signer, key, upload_id, number, length)
            begin = time.monotonic()
            status, etag = send(signed, path)
            assert status == 200 and etag, f"UploadPart {number} failed with HTTP {status}"
            proof.append({"PartNumber": number, "ETag": etag})
            elapsed_parts.append(time.monotonic() - begin)
        parts = s3.list_parts(**pending)["Parts"]
        assert len(parts) == count and sum(part["Size"] for part in parts) == size
        for source, expected in zip(parts, proof, strict=True):
            assert source["PartNumber"] == expected["PartNumber"] and source["ETag"] == expected["ETag"]
        s3.complete_multipart_upload(**pending, MultipartUpload={"Parts": proof})
        completed = True
        assert s3.head_object(**request)["ContentLength"] == size
        # The private bucket must also deny direct anonymous reads on the fixture API.
        try:
            urlopen(f"{CONTROL}/{BUCKET}/{key}", timeout=3).close()
        except URLError as error:
            assert getattr(error, "code", None) == 403
        else:
            raise RuntimeError("Private fixture object could be read anonymously")
        seconds = sum(elapsed_parts)
        print(f"{size // MIB} MiB: parts={count}, transfer_s={seconds:.2f}, "
              f"throughput_MiB_s={size / MIB / seconds:.2f}, "
              f"full_check_s={time.monotonic() - started:.2f}, interrupted_part_retried=1")
    finally:
        if completed:
            s3.delete_object(**request)
        else:
            s3.abort_multipart_upload(**pending)


def main():
    wait_for_fixture()
    creds = Path(".runtime/minio")
    auth = dict(aws_access_key_id=(creds / "user").read_text().strip(),
                aws_secret_access_key=(creds / "password").read_text().strip())
    s3 = boto3.client("s3", endpoint_url=CONTROL, **auth, **BASIC)
    signer = boto3.client("s3", endpoint_url=ORIGIN, **auth, **BASIC)
    s3.create_bucket(Bucket=BUCKET)
    try:
        with tempfile.TemporaryDirectory(prefix="sg-parts-") as folder:
            for size in (800 * MIB, 1024 * MIB):
                verify_upload(s3, signer, Path(folder), size)
        assert not s3.list_multipart_uploads(Bucket=BUCKET).get("Uploads")
        assert not s3.list_objects_v2(Bucket=BUCKET).get("Contents")
    finally:
        s3.delete_bucket(Bucket=BUCKET)


if __name__ == "__main__":
    try:
        main()
    except ClientError as exc:
        raise SystemExit("Fixture storage request failed with code " + exc.response["Error"]["Code"]) from None
