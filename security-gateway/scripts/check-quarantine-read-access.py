#!/usr/bin/env python3
"""Check legacy fixture access or compare dedicated v2 quarantine permissions."""

import argparse
from contextlib import ExitStack, closing
import os
import sys
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


class PreflightError(Exception):
    pass


def endpoint_url(value):
    try:
        endpoint = urlsplit(value)
        valid_port = endpoint.port is None or endpoint.port > 0
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected a valid HTTPS endpoint") from error
    if (endpoint.scheme != "https" or not endpoint.hostname or not valid_port
            or endpoint.username is not None or endpoint.password is not None
            or endpoint.path not in ("", "/") or "?" in value or "#" in value):
        raise argparse.ArgumentTypeError("expected an HTTPS endpoint without credentials, path or query")
    return value.rstrip("/")


def fixture_key(value):
    prefix, _, identifier = value.partition("/")
    try:
        if prefix == "quarantine" and str(UUID(identifier)) == identifier:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected an existing synthetic fixture at quarantine/<session-uuid>")


def require_tag_error(client, bucket, key, status, code):
    try:
        client.get_object_tagging(Bucket=bucket, Key=key)
    except ClientError as error:
        actual_code = error.response["Error"].get("Code")
        actual_status = error.response["ResponseMetadata"]["HTTPStatusCode"]
        if actual_code == code and actual_status == status:
            return
        raise PreflightError(f"tag lookup did not return the expected HTTP {status} {code}") from error
    raise PreflightError(f"tag lookup succeeded where HTTP {status} {code} was required")


def check_access(client, bucket, known_key):
    if client.get_bucket_versioning(Bucket=bucket).get("Status") is not None:
        raise PreflightError("bucket versioning is enabled, suspended, or unrecognized")
    print("PASS: bucket versioning lookup reports an unversioned bucket")

    response = client.get_object_tagging(Bucket=bucket, Key=known_key)
    if "TagSet" not in response:
        raise PreflightError("existing fixture did not return a tag set")
    print("PASS: existing quarantine fixture returned a tag set")

    identifier = str(uuid4())
    while f"quarantine/{identifier}" == known_key:
        identifier = str(uuid4())
    require_tag_error(client, bucket, f"quarantine/{identifier}", 404, "NoSuchKey")
    print("PASS: absent quarantine key returned HTTP 404 NoSuchKey")

    existing_id = known_key.removeprefix("quarantine/")
    approved_key = f"approved/v1/{existing_id}"
    try:
        client.head_object(Bucket=bucket, Key=approved_key)
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            raise PreflightError("could not verify the matching approved fixture; use a READY synthetic session") from error
        raise
    # MinIO may answer NoSuchKey for an absent approved key before evaluating tag access.
    require_tag_error(client, bucket, approved_key, 403, "AccessDenied")
    print("PASS: approved-path tag lookup returned HTTP 403 AccessDenied")


def require_denied(operation, description, **parameters):
    try:
        operation(**parameters)
    except ClientError as error:
        status = error.response["ResponseMetadata"]["HTTPStatusCode"]
        code = error.response["Error"].get("Code")
        if status == 403 and code == "AccessDenied":
            return
        raise PreflightError(f"{description} did not return HTTP 403 AccessDenied") from error
    raise PreflightError(f"{description} unexpectedly succeeded")


def check_versioned_access(legacy, writer, reader, legacy_bucket, candidate_bucket):
    if legacy_bucket == candidate_bucket:
        raise PreflightError("the v2 bucket must be distinct from the legacy bucket")
    if legacy.get_bucket_versioning(Bucket=legacy_bucket).get("Status") is not None:
        raise PreflightError("legacy bucket must have no versioning status")
    print("PASS: legacy product account sees the unversioned legacy bucket")

    for name, client in (("v2 writer", writer), ("v2 retention reader", reader)):
        if client.get_bucket_versioning(Bucket=candidate_bucket).get("Status") != "Enabled":
            raise PreflightError(f"{name} did not see Enabled versioning on the v2 bucket")
        client.list_multipart_uploads(Bucket=candidate_bucket, MaxUploads=1)
        require_denied(client.get_bucket_versioning, f"{name} legacy versioning lookup", Bucket=legacy_bucket)
        require_denied(client.list_multipart_uploads, f"{name} legacy multipart list",
                       Bucket=legacy_bucket, MaxUploads=1)
        print(f"PASS: {name} can read v2 versioning and multipart state, with legacy access denied")

    require_denied(legacy.get_bucket_versioning, "legacy account v2 versioning lookup", Bucket=candidate_bucket)
    require_denied(legacy.list_multipart_uploads, "legacy account v2 multipart list",
                   Bucket=candidate_bucket, MaxUploads=1)
    require_denied(writer.list_object_versions, "v2 writer object version list",
                   Bucket=candidate_bucket, Prefix="quarantine/", MaxKeys=1)
    for prefix in ("quarantine/", "approved/v1/"):
        reader.list_object_versions(Bucket=candidate_bucket, Prefix=prefix, MaxKeys=1)
    require_denied(reader.list_object_versions, "v2 reader unscoped object version list",
                   Bucket=candidate_bucket, MaxKeys=1)
    print("PASS: legacy cannot read v2 state; version lists are limited to the v2 reader and allowed prefixes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, type=endpoint_url)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--region", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--known-key", type=fixture_key)
    mode.add_argument("--versioned-bucket", help="dedicated v2 bucket on the configured endpoint")
    parser.add_argument("--profile", help="local SDK profile for the legacy dev product account")
    parser.add_argument("--v2-writer-profile", help="local SDK profile for the v2 quarantine writer")
    parser.add_argument("--v2-reader-profile", help="local SDK profile for the v2 retention reader")
    parser.add_argument("--ca-bundle", help="CA bundle used to verify the configured endpoint")
    args = parser.parse_args()
    v2_profiles = (args.v2_writer_profile, args.v2_reader_profile)
    if args.versioned_bucket is not None:
        if not args.versioned_bucket.strip():
            parser.error("--versioned-bucket must be nonempty")
        if args.bucket == args.versioned_bucket:
            parser.error("the v2 bucket must be distinct from the legacy bucket")
        if not all(v2_profiles):
            parser.error("--versioned-bucket requires both v2 profiles")
        if len({args.profile, *v2_profiles}) != 3:
            parser.error("use separate profiles for the legacy account, v2 writer and v2 reader")
    elif any(v2_profiles):
        parser.error("v2 profiles require --versioned-bucket")

    if args.profile is None and not all(os.getenv(key) for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")):
        parser.error("supply the dev product account through an explicit profile or standard AWS environment variables")

    try:
        config = Config(proxies={}, connect_timeout=3, read_timeout=10,
                        retries={"total_max_attempts": 1}, signature_version="s3v4",
                        s3={"addressing_style": "path"})
        with ExitStack() as stack:
            def open_client(profile):
                session = boto3.Session(profile_name=profile)
                return stack.enter_context(closing(session.client(
                    "s3", endpoint_url=args.endpoint, region_name=args.region,
                    verify=args.ca_bundle or True, config=config,
                )))

            legacy = open_client(args.profile)
            if args.versioned_bucket is not None:
                writer = open_client(args.v2_writer_profile)
                reader = open_client(args.v2_reader_profile)
                check_versioned_access(legacy, writer, reader, args.bucket, args.versioned_bucket)
            else:
                check_access(legacy, args.bucket, args.known_key)
    except PreflightError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    except (BotoCoreError, ClientError, OSError):
        # SDK diagnostics can embed endpoint, key and authorization details.
        print("FAIL: could not complete the bucket or fixture lookup with the configured credentials and TLS",
              file=sys.stderr)
        return 1
    print("PASS: read access preflight complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
