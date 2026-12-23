import pytest
from fastapi.testclient import TestClient

from app.api import auth, main

client = TestClient(main.app)


@pytest.mark.parametrize("method,path,kwargs", [
    ("GET", "/auth/me", {}),
    ("GET", "/documents", {}),
    ("GET", "/documents/1/versions", {}),
    ("POST", "/documents/upload", {"files": {"file": ("doc.pdf", b"invalid")}}),
    ("POST", "/documents/1/versions?expected_version=1", {"files": {"file": ("doc.pdf", b"invalid")}}),
    ("POST", "/query", {"json": {"question": "private"}}),
])
def test_auth_required(method, path, kwargs, signed_token):
    response = client.request(method, path, **kwargs)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_token_validation(signed_token, monkeypatch):
    valid = signed_token("123")
    me = client.get("/auth/me", headers=valid)
    assert me.json()["sub"] == "123" and me.headers["cache-control"] == "no-store"
    for claims in ({"aud": "other"}, {"iss": "other"}, {"exp": 1}, {"azp": "other"}, {"iat": 9999999999}):
        assert client.get("/auth/me", headers=signed_token("123", **claims)).status_code == 401
    for headers in (signed_token(""), {"Authorization": "Bearer malformed"},
                    {"Authorization": valid["Authorization"][:-8] + "AAAAAAAA"}):
        assert client.get("/auth/me", headers=headers).status_code == 401
    monkeypatch.setattr(auth.settings, "google_client_id", "")
    assert client.get("/documents", headers=valid).status_code == 503
