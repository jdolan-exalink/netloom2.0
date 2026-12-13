"""AD-provisioned accounts must never sign in locally with an empty password."""
import pytest

from app.models.server_config import ServerConfig
from app.models.user import User
from app.services import ad_service
from app.services.auth_service import (
    NO_LOCAL_PASSWORD,
    authenticate_user,
    hash_password,
    lock_blank_ad_passwords,
    verify_password,
)


def test_empty_password_never_verifies():
    assert verify_password("", hash_password("")) is False
    assert verify_password("", NO_LOCAL_PASSWORD) is False
    assert verify_password("anything", NO_LOCAL_PASSWORD) is False


def test_startup_locks_blank_hashes_left_by_older_versions(db):
    legacy = User(username="maria", password_hash=hash_password(""), auth_source="ad", is_admin=True)
    real = User(username="pedro", password_hash=hash_password("clave-local-1"), auth_source="ad")
    db.add_all([legacy, real])
    db.commit()

    assert lock_blank_ad_passwords(db) == 1
    db.refresh(legacy)
    db.refresh(real)
    assert legacy.password_hash == NO_LOCAL_PASSWORD
    assert verify_password("clave-local-1", real.password_hash)  # a real local password is kept
    assert lock_blank_ad_passwords(db) == 0


@pytest.fixture
def ad_down(db, monkeypatch):
    db.add(ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16",
                        endpoint="vpn", ad_enabled=True))
    db.add(User(username="maria", password_hash=hash_password(""), auth_source="ad", is_admin=True,
                must_change_password=False))
    db.commit()
    lock_blank_ad_passwords(db)

    def fail(*args, **kwargs):
        raise ad_service.ADAuthenticationError("AD unreachable")

    monkeypatch.setattr(ad_service, "authenticate_ad", fail)


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/v1/client/login"])
@pytest.mark.parametrize("password", ["", " ", "x"])
def test_ad_user_cannot_fall_back_to_a_blank_local_password(client, db, ad_down, path, password):
    r = client.post(path, json={"username": "maria", "password": password})
    assert r.status_code in (401, 422), r.text
    assert authenticate_user(db, "maria", "") is None
