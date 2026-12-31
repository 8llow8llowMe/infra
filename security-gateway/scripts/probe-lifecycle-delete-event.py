#!/usr/bin/env python3
"""Exercise MinIO Community deletion and residual data on a disposable loopback instance."""

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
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
from urllib.error import HTTPError, URLError
from urllib.parse import unquote_plus
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from xml.etree import ElementTree

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


RELEASE = "RELEASE.2025-06-13T11-33-47Z"
BUCKET = "retention-fixture"
MC_RELEASE = "RELEASE.2025-08-13T08-35-41Z"
VERSIONED_READER_POLICY = (
    Path(__file__).resolve().parent.parent / "retention" / "versioned-retention-reader-policy.json.example"
)
VERSIONED_WRITER_POLICY = VERSIONED_READER_POLICY.with_name("versioned-quarantine-writer-policy.json.example")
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
                      config=Config(proxies={}, signature_version="s3v4", connect_timeout=2, read_timeout=30,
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


def verify_versioned_source(s3, reader):
    key = "quarantine/session + source"
    approved = "approved/v1/session"
    neighbor = key + "-neighbor"
    s3.create_bucket(Bucket=BUCKET)
    s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    require(reader.get_bucket_versioning(Bucket=BUCKET).get("Status") == "Enabled",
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
    require(reader.get_object_tagging(Bucket=BUCKET, Key=key, VersionId=source)["TagSet"] == [TAG],
            "The source must remain readable behind a delete marker")
    require(storage_state(reader, key) == ({source, replacement}, {marker}, uploads),
            "Paginated lists must include both exact-key versions and unfinished uploads")
    print("PASS: HEAD 404 with delete marker, both data versions and both unfinished uploads present")

    s3.delete_object(Bucket=BUCKET, Key=key, VersionId=source)
    expect_missing(reader.get_object_tagging, "NoSuchVersion", Key=key, VersionId=source)
    require(storage_state(reader, key) == ({replacement}, {marker}, uploads),
            "Deleting the captured version must leave the replacement and uploads visible")
    print("PASS: exact source tag lookup returned NoSuchVersion while other data remained")

    s3.delete_object(Bucket=BUCKET, Key=key, VersionId=replacement)
    require(storage_state(reader, key) == (set(), {marker}, uploads),
            "Pending uploads must be visible without completed versions")
    for upload_id in uploads:
        s3.abort_multipart_upload(Bucket=BUCKET, Key=key, UploadId=upload_id)
    require(storage_state(reader, key) == (set(), {marker}, set()),
            "Prefix-neighbor data and uploads must not count as the exact source key")
    require(storage_state(reader, neighbor)[2] == {other_upload}, "Prefix-neighbor upload missing")
    print("PASS: replacement and pending uploads disappear independently; marker and neighbor remain")

    require(storage_state(reader, approved) == ({approved_version}, set(), set()),
            "Approved key must contain exactly the recorded version")
    ready = reader.head_object(Bucket=BUCKET, Key=approved)
    require(ready["VersionId"] == approved_version and ready["Metadata"] == {"source-version-id": source},
            "Latest approved object must match recorded source and approval versions")
    versioned = reader.get_object(Bucket=BUCKET, Key=approved, VersionId=approved_version)
    with versioned["Body"] as body:
        require(body.read() == b"synthetic original", "Approved version bytes must be readable")
    if s3 is not reader:
        try:
            reader.delete_object(Bucket=BUCKET, Key=approved, VersionId=approved_version)
        except ClientError as error:
            require(error.response["ResponseMetadata"]["HTTPStatusCode"] == 403,
                    "Read-only identity must receive 403 when deleting an approved version")
        else:
            raise RuntimeError("Read-only identity deleted an approved version")
    approval_marker = s3.delete_object(Bucket=BUCKET, Key=approved)["VersionId"]
    expect_missing(s3.head_object, "404", Key=approved)
    require(storage_state(reader, approved) == ({approved_version}, {approval_marker}, set()),
            "HEAD 404 must not make the approval version disappear")
    print("PASS: a delete marker also hides an approved copy without removing its bytes")


def verify_reader_boundaries(root, reader):
    foreign_bucket = "other-fixture"
    other_key = "outside/control"
    source_key = "quarantine/control"
    approved_key = "approved/v1/control"
    source_version = root.put_object(Bucket=BUCKET, Key=source_key, Body=b"control")["VersionId"]
    root.put_object(Bucket=BUCKET, Key=approved_key, Body=b"approved")
    root.create_bucket(Bucket=foreign_bucket)
    root.create_multipart_upload(Bucket=foreign_bucket, Key="quarantine/other")
    outside_upload = root.create_multipart_upload(Bucket=BUCKET, Key=other_key)["UploadId"]

    # The pinned release only scopes this operation to the bucket.
    listed = reader.list_multipart_uploads(Bucket=BUCKET)["Uploads"]
    require(any(item["UploadId"] == outside_upload for item in listed),
            "Expected ListMultipartUploads to include other prefixes in the dedicated bucket")
    filtered = reader.list_multipart_uploads(Bucket=BUCKET, Prefix=other_key).get("Uploads", [])
    require({(item["Key"], item["UploadId"]) for item in filtered} == {(other_key, outside_upload)},
            "A request with a prefix must still filter the result")

    denied_requests = (
        (reader.list_multipart_uploads, {"Bucket": foreign_bucket}),
        (reader.list_object_versions, {"Prefix": other_key}),
        (reader.list_object_versions, {}),
        (reader.list_objects_v2, {"Prefix": "quarantine/"}),
        (reader.get_object_tagging, {"Key": approved_key}),
        (reader.get_object, {"Key": source_key, "VersionId": source_version}),
        (reader.put_object_tagging, {
            "Key": source_key, "VersionId": source_version, "Tagging": {"TagSet": [TAG]},
        }),
        (reader.put_object, {"Key": "quarantine/example", "Body": b"denied"}),
        (reader.put_object, {"Key": "approved/v1/example", "Body": b"denied"}),
        (reader.create_multipart_upload, {"Key": "quarantine/example"}),
        (reader.abort_multipart_upload, {"Key": other_key, "UploadId": outside_upload}),
        (reader.put_bucket_versioning, {"VersioningConfiguration": {"Status": "Suspended"}}),
        (reader.put_bucket_lifecycle_configuration, {
            "LifecycleConfiguration": {"Rules": [{
                "ID": "denied", "Status": "Disabled", "Filter": {"Prefix": "quarantine/"},
                "Expiration": {"Days": 1},
            }]},
        }),
    )
    for operation, parameters in denied_requests:
        try:
            operation(**({"Bucket": BUCKET} | parameters))
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] == 403:
                continue
            raise
        raise RuntimeError(f"{operation.__name__} succeeded with the read-only credential")
    print("PASS: unfinished uploads are readable across the dedicated bucket only")
    print("PASS: foreign bucket, broad object lists, cross-prefix reads and mutations are denied")


def fixture_identity(mc, lab, url, access, secret, name, template):
    policy_text = template.read_text(encoding="utf-8").replace(
        "REPLACE_WITH_DEDICATED_V2_BUCKET", BUCKET,
    )
    policy_path = lab / f"{name}.json"
    policy_path.write_text(policy_text, encoding="utf-8")
    user = f"fixture-{name}"
    password = secrets.token_hex(24)
    command = [str(mc), "--config-dir", str(lab / "mc"), "admin"]
    host = url.removeprefix("http://")
    env = {"HOME": str(lab), "MC_HOST_fixture": f"http://{access}:{secret}@{host}"}

    def admin(*arguments):
        return subprocess.run(command + list(arguments), env=env, cwd=lab,
                              capture_output=True, text=True, timeout=15)

    for arguments in (
        ("user", "add", "fixture", user, password),
        ("policy", "create", "fixture", name, str(policy_path)),
        ("policy", "attach", "fixture", name, "--user", user),
    ):
        result = admin(*arguments)
        require(result.returncode == 0, f"mc admin {' '.join(arguments[:2])} failed")

    if template != VERSIONED_READER_POLICY:
        return fixture_s3(url, user, password)

    unsupported_policy = json.loads(policy_text)
    # Test the unsupported permission independently of the valid reader policy.
    unsupported_policy["Statement"] = [{
        "Effect": "Allow", "Action": ["s3:ListBucketMultipartUploads"],
        "Resource": [f"arn:aws:s3:::{BUCKET}"],
        "Condition": {"StringLike": {"s3:prefix": "quarantine/*"}},
    }]
    policy_path.write_text(json.dumps(unsupported_policy), encoding="utf-8")
    rejected = admin("policy", "create", "fixture", "invalid-prefix", str(policy_path))
    require(rejected.returncode != 0 and "unsupported condition keys" in rejected.stderr
            and "s3:prefix" in rejected.stderr,
            "Expected the pinned release to reject an MPU-list prefix condition")
    print("PASS: MinIO rejected an IAM prefix condition for listing unfinished uploads")
    return fixture_s3(url, user, password)


def require_denied(operation, **parameters):
    try:
        operation(**parameters)
    except ClientError as error:
        require(error.response["ResponseMetadata"]["HTTPStatusCode"] == 403,
                f"{operation.__name__} must return 403")
    else:
        raise RuntimeError(f"{operation.__name__} succeeded outside the write boundary")


def signed_part(writer, key, upload_id):
    data = b"synthetic multipart data"
    checksum = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
    params = {
        "Bucket": BUCKET, "Key": key, "UploadId": upload_id, "PartNumber": 1,
        "ContentLength": len(data), "ChecksumSHA256": checksum,
    }
    url = writer.generate_presigned_url("upload_part", Params=params, ExpiresIn=300)
    headers = {"Content-Length": str(len(data)), "x-amz-checksum-sha256": checksum}
    request = Request(url, data=data, headers=headers, method="PUT")
    require(request.host.startswith("127.0.0.1:"), "Signed fixture upload must use loopback")
    return request


def put_signed_part(http, request, expect_closed=False):
    try:
        with http.open(request, timeout=5) as response:
            require(not expect_closed and response.status == 200, "Unexpected signed part upload success")
            return response.headers["ETag"]
    except HTTPError as error:
        with error:
            payload = ElementTree.fromstring(error.read(4096))
            require(expect_closed and error.code == 404 and payload.findtext("Code") == "NoSuchUpload",
                    f"Unexpected signed part HTTP status {error.code}")
    except URLError:
        raise RuntimeError("Could not connect to the loopback multipart fixture") from None
    return None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def complete_signed_fixture(writer, key, http):
    upload = writer.create_multipart_upload(Bucket=BUCKET, Key=key)["UploadId"]
    request = signed_part(writer, key, upload)
    etag = put_signed_part(http, request)
    require(etag, "Initial signed upload must return an ETag")
    parts = writer.list_parts(Bucket=BUCKET, Key=key, UploadId=upload)["Parts"]
    require(len(parts) == 1 and parts[0]["ETag"] == etag, "Writer must list its uploaded part")
    completed = writer.complete_multipart_upload(
        Bucket=BUCKET, Key=key, UploadId=upload, IfNoneMatch="*",
        MultipartUpload={"Parts": [{"ETag": etag, "PartNumber": 1}]},
    )
    require(completed.get("VersionId") not in (None, "", "null"), "Expected a real object version")
    return request, completed["VersionId"], completed["ETag"]


def verify_write_boundary(root, reader, writer):
    http = build_opener(ProxyHandler({}), NoRedirect())
    complete_key = "quarantine/completed-boundary"
    abort_key = "quarantine/aborted-boundary"
    other_bucket = "other-writer-fixture"
    root.create_bucket(Bucket=other_bucket)

    require(writer.get_bucket_versioning(Bucket=BUCKET).get("Status") == "Enabled",
            "Writer must be able to read versioning on the dedicated bucket")
    require_denied(writer.get_bucket_versioning, Bucket=other_bucket)
    require_denied(writer.list_multipart_uploads, Bucket=other_bucket, MaxUploads=1)
    require_denied(reader.create_multipart_upload, Bucket=BUCKET, Key=complete_key)
    require_denied(writer.create_multipart_upload, Bucket=other_bucket, Key=complete_key)
    require_denied(writer.create_multipart_upload, Bucket=BUCKET, Key="approved/v1/outside-scope")
    require_denied(writer.put_bucket_versioning, Bucket=BUCKET,
                   VersioningConfiguration={"Status": "Suspended"})

    request, version, etag = complete_signed_fixture(writer, complete_key, http)
    head = writer.head_object(Bucket=BUCKET, Key=complete_key, VersionId=version)
    require(head["VersionId"] == version and head["ETag"] == etag
            and head["ContentLength"] == len(request.data),
            "Writer must be able to confirm the exact completed version")
    put_signed_part(http, request, expect_closed=True)
    require_denied(writer.delete_object, Bucket=BUCKET, Key=complete_key, VersionId=version)
    root.delete_object(Bucket=BUCKET, Key=complete_key, VersionId=version)
    put_signed_part(http, request, expect_closed=True)
    require(storage_state(reader, complete_key) == (set(), set(), set()),
            "A closed signed request must not create a replacement version or multipart upload")

    upload = writer.create_multipart_upload(Bucket=BUCKET, Key=abort_key)["UploadId"]
    aborted_request = signed_part(writer, abort_key, upload)
    put_signed_part(http, aborted_request)
    before_abort = writer.list_multipart_uploads(Bucket=BUCKET, Prefix=abort_key).get("Uploads", [])
    require({(item["Key"], item["UploadId"]) for item in before_abort} == {(abort_key, upload)},
            "Writer must find its unfinished upload by exact key")
    writer.abort_multipart_upload(Bucket=BUCKET, Key=abort_key, UploadId=upload)
    after_abort = writer.list_multipart_uploads(Bucket=BUCKET, Prefix=abort_key).get("Uploads", [])
    require(not after_abort, "Writer must see the unfinished upload disappear after abort")
    print("PASS: writer can check v2 versioning, verify the exact version and list its multipart upload")
    put_signed_part(http, aborted_request, expect_closed=True)
    require(storage_state(reader, abort_key) == (set(), set(), set()),
            "A signed part for an aborted upload must not leave versions or unfinished uploads")
    print("PASS: signed parts stay closed after completion, version removal and abort")

    # Model the server-side writer as a separate caller with full create/complete access.
    _, replacement, _ = complete_signed_fixture(writer, complete_key, http)
    require(replacement != version and storage_state(reader, complete_key) == ({replacement}, set(), set()),
            "The server writer can create a new generation after removal; the application must fence this")
    print("PASS: a fresh server-side initiation can still recreate the key; settlement must fence writers")


def exercise_versioned(binary, mc, write_boundary):
    with tempfile.TemporaryDirectory(prefix="minio-versioned-proof-") as directory:
        lab = Path(directory)
        with minio_server(binary, lab) as (url, access, secret):
            root = fixture_s3(url, access, secret)
            reader = root
            if mc:
                reader = fixture_identity(mc, lab, url, access, secret, "retention-reader", VERSIONED_READER_POLICY)
            verify_versioned_source(root, reader)
            if mc:
                verify_reader_boundaries(root, reader)
            if write_boundary:
                writer = fixture_identity(mc, lab, url, access, secret, "quarantine-writer", VERSIONED_WRITER_POLICY)
                verify_write_boundary(root, reader, writer)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("minio", type=Path, help=f"path to trusted MinIO {RELEASE} binary")
    parser.add_argument("--timeout", type=int, default=75, help="webhook delivery deadline in seconds")
    parser.add_argument(
        "--versioned-proof", action="store_true",
        help="exercise versioned storage evidence instead of lifecycle webhook delivery",
    )
    parser.add_argument(
        "--reader-mc", type=Path,
        help=f"exercise a read-only identity with trusted mc {MC_RELEASE}; requires --versioned-proof",
    )
    parser.add_argument(
        "--write-boundary", action="store_true",
        help="verify closed UploadPart URLs and quarantine writer scope; requires --reader-mc",
    )
    args = parser.parse_args()
    if args.write_boundary and not args.reader_mc:
        parser.error("--write-boundary requires --reader-mc")
    if args.reader_mc and not args.versioned_proof:
        parser.error("--reader-mc requires --versioned-proof")
    binary = args.minio.resolve(strict=True)
    version = subprocess.run([str(binary), "--version"], capture_output=True, text=True, check=True)
    require(f"version {RELEASE} " in version.stdout, f"Requires MinIO {RELEASE}")
    if args.versioned_proof:
        mc = args.reader_mc.resolve(strict=True) if args.reader_mc else None
        if mc:
            mc_version = subprocess.run([str(mc), "--version"], capture_output=True, text=True, check=True)
            require(f"version {MC_RELEASE} " in mc_version.stdout, f"Requires mc {MC_RELEASE}")
        exercise_versioned(binary, mc, args.write_boundary)
    else:
        exercise(binary, args.timeout)


if __name__ == "__main__":
    main()
