#!/usr/bin/env python3
"""Exercise MinIO Community deletion and residual data on a disposable loopback instance."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from queue import Empty, Queue
import secrets
import socket
import subprocess
import tempfile
from threading import Thread
import time
from urllib.parse import unquote_plus

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


RELEASE = "RELEASE.2025-06-13T11-33-47Z"
BUCKET = "retention-fixture"
EXPIRED = "quarantine/expired + original"
MANUAL = "quarantine/manual"
SPOOFED = "quarantine/manual-with-ilm-agent"
CONTROLS = ("quarantine/untagged", "quarantine/replaced", "approved/v1/protected")
ILM_AGENT = "Internal: [ILM-Expiry]"
TAG = {"Key": "cf-retention", "Value": "eligible-v1"}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def loopback_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def webhook(token, metadata):
    deliveries = Queue()

    class Receiver(BaseHTTPRequestHandler):
        expired_attempts = 0

        def do_POST(self):
            if self.path != "/events" or self.headers.get("Authorization") != f"Bearer {token}":
                self.send_error(403)
                return
            length = int(self.headers.get("Content-Length", "0"))
            require(0 < length <= 65536, "Unexpected fixture payload size")
            record, = json.loads(self.rfile.read(length))["Records"]
            key = unquote_plus(record["s3"]["object"]["key"])
            status = 204
            if key == EXPIRED:
                Receiver.expired_attempts += 1
                if Receiver.expired_attempts == 1:
                    status = 503
            deliveries.put((key, record, status, metadata.exists()))
            self.send_response(status)
            self.end_headers()

        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/events", deliveries
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def minio_server(binary, lab, endpoint=None, token=None):
    port = loopback_port()
    console = loopback_port()
    while console == port:
        console = loopback_port()
    access, secret = secrets.token_hex(8), secrets.token_hex(24)
    env = {
        "HOME": str(lab),
        "MINIO_ROOT_USER": access,
        "MINIO_ROOT_PASSWORD": secret,
    }
    if endpoint is not None:
        env.update({
            "MINIO_NOTIFY_WEBHOOK_ENABLE_1": "on",
            "MINIO_NOTIFY_WEBHOOK_ENDPOINT_1": endpoint,
            "MINIO_NOTIFY_WEBHOOK_AUTH_TOKEN_1": token,
            "MINIO_NOTIFY_WEBHOOK_QUEUE_DIR_1": str(lab / "queue"),
            "MINIO_NOTIFY_WEBHOOK_QUEUE_LIMIT_1": "32",
        })
        (lab / "queue").mkdir()
    with (lab / "server.log").open("wb") as log:
        process = subprocess.Popen(
            [str(binary), "server", "--address", f"127.0.0.1:{port}", "--console-address",
             f"127.0.0.1:{console}", str(lab / "data")],
            cwd=lab, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            yield f"http://127.0.0.1:{port}", access, secret
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def expect_missing(operation, code, **parameters):
    try:
        operation(Bucket=BUCKET, **parameters)
    except ClientError as error:
        if error.response["Error"]["Code"] == code and error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            return
        raise
    raise RuntimeError(f"{operation.__name__} succeeded, expected {code}")


def exercise(binary, timeout):
    with tempfile.TemporaryDirectory(prefix="minio-delete-event-") as directory:
        lab = Path(directory)
        metadata = lab / "data" / BUCKET / EXPIRED / "xl.meta"
        token = secrets.token_hex(24)
        with webhook(token, metadata) as (endpoint, deliveries):
            with minio_server(binary, lab, endpoint, token) as (url, access, secret):
                verify(url, access, secret, metadata, deliveries, timeout)


def fixture_s3(url, access, secret):
    subprocess.run(["curl", "-q", "-fsS", "--noproxy", "*", "--retry", "10",
                    "--retry-connrefused", "--retry-delay", "1", "--max-time", "2",
                    url + "/minio/health/ready"], capture_output=True, check=True)
    return boto3.client("s3", endpoint_url=url, region_name="us-east-1",
                      aws_access_key_id=access, aws_secret_access_key=secret,
                      config=Config(proxies={}, connect_timeout=2, read_timeout=30,
                                    retries={"total_max_attempts": 1},
                                    request_checksum_calculation="when_required",
                                    s3={"addressing_style": "path"}))


def verify(url, access, secret, metadata, deliveries, timeout):
    s3 = fixture_s3(url, access, secret)
    s3.create_bucket(Bucket=BUCKET)
    s3.put_bucket_notification_configuration(Bucket=BUCKET, NotificationConfiguration={
        "QueueConfigurations": [{
            "Id": "fixture",
            "QueueArn": "arn:minio:sqs::1:webhook",
            "Events": ["s3:ObjectRemoved:Delete"],
            "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": "quarantine/"}]}},
        }],
    })
    for key in (EXPIRED, MANUAL, SPOOFED, *CONTROLS):
        s3.put_object(Bucket=BUCKET, Key=key, Body=b"synthetic original")
    for key in (EXPIRED, CONTROLS[1], CONTROLS[2]):
        s3.put_object_tagging(Bucket=BUCKET, Key=key, Tagging={"TagSet": [TAG]})
    s3.put_object(Bucket=BUCKET, Key=CONTROLS[1], Body=b"synthetic replacement")
    require(s3.get_object_tagging(Bucket=BUCKET, Key=EXPIRED)["TagSet"] == [TAG], "Tag missing")
    require(metadata.is_file(), "Expected single-disk xl.meta before expiry")
    for key, user_agent in ((MANUAL, "fixture-manual-delete"), (SPOOFED, ILM_AGENT)):
        def set_user_agent(request, agent=user_agent, **_):
            request.headers["User-Agent"] = agent

        s3.meta.events.register("before-sign.s3.DeleteObject", set_user_agent)
        s3.delete_object(Bucket=BUCKET, Key=key)
        s3.meta.events.unregister("before-sign.s3.DeleteObject", set_user_agent)

    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0,
    )
    s3.put_bucket_lifecycle_configuration(Bucket=BUCKET, LifecycleConfiguration={"Rules": [{
        "ID": "fixture", "Status": "Enabled", "Expiration": {"Date": yesterday},
        "Filter": {"And": {"Prefix": "quarantine/", "Tags": [TAG]}},
    }]})
    expect_missing(s3.head_object, "404", Key=EXPIRED)
    records = {}
    deadline = time.monotonic() + timeout
    while len(records.get(EXPIRED, [])) < 2 or MANUAL not in records or SPOOFED not in records:
        remaining = deadline - time.monotonic()
        require(remaining > 0, "Timed out waiting for delete notification or webhook retry")
        try:
            key, event, status, metadata_exists = deliveries.get(timeout=remaining)
        except Empty as error:
            raise RuntimeError("Timed out waiting for delete notification or webhook retry") from error
        require(key in (EXPIRED, MANUAL, SPOOFED), f"Unexpected notification for {key}")
        require(event["eventName"] == "s3:ObjectRemoved:Delete", "Unexpected delete event type")
        require(event["s3"]["bucket"]["name"] == BUCKET, "Unexpected event bucket")
        records.setdefault(key, []).append((event, status, metadata_exists))
    first, retry = records[EXPIRED]
    require(first[1:] == (503, False) and retry[1:] == (204, False),
            "Expected xl.meta absent at both deliveries and a 503 followed by a 204")
    require(first[0] == retry[0], "Retried record differs")
    expired_event = first[0]
    manual_event = records[MANUAL][0][0]
    spoofed_event = records[SPOOFED][0][0]
    require(expired_event["source"]["userAgent"] == spoofed_event["source"]["userAgent"] == ILM_AGENT,
            "Expected matching lifecycle and manual user agents")
    require(manual_event["source"]["userAgent"] == "fixture-manual-delete", "Manual agent differs")
    require(not expired_event["requestParameters"] and spoofed_event["requestParameters"],
            "Expected request parameters only for the HTTP deletion")
    for event in (expired_event, manual_event, spoofed_event):
        obj = event["s3"]["object"]
        require(all(field not in obj for field in ("eTag", "size", "versionId", "userMetadata")),
                "Unexpected original identity or size in non-versioned delete record")
        require(bool(obj.get("sequencer")), "Missing delete sequencer")
    expect_missing(s3.get_object_tagging, "NoSuchKey", Key=EXPIRED)
    s3.delete_bucket_lifecycle(Bucket=BUCKET)
    expect_missing(s3.get_bucket_lifecycle_configuration, "NoSuchLifecycleConfiguration")
    expect_missing(s3.head_object, "404", Key=EXPIRED)
    for key in CONTROLS:
        s3.head_object(Bucket=BUCKET, Key=key)
    with s3.get_object(Bucket=BUCKET, Key=CONTROLS[1])["Body"] as body:
        require(body.read() == b"synthetic replacement", "Replacement bytes changed")
    print("PASS: ILM and both manual deletes emitted s3:ObjectRemoved:Delete")
    print("PASS: manual User-Agent matched ILM; requestParameters differed")
    print("PASS: first ILM delivery followed removal of local xl.meta; 503 retry matched the record")
    print("PASS: delete records had sequencer but no eTag, size, versionId or userMetadata")
    print("PASS: tag lookup returned NoSuchKey with active rule; HEAD 404 after removal")
    print("PASS: all three control objects retained")


def storage_state(s3, key):
    page_options = {"Bucket": BUCKET, "Prefix": key, "PaginationConfig": {"PageSize": 1}}
    versions, markers, uploads = set(), set(), set()
    for page in s3.get_paginator("list_object_versions").paginate(**page_options):
        versions.update(entry["VersionId"] for entry in page.get("Versions", []) if entry["Key"] == key)
        markers.update(entry["VersionId"] for entry in page.get("DeleteMarkers", []) if entry["Key"] == key)
    for page in s3.get_paginator("list_multipart_uploads").paginate(**page_options):
        uploads.update(entry["UploadId"] for entry in page.get("Uploads", []) if entry["Key"] == key)
    return versions, markers, uploads


def verify_versioned_source(s3):
    key = "quarantine/session + source"
    approved = "approved/v1/session"
    neighbor = key + "-neighbor"
    s3.create_bucket(Bucket=BUCKET)
    s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    require(s3.get_bucket_versioning(Bucket=BUCKET).get("Status") == "Enabled",
            "Fixture requires enabled bucket versioning")

    source = s3.put_object(Bucket=BUCKET, Key=key, Body=b"synthetic original")["VersionId"]
    s3.put_object_tagging(
        Bucket=BUCKET, Key=key, VersionId=source, Tagging={"TagSet": [TAG]},
    )
    approved_version = s3.copy_object(
        Bucket=BUCKET, Key=approved,
        CopySource={"Bucket": BUCKET, "Key": key, "VersionId": source},
        MetadataDirective="REPLACE", Metadata={"source-version-id": source},
        TaggingDirective="REPLACE", Tagging="",
    )["VersionId"]
    replacement = s3.put_object(Bucket=BUCKET, Key=key, Body=b"synthetic replacement")["VersionId"]
    s3.put_object(Bucket=BUCKET, Key=neighbor, Body=b"prefix neighbor")
    uploads = {s3.create_multipart_upload(Bucket=BUCKET, Key=key)["UploadId"] for _ in range(2)}
    other_upload = s3.create_multipart_upload(Bucket=BUCKET, Key=neighbor)["UploadId"]

    marker = s3.delete_object(Bucket=BUCKET, Key=key)["VersionId"]
    expect_missing(s3.head_object, "404", Key=key)
    require(s3.get_object_tagging(Bucket=BUCKET, Key=key, VersionId=source)["TagSet"] == [TAG],
            "The source must remain readable behind a delete marker")
    require(storage_state(s3, key) == ({source, replacement}, {marker}, uploads),
            "Paginated lists must include both exact-key versions and unfinished uploads")
    print("PASS: HEAD 404 with delete marker, both data versions and both unfinished uploads present")

    s3.delete_object(Bucket=BUCKET, Key=key, VersionId=source)
    expect_missing(s3.get_object_tagging, "NoSuchVersion", Key=key, VersionId=source)
    require(storage_state(s3, key) == ({replacement}, {marker}, uploads),
            "Deleting the captured version must leave the replacement and uploads visible")
    print("PASS: exact source tag lookup returned NoSuchVersion while other data remained")

    s3.delete_object(Bucket=BUCKET, Key=key, VersionId=replacement)
    require(storage_state(s3, key) == (set(), {marker}, uploads),
            "Pending uploads must be visible without completed versions")
    for upload_id in uploads:
        s3.abort_multipart_upload(Bucket=BUCKET, Key=key, UploadId=upload_id)
    require(storage_state(s3, key) == (set(), {marker}, set()),
            "Prefix-neighbor data and uploads must not count as the exact source key")
    require(storage_state(s3, neighbor)[2] == {other_upload}, "Prefix-neighbor upload missing")
    print("PASS: replacement and pending uploads disappear independently; marker and neighbor remain")

    require(storage_state(s3, approved) == ({approved_version}, set(), set()),
            "Approved key must contain exactly the recorded version")
    ready = s3.head_object(Bucket=BUCKET, Key=approved)
    require(ready["VersionId"] == approved_version and ready["Metadata"] == {"source-version-id": source},
            "Latest approved object must match recorded source and approval versions")
    approval_marker = s3.delete_object(Bucket=BUCKET, Key=approved)["VersionId"]
    expect_missing(s3.head_object, "404", Key=approved)
    require(storage_state(s3, approved) == ({approved_version}, {approval_marker}, set()),
            "HEAD 404 must not make the approval version disappear")
    print("PASS: a delete marker also hides an approved copy without removing its bytes")


def exercise_versioned(binary):
    with tempfile.TemporaryDirectory(prefix="minio-versioned-proof-") as directory:
        with minio_server(binary, Path(directory)) as (url, access, secret):
            verify_versioned_source(fixture_s3(url, access, secret))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("minio", type=Path, help=f"path to trusted MinIO {RELEASE} binary")
    parser.add_argument("--timeout", type=int, default=75, help="webhook delivery deadline in seconds")
    parser.add_argument(
        "--versioned-proof", action="store_true",
        help="exercise versioned storage evidence instead of lifecycle webhook delivery",
    )
    args = parser.parse_args()
    binary = args.minio.resolve(strict=True)
    version = subprocess.run([str(binary), "--version"], capture_output=True, text=True, check=True)
    require(f"version {RELEASE} " in version.stdout, f"Requires MinIO {RELEASE}")
    if args.versioned_proof:
        exercise_versioned(binary)
    else:
        exercise(binary, args.timeout)


if __name__ == "__main__":
    main()
