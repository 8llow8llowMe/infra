#!/usr/bin/env python3
"""Check the product account's read access using a known dev quarantine fixture."""

import argparse
from contextlib import closing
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, type=endpoint_url)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--known-key", required=True, type=fixture_key)
    parser.add_argument("--profile", help="local SDK profile for the dev product account")
    parser.add_argument("--ca-bundle", help="CA bundle used to verify the configured endpoint")
    args = parser.parse_args()
    if args.profile is None and not all(os.getenv(key) for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")):
        parser.error("supply the dev product account through an explicit profile or standard AWS environment variables")

    try:
        session = boto3.Session(profile_name=args.profile)
        config = Config(proxies={}, connect_timeout=3, read_timeout=10,
                        retries={"total_max_attempts": 1}, signature_version="s3v4",
                        s3={"addressing_style": "path"})
        with closing(session.client("s3", endpoint_url=args.endpoint, region_name=args.region,
                                    verify=args.ca_bundle or True, config=config)) as client:
            check_access(client, args.bucket, args.known_key)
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
