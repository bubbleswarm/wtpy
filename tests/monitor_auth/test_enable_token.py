"""End-to-end offline tests for WtMonSvr.enable_token and the token it signs.

enable_token used to default to a 13 byte seckey ("WtMonSvr@2021"), but AES only
accepts 16/24/32 byte keys, so with the default configuration /mgr/login could never
sign a token: AES_Encrypt raised ValueError straight out of pycryptodome.  The default
is now the explicit 16 byte DEFAULT_TOKEN_SECKEY.  Explicit operator keys of 16/24/32
bytes keep working unchanged, and a bad key length fails inside enable_token with a
clear error instead of surfacing later as a login-time crash.
"""

from __future__ import annotations

import importlib
import json

import pytest

pytest.importorskip("Crypto.Cipher.AES")

monitor = importlib.import_module("wtpy.monitor.WtMonSvr")

LEGACY_DEFAULT = "WtMonSvr@2021"  # 13 bytes: rejected by AES, the historical default
DEFAULT_KEY = "WtMonSvr@2021###"  # 16 bytes

FAR_FUTURE = "2999.01.01 00:00:00"

KEY_16 = "0123456789abcdef"
KEY_24 = "0123456789abcdef01234567"
KEY_32 = "0123456789abcdef0123456789abcdef"


class FakeRequest(dict):
    """Minimal stand-in for a starlette Request; check_auth only reads the session."""

    client = type("Client", (), {"host": "127.0.0.1"})()


def login_payload(**overrides):
    """The payload /mgr/login dumps into the token."""
    data = {
        "loginid": "admin",
        "role": "admin",
        "logintime": "2026/01/01 00:00:00",
        "expiretime": FAR_FUTURE,
        "products": ["G1"],
        "loginip": "127.0.0.1",
    }
    data.update(overrides)
    return data


def a_server():
    """A WtMonSvr without __init__; enable_token only touches its own two attributes."""
    svr = object.__new__(monitor.WtMonSvr)
    svr.__sec_key__ = ""
    svr.__token_enabled__ = False
    return svr


def active_key(svr):
    return getattr(svr, "__sec_key__")


def auth(svr, token):
    return monitor.check_auth(FakeRequest(session={}), token, active_key(svr))


def sign(key, payload=None):
    return monitor.AES_Encrypt(key, json.dumps(login_payload() if payload is None else payload))


def test_default_key_is_an_explicit_16_byte_value():
    assert monitor.DEFAULT_TOKEN_SECKEY == DEFAULT_KEY
    assert len(monitor.DEFAULT_TOKEN_SECKEY.encode("utf8")) == 16
    assert monitor.DEFAULT_TOKEN_SECKEY != LEGACY_DEFAULT


def test_enable_token_default_signs_a_token_that_authenticates_end_to_end():
    svr = a_server()

    svr.enable_token()

    assert getattr(svr, "__token_enabled__") is True
    assert active_key(svr) == monitor.DEFAULT_TOKEN_SECKEY

    token = sign(active_key(svr))

    # the default key really produces a decryptable JSON object, not just ciphertext
    decoded = monitor.AES_Decrypt(active_key(svr), token)
    payload = json.loads(decoded)
    assert isinstance(payload, dict)
    assert payload["loginid"] == "admin"

    ok, info = auth(svr, token)
    assert ok is True
    assert info["loginid"] == "admin"
    assert info["role"] == "admin"


def test_default_key_rejects_a_token_signed_with_another_16_byte_key():
    svr = a_server()
    svr.enable_token()

    ok, info = auth(svr, sign(KEY_16))

    assert ok is False
    assert info == {"result": -999, "message": "请先登录"}


def test_the_old_13_byte_default_could_never_sign_a_token():
    """Documents why nobody can hold a token signed with the old default key."""
    with pytest.raises(ValueError):
        monitor.AES_Encrypt(LEGACY_DEFAULT, json.dumps(login_payload()))


@pytest.mark.parametrize("key", [KEY_16, KEY_24, KEY_32])
def test_explicit_keys_of_valid_length_are_kept_and_work_end_to_end(key):
    svr = a_server()

    svr.enable_token(seckey=key)

    assert active_key(svr) == key
    ok, info = auth(svr, sign(key))
    assert ok is True
    assert info["loginid"] == "admin"

    other = KEY_32 if key != KEY_32 else KEY_24
    ok, info = auth(svr, sign(other))
    assert ok is False
    assert info["result"] == -999


def test_utf8_multibyte_key_with_valid_byte_length_works():
    key = "密钥密钥密钥密钥"  # 8 characters, 24 UTF-8 bytes, exactly what AES_Encrypt encodes
    assert len(key.encode("utf8")) == 24
    svr = a_server()

    svr.enable_token(seckey=key)

    assert active_key(svr) == key
    ok, _ = auth(svr, sign(key))
    assert ok is True


@pytest.mark.parametrize(
    "key",
    ["", "a" * 15, LEGACY_DEFAULT, "a" * 17, "a" * 31, "a" * 33, "a" * 64],
)
def test_enable_token_rejects_invalid_key_lengths_with_a_clear_error(key):
    svr = a_server()

    with pytest.raises(ValueError) as excinfo:
        svr.enable_token(seckey=key)

    message = str(excinfo.value)
    assert "16/24/32" in message
    assert str(len(key.encode("utf8"))) in message
    # a rejected key must not be installed and must not enable token auth
    assert getattr(svr, "__token_enabled__") is False
    assert active_key(svr) == ""


@pytest.mark.parametrize("key", [None, 16, b"0123456789abcdef", ["x" * 16]])
def test_enable_token_rejects_non_str_keys(key):
    svr = a_server()

    with pytest.raises(ValueError) as excinfo:
        svr.enable_token(seckey=key)

    assert "str" in str(excinfo.value)
    assert getattr(svr, "__token_enabled__") is False


def test_enable_token_rejects_a_key_that_cannot_be_utf8_encoded():
    svr = a_server()

    with pytest.raises(ValueError) as excinfo:
        svr.enable_token(seckey="\ud800" * 16)

    assert "UTF-8" in str(excinfo.value)
    assert getattr(svr, "__token_enabled__") is False


def test_invalid_key_error_does_not_leak_the_key():
    secret = "s3cret-material-15"

    with pytest.raises(ValueError) as excinfo:
        a_server().enable_token(seckey=secret)

    assert secret not in str(excinfo.value)
