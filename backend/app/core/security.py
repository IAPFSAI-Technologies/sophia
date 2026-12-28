"""Encryption, passwords, sign-in cookies and short-lived recording links."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import ROOT, config

_hasher = PasswordHasher()


@lru_cache
def _key() -> bytes:
    if config().data_key:
        return config().data_key.encode()
    if not config().database_url.startswith("sqlite"):
        raise RuntimeError("Set DATA_KEY: data in a shared database must not depend on a local key file")
    path = ROOT / "data" / ".local-key"  # laptop demo only
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    except FileExistsError:
        pass
    return path.read_bytes()


@lru_cache
def _fernet() -> Fernet:
    return Fernet(_key())


def validate_encryption_key() -> None:
    _fernet()


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt_bytes(data: bytes) -> bytes:
    return _fernet().decrypt(data)


def normalise_phone(raw: str) -> str | None:
    """Indian mobile to +91XXXXXXXXXX, or None."""
    digits = re.sub(r"[\s\-().]", "", raw or "")
    match = re.fullmatch(r"(?:\+?91|0)?([6-9]\d{9})", digits)
    return f"+91{match[1]}" if match else None


def phone_hash(phone: str) -> str:
    """Keyed, so the 10-digit space cannot be brute-forced from a database copy."""
    return hmac.new(_key(), phone.encode(), hashlib.sha256).hexdigest()


def mask(last4: str) -> str:
    return f"XXXXXX{last4}"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


_DUMMY = _hasher.hash("no such user")


def check_password(stored: str | None, password: str) -> bool:
    try:
        return _hasher.verify(stored or _DUMMY, password) and stored is not None
    except (VerifyMismatchError, InvalidHashError):
        return False


def sign(purpose: str, data: dict) -> str:
    return _fernet().encrypt(json.dumps({"p": purpose, **data}).encode()).decode()


def unsign(purpose: str, token: str, max_age: int) -> dict | None:
    try:
        data = json.loads(_fernet().decrypt(token.encode(), ttl=max_age))
    except (InvalidToken, ValueError):
        return None
    return data if data.pop("p", None) == purpose else None
