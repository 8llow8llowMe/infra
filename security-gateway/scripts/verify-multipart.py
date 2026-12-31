#!/usr/bin/env python3
"""Send synthetic bytes to the localhost-only Compose fixture."""
from base64 import b64encode
from hashlib import sha256
import math
from os import environ
from pathlib import Path
import re
import socket
import ssl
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
BROWSER_ORIGIN = environ.get("GATEWAY_FIXTURE_BROWSER_ORIGIN", "https://admin.gateway.test")
VERSIONED = environ.get("GATEWAY_FIXTURE_VERSIONED") == "1"
CONTROL = "https://127.0.0.1:19090"
BASIC = dict(region_name="us-east-1", config=Config(
    signature_version="s3v4", s3={"addressing_style": "path"},
    request_checksum_calculation="when_required", retries={"max_attempts": 0},
    connect_timeout=3, read_timeout=45,
))
TLS = ".runtime/tls.crt"
UPSTREAM_CA = ".runtime/minio/ca.crt"
UPSTREAM_TLS = ssl.create_default_context(cafile=UPSTREAM_CA)


def wait_for_fixture():
    for _ in range(25):
        try:
            with urlopen(CONTROL + "/minio/health/live", context=UPSTREAM_TLS, timeout=2) as check:
                if check.status == 200:
                    return
        except URLError:
            time.sleep(1)
    raise RuntimeError("Fixture MinIO did not become healthy")


def verify_upstream_identity():
    for context, name in ((UPSTREAM_TLS, "minio.fixture.test"),
                          (UPSTREAM_TLS, "unexpected.fixture.test"),
                          (ssl.create_default_context(), "minio.fixture.test")):
        with socket.create_connection(("127.0.0.1", 19090), timeout=3) as connection:
            try:
                with context.wrap_socket(connection, server_hostname=name):
                    assert context is UPSTREAM_TLS and name == "minio.fixture.test"
            except ssl.SSLCertVerificationError:
                if context is UPSTREAM_TLS and name == "minio.fixture.test":
                    raise
    print("Upstream TLS: expected name accepted; mismatched name and untrusted issuer rejected.")


def send(url, path=None, method="PUT", interrupt=False, headers=()):
    command = ["curl", "--silent", "--show-error", "--cacert", TLS,
               "--resolve", "gateway.test:8444:127.0.0.1", "--request", method,
               "--dump-header", "-", "--output", "/dev/null", "--config", "-"]
    if interrupt:
        command += ["--max-time", "1", "--limit-rate", "64k"]
    else:
        command += ["--max-time", "45"]
    if path is not None:
        command += ["--upload-file", str(path)]
    for header in headers:
        command += ["--header", header]
    result = subprocess.run(command, input=f'url = "{url}"\n',
                            capture_output=True, text=True, timeout=50)
    codes = re.findall(r"^HTTP/\S+\s+(\d+)", result.stdout, flags=re.M)
    status = int(codes[-1]) if codes else 0
    response = {}
    for line in result.stdout.splitlines():
        if line.startswith("HTTP/"):
            response.clear()
        elif ":" in line:
            name, value = line.split(":", 1)
            name, value = name.lower(), value.strip()
            response[name] = ", ".join((response[name], value)) if name in response else value
    if interrupt:
        assert result.returncode == 28 and status in (0, 100), "Interrupted request unexpectedly completed"
    return status, response


def create_file(root, name, size):
    path = root / name
    with path.open("wb") as handle:
        handle.truncate(size)
    return path


def checksum(path):
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(MIB), b""):
            digest.update(block)
    return b64encode(digest.digest()).decode("ascii")


def sign(client, key, upload_id, number, size, sha256, expiry=120):
    url = client.generate_presigned_url("upload_part", Params={
        "Bucket": BUCKET, "Key": key, "UploadId": upload_id, "PartNumber": number,
        "ContentLength": size, "ChecksumSHA256": sha256,
    }, ExpiresIn=expiry, HttpMethod="PUT")
    headers = parse_qs(urlsplit(url).query)["X-Amz-SignedHeaders"][0]
    assert {"content-length", "x-amz-checksum-sha256"} <= set(headers.split(";")), "SDK did not sign size and checksum"
    return url


def verify_preflight(url):
    request = (f"Origin: {BROWSER_ORIGIN}", "Access-Control-Request-Headers: x-amz-checksum-sha256")
    status, response = send(url, method="OPTIONS", headers=(*request, "Access-Control-Request-Method: PUT"))
    assert status == 204
    assert response.get("access-control-allow-origin") == BROWSER_ORIGIN
    assert response.get("access-control-allow-methods") == "PUT"
    assert "x-amz-checksum-sha256" in response.get("access-control-allow-headers", "").lower()
    assert "origin" in response.get("vary", "").lower()
    assert "access-control-allow-credentials" not in response
    assert send(url, method="OPTIONS", headers=(*request, "Access-Control-Request-Method: POST"))[0] == 403
    denied_origin = "https://denied.gateway.test" if BROWSER_ORIGIN != "https://denied.gateway.test" else "https://other.gateway.test"
    status, response = send(url, method="OPTIONS", headers=(f"Origin: {denied_origin}", "Access-Control-Request-Method: PUT"))
    assert status == 403 and "access-control-allow-origin" not in response


def put_headers(sha256):
    return (f"Origin: {BROWSER_ORIGIN}", f"X-Amz-Checksum-Sha256: {sha256}")


def verify_upload(s3, signer, root, size):
    key = "quarantine/" + str(uuid4())
    request = {"Bucket": BUCKET, "Key": key}
    upload_id = s3.create_multipart_upload(**request, ChecksumAlgorithm="SHA256")["UploadId"]
    pending = {**request, "UploadId": upload_id}
    full_part = create_file(root, "full", PART_BYTES)
    full_sha256 = checksum(full_part)
    headers = put_headers(full_sha256)
    completed = False
    version_id = None
    proof = []
    started = time.monotonic()
    try:
        url = sign(signer, key, upload_id, 1, PART_BYTES, full_sha256)
        verify_preflight(url)
        assert send(url, method="OPTIONS", headers=("Host: gateway.test",))[0] == 421
        bad_key = "quarantine/" + str(uuid4())
        assert send(url.replace(key, bad_key), full_part, headers=headers)[0] == 403
        assert send(url.replace("partNumber=1", "partNumber=99999"), full_part, headers=headers)[0] == 400
        assert send(url, create_file(root, "oversize", PART_BYTES + 1), headers=headers)[0] == 413
        assert send(url, create_file(root, "short", PART_BYTES - 1), headers=headers)[0] == 403
        assert send(f"{ORIGIN}/{BUCKET}/{key}", full_part)[0] in (400, 403)
        assert send(f"{ORIGIN}/{BUCKET}/{key}", method="GET")[0] == 405
        expired = sign(signer, key, upload_id, 1, PART_BYTES, full_sha256, expiry=1)
        time.sleep(2)
        assert send(expired, full_part, headers=headers)[0] == 403
        # Re-issue the same part after intentionally interrupting its transfer.
        send(url, full_part, interrupt=True, headers=headers)
        elapsed_parts = []
        count = math.ceil(size / PART_BYTES)
        for number in range(1, count + 1):
            length = min(PART_BYTES, size - (number - 1) * PART_BYTES)
            path = full_part if length == PART_BYTES else create_file(root, "last", length)
            sha256 = full_sha256 if length == PART_BYTES else checksum(path)
            signed = sign(signer, key, upload_id, number, length, sha256)
            begin = time.monotonic()
            status, response = send(signed, path, headers=put_headers(sha256))
            etag = response.get("etag")
            assert status == 200 and etag, f"UploadPart {number} failed with HTTP {status}"
            assert response.get("access-control-allow-origin") == BROWSER_ORIGIN
            assert response.get("access-control-expose-headers", "").lower() == "etag"
            proof.append({"PartNumber": number, "ETag": etag, "ChecksumSHA256": sha256})
            elapsed_parts.append(time.monotonic() - begin)
        parts = s3.list_parts(**pending)["Parts"]
        assert len(parts) == count and sum(part["Size"] for part in parts) == size
        for source, expected in zip(parts, proof, strict=True):
            assert all(source[name] == value for name, value in expected.items())
        receipt = s3.complete_multipart_upload(**pending, MultipartUpload={"Parts": proof})
        completed = True
        if VERSIONED:
            version_id = receipt.get("VersionId")
            assert version_id and version_id != "null", "Multipart completion did not return a version"
            object_head = s3.head_object(**request, VersionId=version_id)
            assert object_head.get("VersionId") == version_id
        else:
            object_head = s3.head_object(**request)
        assert object_head["ContentLength"] == size
        # The private bucket must also deny direct anonymous reads on the fixture API.
        try:
            urlopen(f"{CONTROL}/{BUCKET}/{key}", context=UPSTREAM_TLS, timeout=3).close()
        except URLError as error:
            assert getattr(error, "code", None) == 403
        else:
            raise RuntimeError("Private fixture object could be read anonymously")
        seconds = sum(elapsed_parts)
        print(f"{size // MIB} MiB: parts={count}, transfer_s={seconds:.2f}, "
              f"throughput_MiB_s={size / MIB / seconds:.2f}, "
              f"full_check_s={time.monotonic() - started:.2f}, interrupted_part_retried=1, "
              f"version_verified={int(VERSIONED)}")
    finally:
        if completed:
            if not VERSIONED:
                s3.delete_object(**request)
            elif version_id and version_id != "null":
                s3.delete_object(**request, VersionId=version_id)
        else:
            s3.abort_multipart_upload(**pending)


def main():
    wait_for_fixture()
    verify_upstream_identity()
    creds = Path(".runtime/minio")
    auth = dict(aws_access_key_id=(creds / "user").read_text().strip(),
                aws_secret_access_key=(creds / "password").read_text().strip())
    s3 = boto3.client("s3", endpoint_url=CONTROL, verify=UPSTREAM_CA, **auth, **BASIC)
    signer = boto3.client("s3", endpoint_url=ORIGIN, **auth, **BASIC)
    s3.create_bucket(Bucket=BUCKET)
    if VERSIONED:
        s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
        assert s3.get_bucket_versioning(Bucket=BUCKET).get("Status") == "Enabled"
    with tempfile.TemporaryDirectory(prefix="sg-parts-") as folder:
        for size in (800 * MIB, 1024 * MIB):
            verify_upload(s3, signer, Path(folder), size)
    assert not s3.list_multipart_uploads(Bucket=BUCKET).get("Uploads")
    assert not s3.list_objects_v2(Bucket=BUCKET).get("Contents")
    if VERSIONED:
        versions = s3.list_object_versions(Bucket=BUCKET)
        assert not versions.get("Versions") and not versions.get("DeleteMarkers")
    s3.delete_bucket(Bucket=BUCKET)


if __name__ == "__main__":
    try:
        main()
    except ClientError as exc:
        raise SystemExit("Fixture storage request failed with code " + exc.response["Error"]["Code"]) from None
