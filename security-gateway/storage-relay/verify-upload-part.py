#!/usr/bin/env python3
"""Send one signed part through a lab gateway, then abort the session."""
import argparse
from base64 import b64encode
from hashlib import file_digest
from ipaddress import IPv4Address
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


PART_BYTES = 32 * 1024 * 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gateway", help="HTTPS lab origin")
    parser.add_argument("gateway_ca", type=Path)
    parser.add_argument("--connect-ip", type=IPv4Address, default=IPv4Address("127.0.0.1"),
                        help="lab listener IPv4 used for DNS override")
    parser.add_argument("--connect-port", type=int, help="lab listener port when it differs from the signed URL port")
    args = parser.parse_args()
    origin = urlsplit(args.gateway)
    if (origin.scheme != "https" or not origin.hostname
            or origin.path or origin.query or origin.fragment or origin.username):
        parser.error("gateway must be an HTTPS origin")
    if args.connect_port is not None and not 1 <= args.connect_port <= 65535:
        parser.error("connection port must be between 1 and 65535")
    port = origin.port or 443

    credentials = json.load(sys.stdin)
    options = dict(
        aws_access_key_id=credentials["MULTIPART_UPLOAD_ACCESS_KEY"],
        aws_secret_access_key=credentials["MULTIPART_UPLOAD_SECRET_KEY"],
        region_name=credentials["MULTIPART_UPLOAD_REGION"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      request_checksum_calculation="when_required",
                      connect_timeout=4, read_timeout=20, retries={"max_attempts": 0}),
    )
    control_origin = credentials["MULTIPART_UPLOAD_ENDPOINT"]
    if urlsplit(control_origin).scheme != "https":
        parser.error("the control endpoint must use HTTPS")
    control = boto3.client("s3", endpoint_url=control_origin, **options)
    signer = boto3.client("s3", endpoint_url=args.gateway, **options)
    request = {"Bucket": credentials["MULTIPART_UPLOAD_BUCKET"], "Key": f"quarantine/{uuid4()}"}
    upload_id = control.create_multipart_upload(**request, ChecksumAlgorithm="SHA256")["UploadId"]
    pending = {**request, "UploadId": upload_id}
    try:
        with tempfile.TemporaryDirectory(prefix="multipart-relay-check-") as folder:
            part = Path(folder) / "part"
            with part.open("wb") as stream:
                stream.truncate(PART_BYTES)
            with part.open("rb") as stream:
                checksum = b64encode(file_digest(stream, "sha256").digest()).decode("ascii")
            url = signer.generate_presigned_url(
                "upload_part",
                Params={**pending, "PartNumber": 1, "ContentLength": PART_BYTES,
                        "ChecksumSHA256": checksum},
                ExpiresIn=120,
                HttpMethod="PUT",
            )
            result = subprocess.run(
                ["curl", "--silent", "--show-error", "--cacert", str(args.gateway_ca), "--max-time", "45",
                 "--connect-to", f"{origin.hostname}:{port}:{args.connect_ip}:{args.connect_port or port}",
                 "--upload-file", str(part), "--header", f"X-Amz-Checksum-Sha256: {checksum}",
                 "--output", "/dev/null", "--write-out", "%{http_code}", "--config", "-"],
                input=f'url = "{url}"\n', capture_output=True, text=True, timeout=50,
            )
            if result.returncode != 0 or result.stdout != "200":
                raise RuntimeError(f"UploadPart failed (curl={result.returncode}, HTTP={result.stdout})")
        parts = control.list_parts(**pending)["Parts"]
        if [(item["PartNumber"], item["Size"], item["ChecksumSHA256"]) for item in parts] != [
            (1, PART_BYTES, checksum)
        ] or not parts[0].get("ETag"):
            raise RuntimeError("Remote part metadata does not match")
        print("Signed 32 MiB part: size, ETag and SHA-256 verified.")
    finally:
        control.abort_multipart_upload(**pending)
        print("Probe multipart session aborted.")


if __name__ == "__main__":
    try:
        main()
    except (BotoCoreError, ClientError) as error:
        raise SystemExit(f"MinIO control request failed ({type(error).__name__}).") from None
