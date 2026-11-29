"""Regression tests for wtpy.monitor.WtMonSvr.check_auth token handling.

The token branch used to pass the JSON string returned by AES_Decrypt straight into
tokeninfo["expiretime"], so every legitimate token raised TypeError and the
token-protected endpoints answered HTTP 500.  The token is AES-CBC encrypted with no
MAC, so check_auth has to fail closed: undecodable ciphertext, invalid JSON,
non-object payloads and structurally broken payloads are all rejected without
leaking the plaintext or the exception text.
"""

from __future__ import annotations

import base64
import importlib
import json

import pytest

pytest.importorskip("Crypto.Cipher.AES")

monitor = importlib.import_module("wtpy.monitor.WtMonSvr")

# AES accepts only 16/24/32 byte keys, so the tests pin explicit valid keys.
KEY = "unit-test-key-16"
OTHER_KEY = "unit-test-key-17"

FAR_FUTURE = "2999.01.01 00:00:00"
LONG_PAST = "2000.01.01 00:00:00"

LOGIN_MESSAGE = "请先登录"
TIMEOUT_MESSAGE = "登录已超时，请重新登录"


class FakeRequest(dict):
    """Minimal stand-in for a starlette Request; check_auth only reads the session."""

    client = type("Client", (), {"host": "127.0.0.1"})()


def token_payload(**overrides):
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


def mint(payload, key=KEY, raw=None):
    return monitor.AES_Encrypt(key, json.dumps(payload) if raw is None else raw)


def check(token=None, seckey=KEY, session=None):
    return monitor.check_auth(FakeRequest(session={} if session is None else session), token, seckey)


def assert_rejected(result, message=LOGIN_MESSAGE):
    ok, info = result
    assert ok is False
    assert info == {"result": -999, "message": message}


def test_valid_token_authenticates_and_keeps_claims():
    token = mint(token_payload())

    ok, info = check(token)

    assert ok is True
    assert info["loginid"] == "admin"
    assert info["role"] == "admin"
    assert info["products"] == ["G1"]
    assert info["expiretime"] == FAR_FUTURE


def test_valid_token_payload_really_is_a_json_object():
    token = mint(token_payload())

    decoded = monitor.AES_Decrypt(KEY, token)

    assert isinstance(decoded, str)
    assert isinstance(json.loads(decoded), dict)


def test_expired_token_is_rejected_as_timeout():
    token = mint(token_payload(expiretime=LONG_PAST))

    assert_rejected(check(token), TIMEOUT_MESSAGE)


def test_token_minted_with_another_key_is_rejected():
    token = mint(token_payload(), OTHER_KEY)

    assert_rejected(check(token))


def test_malformed_base64_token_is_rejected_without_raising():
    assert_rejected(check("not-base64!!!"))


def test_ciphertext_with_an_illegal_length_is_rejected():
    token = base64.b64encode(b"short").decode("ascii")

    assert_rejected(check(token))


def test_plaintext_that_is_not_json_is_rejected():
    token = mint(None, raw="this is not a json payload")

    assert_rejected(check(token))


def test_tampered_ciphertext_is_rejected():
    raw = bytearray(base64.b64decode(mint(token_payload())))
    raw[0] ^= 0x01  # flips the first plaintext byte: "{" -> "|"

    assert_rejected(check(base64.b64encode(bytes(raw)).decode("ascii")))


@pytest.mark.parametrize("raw", ['[{"loginid": "admin"}]', '"admin"', "123", "null", "true"])
def test_json_payload_that_is_not_an_object_is_rejected(raw):
    assert_rejected(check(mint(None, raw=raw)))


@pytest.mark.parametrize("field", ["loginid", "role", "expiretime", "products"])
def test_payload_missing_a_required_claim_is_rejected(field):
    data = token_payload()
    data.pop(field)

    assert_rejected(check(mint(data)))


@pytest.mark.parametrize(
    "overrides",
    [
        {"loginid": 1},
        {"loginid": ""},
        {"role": None},
        {"role": 1},
        {"products": 123},
        {"products": None},
        {"products": {"G1": True}},
        {"expiretime": 123},
    ],
)
def test_payload_with_an_invalid_claim_type_is_rejected(overrides):
    assert_rejected(check(mint(token_payload(**overrides))))


def test_builtin_superman_token_with_string_products_authenticates():
    """/mgr/login gives the builtin superman products="" (DataMgr.get_user)."""
    token = mint(token_payload(role="superman", products=""))

    ok, info = check(token)

    assert ok is True
    assert info["role"] == "superman"
    assert info["products"] == ""


def test_token_of_a_user_without_a_role_authenticates_without_privileges():
    token = mint(token_payload(role=""))

    ok, info = check(token)

    assert ok is True
    assert info["role"] == ""  # admin endpoints compare the role, so no privilege is gained


@pytest.mark.parametrize(
    "value",
    ["9", "9999", "", "2999-01-01 00:00:00", "2999.13.01 00:00:00", "2999.01.01"],
)
def test_payload_with_an_unparsable_expiretime_is_rejected(value):
    assert_rejected(check(mint(token_payload(expiretime=value))))


@pytest.mark.parametrize("token", ["", "中文", "A" * 4096])
def test_unusable_token_string_is_rejected(token):
    assert_rejected(check(token))


def test_empty_seckey_is_rejected():
    token = mint(token_payload())

    assert_rejected(check(token, seckey=""))


def test_bad_token_does_not_fall_back_to_a_valid_session():
    session = {"tokeninfo": token_payload()}

    assert_rejected(check("not-base64!!!", session=session))


@pytest.mark.parametrize("token", ["not-base64!!!", "中文", "A" * 64])
def test_rejection_does_not_leak_token_key_or_exception_text(token):
    ok, info = check(token)

    assert ok is False
    assert set(info) == {"result", "message"}
    blob = json.dumps(info, ensure_ascii=False)
    assert token not in blob
    assert KEY not in blob
    assert "Traceback" not in blob
    assert "base64" not in blob.lower()


def test_session_login_without_a_token_still_works():
    ok, info = monitor.check_auth(FakeRequest(session={"tokeninfo": token_payload()}))

    assert ok is True
    assert info["loginid"] == "admin"


def test_missing_session_login_is_rejected():
    assert_rejected(monitor.check_auth(FakeRequest(session={})))


def test_expired_session_login_is_rejected():
    session = {"tokeninfo": token_payload(expiretime=LONG_PAST)}

    assert_rejected(monitor.check_auth(FakeRequest(session=session)), TIMEOUT_MESSAGE)
