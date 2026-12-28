"""Private object storage for encrypted call recordings.

Supports native AWS S3 (preferred on EC2 via instance-role credentials) and
legacy S3-compatible storage. Never requires static AWS keys on AWS.
"""
from __future__ import annotations

import os
from functools import lru_cache

import boto3
from botocore.config import Config as BotoConfig


def bucket() -> str:
    return os.getenv("AWS_S3_BUCKET") or os.getenv("NEON_STORAGE_BUCKET", "sophia-recordings")


def configured() -> bool:
    # Native AWS S3 uses the EC2 instance profile / default boto3 credential chain.
    native_s3 = bool(os.getenv("AWS_S3_BUCKET") and os.getenv("AWS_REGION"))
    legacy_s3 = all(os.getenv(k) for k in (
        "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_ENDPOINT_URL_S3", "AWS_REGION"
    ))
    return native_s3 or legacy_s3


@lru_cache
def client():
    if not configured():
        raise RuntimeError(
            "Object storage is not configured; set AWS_S3_BUCKET and AWS_REGION "
            "with an EC2 instance role, or configure the legacy S3-compatible variables"
        )
    endpoint = os.getenv("AWS_ENDPOINT_URL_S3")
    kwargs = {
        "region_name": os.getenv("AWS_REGION", "ap-south-1"),
        "config": BotoConfig(
            s3={"addressing_style": "path"} if endpoint else {},
            signature_version="s3v4",
            retries={"max_attempts": 5, "mode": "standard"},
        ),
    }
    # Explicit credentials are only used for the legacy S3-compatible provider.
    if endpoint:
        kwargs.update(
            endpoint_url=endpoint,
            aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        )
    return boto3.client("s3", **kwargs)


def check_storage() -> None:
    client().head_bucket(Bucket=bucket())


def put_recording(key: str, encrypted_bytes: bytes) -> None:
    client().put_object(
        Bucket=bucket(), Key=f"recordings/{key}", Body=encrypted_bytes,
        ContentType="application/octet-stream", ServerSideEncryption="AES256",
    )


def get_recording(key: str) -> bytes:
    response = client().get_object(Bucket=bucket(), Key=f"recordings/{key}")
    try:
        return response["Body"].read()
    finally:
        response["Body"].close()
