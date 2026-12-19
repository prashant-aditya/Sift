"""Supabase token verification: shared-secret (HS256) and public-key (ES256)."""

from __future__ import annotations

import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from jwt.exceptions import PyJWKClientError

from app.api import tokens
from app.api.tokens import decode_supabase_token

SUPABASE_URL = "https://abc123.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"


@pytest.fixture()
def ec_key():
    return ec.generate_private_key(ec.SECP256R1())


@pytest.fixture(autouse=True)
def _clear_jwks_clients():
    tokens._jwks_clients.clear()
    yield
    tokens._jwks_clients.clear()


def _es256(key, **claims) -> str:
    payload = {
        "sub": "user-1",
        "aud": "authenticated",
        "iss": ISSUER,
        "exp": int(time.time()) + 600,
        **claims,
    }
    return jwt.encode(payload, key, algorithm="ES256", headers={"kid": "k1"})


def _serve_key(monkeypatch, key, *, fail: Exception | None = None) -> list[str]:
    """Replace the JWKS client with one that returns ``key``'s public half."""
    calls: list[str] = []

    class FakeClient:
        def __init__(self, url: str, **_kwargs):
            calls.append(url)

        def get_signing_key_from_jwt(self, _token: str):
            if fail is not None:
                raise fail
            return SimpleNamespace(key=key.public_key())

    monkeypatch.setattr(tokens, "PyJWKClient", FakeClient)
    return calls


def _settings(monkeypatch, **env: str) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)


async def _status(token: str) -> tuple[int, str]:
    with pytest.raises(HTTPException) as exc:
        await decode_supabase_token(token)
    return exc.value.status_code, str(exc.value.detail)


class TestAsymmetric:
    async def test_accepts_a_token_signed_with_the_project_key(
        self, monkeypatch, ec_key
    ):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL)
        calls = _serve_key(monkeypatch, ec_key)
        payload = await decode_supabase_token(_es256(ec_key))
        assert payload["sub"] == "user-1"
        assert calls == [f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json"]

    async def test_trailing_slash_in_url_is_ignored(self, monkeypatch, ec_key):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL + "/")
        _serve_key(monkeypatch, ec_key)
        assert (await decode_supabase_token(_es256(ec_key)))["sub"] == "user-1"

    async def test_rejects_a_token_signed_with_another_key(self, monkeypatch, ec_key):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL)
        _serve_key(monkeypatch, ec_key)
        other = ec.generate_private_key(ec.SECP256R1())
        assert await _status(_es256(other)) == (401, "Invalid token")

    async def test_rejects_an_expired_token(self, monkeypatch, ec_key):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL)
        _serve_key(monkeypatch, ec_key)
        token = _es256(ec_key, exp=int(time.time()) - 10)
        assert await _status(token) == (401, "Token expired")

    async def test_rejects_a_token_from_another_project(self, monkeypatch, ec_key):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL)
        _serve_key(monkeypatch, ec_key)
        token = _es256(ec_key, iss="https://other.supabase.co/auth/v1")
        assert await _status(token) == (401, "Invalid token")

    async def test_rejects_the_wrong_audience(self, monkeypatch, ec_key):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL)
        _serve_key(monkeypatch, ec_key)
        assert await _status(_es256(ec_key, aud="anon-role")) == (
            401,
            "Invalid token",
        )

    async def test_accepts_an_audience_list(self, monkeypatch, ec_key):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL)
        _serve_key(monkeypatch, ec_key)
        token = _es256(ec_key, aud=["authenticated", "other"])
        assert (await decode_supabase_token(token))["sub"] == "user-1"

    async def test_unknown_key_id_is_unauthorized(self, monkeypatch, ec_key):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL)
        _serve_key(
            monkeypatch,
            ec_key,
            fail=PyJWKClientError('Unable to find a signing key that matches: "k1"'),
        )
        assert await _status(_es256(ec_key)) == (401, "Invalid token")

    async def test_unreachable_key_server_is_a_503(self, monkeypatch, ec_key):
        _settings(monkeypatch, SUPABASE_URL=SUPABASE_URL)
        _serve_key(
            monkeypatch,
            ec_key,
            fail=PyJWKClientError("Fail to fetch data from the url"),
        )
        status, detail = await _status(_es256(ec_key))
        assert status == 503
        assert "signing keys" in detail

    async def test_missing_supabase_url_is_a_503(self, monkeypatch, ec_key):
        _serve_key(monkeypatch, ec_key)
        status, detail = await _status(_es256(ec_key))
        assert status == 503
        assert "SUPABASE_URL" in detail


class TestSharedSecret:
    def _hs256(self, secret: str = "s3cret", **claims) -> str:
        payload = {"sub": "user-2", "exp": int(time.time()) + 600, **claims}
        return jwt.encode(payload, secret, algorithm="HS256")

    async def test_accepts_a_token_signed_with_the_secret(self, monkeypatch):
        _settings(monkeypatch, SUPABASE_JWT_SECRET="s3cret")
        assert (await decode_supabase_token(self._hs256()))["sub"] == "user-2"

    async def test_accepts_supabase_style_audience(self, monkeypatch):
        _settings(monkeypatch, SUPABASE_JWT_SECRET="s3cret")
        token = self._hs256(aud="authenticated")
        assert (await decode_supabase_token(token))["sub"] == "user-2"

    async def test_rejects_the_wrong_secret(self, monkeypatch):
        _settings(monkeypatch, SUPABASE_JWT_SECRET="s3cret")
        assert await _status(self._hs256("different")) == (401, "Invalid token")

    async def test_rejects_an_expired_token(self, monkeypatch):
        _settings(monkeypatch, SUPABASE_JWT_SECRET="s3cret")
        token = self._hs256(exp=int(time.time()) - 10)
        assert await _status(token) == (401, "Token expired")

    async def test_secret_not_configured_is_a_503(self):
        status, detail = await _status(self._hs256())
        assert status == 503
        assert "not configured" in detail


class TestMalformed:
    @pytest.mark.parametrize("token", ["not-a-jwt", "a.b.c", ""])
    async def test_garbage_is_unauthorized(self, token):
        assert await _status(token) == (401, "Invalid token")

    async def test_unsigned_token_is_rejected(self, monkeypatch):
        _settings(monkeypatch, SUPABASE_JWT_SECRET="s3cret", SUPABASE_URL=SUPABASE_URL)
        token = jwt.encode({"sub": "x"}, key="", algorithm="none")
        assert await _status(token) == (401, "Invalid token")
