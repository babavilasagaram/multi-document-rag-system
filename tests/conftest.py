import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def signed_token(monkeypatch):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from app.api import auth

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(auth.settings, "google_client_id", "test.apps.googleusercontent.com")
    monkeypatch.setattr(auth.keys, "get_signing_key", Mock(return_value=SimpleNamespace(key=key.public_key())))

    def issue(subject, **overrides):
        now = int(time.time())
        claims = dict(iss="https://accounts.google.com", sub=subject, aud=auth.settings.google_client_id,
                      iat=now, exp=now + 3600)
        claims.update(overrides)
        token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "local-test"})
        return {"Authorization": "Bearer " + token}

    return issue


@pytest.fixture
def authenticated_client(monkeypatch):
    from app.api import auth, main
    monkeypatch.setattr(auth.settings, "google_client_id", "test.apps.googleusercontent.com")
    monkeypatch.setitem(main.app.dependency_overrides, auth.current_owner, lambda: "123")
