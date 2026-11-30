"""Unit tests for the Delta signature scheme.

Runs offline: no network, no credentials.
    python -m pytest delta/tests -q
"""
from __future__ import annotations

import hashlib
import hmac

from delta.client import DeltaClient


def test_signature_matches_reference_hmac():
    client = DeltaClient(api_key="key", api_secret="secret", base_url="http://x")
    sig = client._signature("GET", "/v2/wallet/balances", "", "", "1700000000")
    expected = hmac.new(
        b"secret",
        b"GET" + b"1700000000" + b"/v2/wallet/balances" + b"" + b"",
        hashlib.sha256,
    ).hexdigest()
    assert sig == expected
    assert len(sig) == 64


def test_signature_includes_query_and_body():
    client = DeltaClient(api_key="k", api_secret="s", base_url="http://x")
    a = client._signature("GET", "/v2/orders", "?product_id=1", "", "1700000000")
    b = client._signature("GET", "/v2/orders", "?product_id=2", "", "1700000000")
    c = client._signature("POST", "/v2/orders", "", '{"size":1}', "1700000000")
    assert a != b, "query string must affect the signature"
    assert a != c, "body must affect the signature"


def test_signature_is_method_sensitive():
    client = DeltaClient(api_key="k", api_secret="s", base_url="http://x")
    get = client._signature("GET", "/v2/orders", "", "", "1700000000")
    post = client._signature("POST", "/v2/orders", "", "", "1700000000")
    assert get != post


def test_signed_request_without_credentials_raises():
    client = DeltaClient(base_url="http://x")
    try:
        client.balances()
    except Exception as exc:  # DeltaError
        assert "DELTA_API_KEY" in str(exc)
    else:
        raise AssertionError("expected an error when credentials are missing")
