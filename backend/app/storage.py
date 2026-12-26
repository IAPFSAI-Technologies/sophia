"""Neon Object Storage adapter for encrypted call recordings.

Uses the branch-scoped S3 credentials injected by `neon deploy`.
The database stores only object keys; recordings remain private and encrypted
with the application's DATA_KEY before upload.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import boto3
from botocore.config import Config as BotoConfig


def configured() -> bool:
    return all(os.getenv(k) for k in (
        "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_ENDPOINT_URL_S3", "AWS_REGION"
    )) and bool(os.getenv("NEON_STORAGE_BUCKET", "sophia-recordings"))


@lru_cache
def client():
    if not configured():
        raise RuntimeError("Neon Object Storage is not configured; set the AWS_* variables from neon env pull")
    return boto3.client(
        "s3",
        endpoint_url=os.environ["AWS_ENDPOINT_URL_S3"],
        region_name=os.environ["AWS_REGION"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        config=BotoConfig(s3={"addressing_style": "path"}, signature_version="s3v4"),
    )


def bucket() -> str:
    return os.getenv("NEON_STORAGE_BUCKET", "sophia-recordings")


def check_storage() -> None:
    client().head_bucket(Bucket=bucket())


def put_recording(key: str, encrypted_bytes: bytes) -> None:
    client().put_object(
        Bucket=bucket(), Key=f"recordings/{key}", Body=encrypted_bytes,
        ContentType="application/octet-stream",
        ServerSideEncryption="AES256",
    )


def get_recording(key: str) -> bytes:
    response = client().get_object(Bucket=bucket(), Key=f"recordings/{key}")
    try:
        return response["Body"].read()
    finally:
        response["Body"].close()
