from __future__ import annotations

from app.core import storage


def test_native_aws_s3_uses_instance_role_without_static_keys(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_S3_BUCKET", "sophia-private")
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_ENDPOINT_URL_S3"):
        monkeypatch.delenv(key, raising=False)

    assert storage.configured()
    captured = {}
    class FakeS3:
        def head_bucket(self, **kwargs):
            captured["head"] = kwargs
        def put_object(self, **kwargs):
            captured["put"] = kwargs
        def get_object(self, **kwargs):
            class Body:
                def read(self):
                    return b"encrypted"
                def close(self):
                    pass
            return {"Body": Body()}

    def fake_client(service, **kwargs):
        captured["service"] = service
        captured["client_kwargs"] = kwargs
        return FakeS3()

    monkeypatch.setattr(storage.boto3, "client", fake_client)
    storage.client.cache_clear()
    try:
        storage.check_storage()
        storage.put_recording("call.ogg.enc", b"ciphertext")
        assert storage.get_recording("call.ogg.enc") == b"encrypted"
    finally:
        storage.client.cache_clear()

    assert captured["service"] == "s3"
    assert captured["client_kwargs"]["region_name"] == "ap-south-1"
    assert "aws_access_key_id" not in captured["client_kwargs"]
    assert captured["put"]["Bucket"] == "sophia-private"
    assert captured["put"]["ServerSideEncryption"] == "AES256"


def test_legacy_s3_compatible_storage_still_supported(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://objects.example.test")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "legacy-access")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "legacy-secret")
    monkeypatch.delenv("AWS_S3_BUCKET", raising=False)
    monkeypatch.setenv("NEON_STORAGE_BUCKET", "legacy-bucket")

    assert storage.configured()
    assert storage.bucket() == "legacy-bucket"
