"""Envelope encryption for broker passwords + app-level sealing for TOTP secrets.

Broker passwords: AES-256-GCM with a fresh per-secret data key; the data key is wrapped
by a KMS (AWS KMS in prod, local master key in dev). The `context` (e.g. "account:<id>")
is bound as AAD / encryption context so a blob cannot be swapped between rows.

`allow_decrypt` is False in the PUBLIC API process: it can encrypt but never decrypt.
In production enforce this with IAM too (public role: kms:Encrypt only).
"""
import base64
import json
import os
from functools import lru_cache

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import get_settings


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _unb64(s: str) -> bytes:
    return base64.b64decode(s)


class LocalKMS:
    def __init__(self, master_b64: str, allow_decrypt: bool):
        key = _unb64(master_b64)
        if len(key) != 32:
            raise ValueError("LOCAL_KMS_MASTER_KEY must be base64 of 32 bytes")
        self._aead = AESGCM(key)
        self.allow_decrypt = allow_decrypt

    def wrap(self, data_key: bytes, context: str) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aead.encrypt(nonce, data_key, context.encode())

    def unwrap(self, wrapped: bytes, context: str) -> bytes:
        if not self.allow_decrypt:
            raise PermissionError("decrypt is not permitted in this process")
        return self._aead.decrypt(wrapped[:12], wrapped[12:], context.encode())


class AwsKMS:
    def __init__(self, key_id: str, allow_decrypt: bool):
        import boto3  # lazy import

        self.client = boto3.client("kms")
        self.key_id = key_id
        self.allow_decrypt = allow_decrypt

    def wrap(self, data_key: bytes, context: str) -> bytes:
        r = self.client.encrypt(KeyId=self.key_id, Plaintext=data_key,
                                EncryptionContext={"ctx": context})
        return r["CiphertextBlob"]

    def unwrap(self, wrapped: bytes, context: str) -> bytes:
        if not self.allow_decrypt:
            raise PermissionError("decrypt is not permitted in this process")
        r = self.client.decrypt(CiphertextBlob=wrapped, KeyId=self.key_id,
                                EncryptionContext={"ctx": context})
        return r["Plaintext"]


@lru_cache
def get_kms():
    s = get_settings()
    allow = s.app_role in ("internal", "all")
    if s.kms_backend == "aws":
        return AwsKMS(s.aws_kms_key_id, allow)
    return LocalKMS(s.local_kms_master_key, allow)


def encrypt_secret(plaintext: str, context: str) -> str:
    data_key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ct = AESGCM(data_key).encrypt(nonce, plaintext.encode(), context.encode())
    wrapped = get_kms().wrap(data_key, context)
    return "v1." + _b64(json.dumps({"w": _b64(wrapped), "n": _b64(nonce), "c": _b64(ct)}).encode())


def decrypt_secret(blob: str, context: str) -> str:
    if not blob.startswith("v1."):
        raise ValueError("unknown blob version")
    d = json.loads(_unb64(blob[3:]))
    data_key = get_kms().unwrap(_unb64(d["w"]), context)
    return AESGCM(data_key).decrypt(_unb64(d["n"]), _unb64(d["c"]), context.encode()).decode()


# ---- app-level sealing (TOTP secrets; the public API must be able to open these) ----
@lru_cache
def _app_aead() -> AESGCM:
    key = _unb64(get_settings().data_enc_key)
    if len(key) != 32:
        raise ValueError("DATA_ENC_KEY must be base64 of 32 bytes")
    return AESGCM(key)


def seal_app(plaintext: str, context: str) -> str:
    nonce = os.urandom(12)
    return _b64(nonce + _app_aead().encrypt(nonce, plaintext.encode(), context.encode()))


def open_app(blob: str, context: str) -> str:
    raw = _unb64(blob)
    return _app_aead().decrypt(raw[:12], raw[12:], context.encode()).decode()
