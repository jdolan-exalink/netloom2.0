from app.services.tenancy import OrgScope
"""Normal remote users must get a local login account in the control database."""
import pytest
from starlette.requests import Request

from app.models.user import User
from app.routers.users import create_user
from app.schemas.peer import RoadWarriorCreate
from app.schemas.user import UserCreateRequest
from app.services import peer_service, wg_service
from app.services.auth_service import hash_password, verify_password


@pytest.fixture(autouse=True)
def no_wg(monkeypatch):
    monkeypatch.setattr(wg_service, "apply_config", lambda db: None)


def _request() -> Request:
    return Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1234)})


def test_remote_user_creates_a_local_login_account(db):
    peer = peer_service.create_roadwarrior(
        db,
        RoadWarriorCreate(name="Juan iPhone", username="Juan", password="secret123"),
        created_by=1,
    )

    user = db.query(User).filter(User.username == "juan").one()
    assert peer.user_id == user.id
    assert user.auth_source == "local"
    assert user.is_admin is False
    assert user.must_change_password is True
    assert verify_password("secret123", user.password_hash)


def test_existing_local_user_is_linked_without_changing_its_password(db):
    user = User(username="ana", password_hash=hash_password("oldpassword"), is_admin=False)
    db.add(user)
    db.commit()

    peer = peer_service.create_roadwarrior(
        db,
        RoadWarriorCreate(name="Ana notebook", username="ANA"),
        created_by=1,
    )

    assert peer.user_id == user.id
    assert db.query(User).filter(User.username == "ana").count() == 1
    assert verify_password("oldpassword", user.password_hash)


def test_new_user_without_password_is_rejected(db):
    with pytest.raises(ValueError, match="contraseña"):
        peer_service.create_roadwarrior(
            db,
            RoadWarriorCreate(name="Sin clave", username="sinclave"),
            created_by=1,
        )

    assert db.query(User).filter(User.username == "sinclave").first() is None


def test_create_user_stores_the_login_in_lowercase(db):
    admin = User(username="root", password_hash="unused", is_admin=True, must_change_password=False)
    db.add(admin)
    db.commit()

    created = create_user(
        UserCreateRequest(username="Maria", password="secret123", password_confirm="secret123"),
        _request(),
        db,
        admin,
        OrgScope(admin, None),
    )

    assert created.username == "maria"
    assert verify_password("secret123", created.password_hash)


def test_admin_can_create_remote_user_that_then_logs_in(client, db, monkeypatch):
    """End-to-end: alta de usuario remoto + login local con esas credenciales."""
    from app.dependencies import require_admin
    from app.main import app

    admin = User(username="root", password_hash=hash_password("adminpass"), is_admin=True,
                 must_change_password=False)
    db.add(admin)
    db.commit()
    app.dependency_overrides[require_admin] = lambda: admin
    client.cookies.set("csrf_token", "t")
    client.headers["x-csrf-token"] = "t"
    try:
        created = client.post(
            "/api/peers/roadwarrior",
            json={"name": "Juan iPhone", "device_type": "ios", "tunnel_mode": "split",
                  "username": "Juan", "password": "secret123"},
        )
        assert created.status_code == 201, created.text
        assert created.json()["owner"] == "juan"

        # Device owners sign in through the client API, never the admin dashboard.
        login = client.post("/api/v1/client/login", json={"username": "juan", "password": "secret123"})
        assert login.status_code == 200, login.text
        assert login.json()["access_token"]
        dashboard = client.post("/api/auth/login", json={"username": "juan", "password": "secret123"})
        assert dashboard.status_code == 403
    finally:
        app.dependency_overrides.pop(require_admin, None)


def _all_group_id(db) -> int:
    from app.models.group import PeerGroup
    return db.query(PeerGroup).filter(PeerGroup.name == "All").one().id


def test_new_people_join_the_all_group_by_default(db):
    from app.models.user_group import UserGroup

    admin = User(username="root", password_hash="unused", is_admin=True, must_change_password=False)
    db.add(admin)
    db.commit()

    created = create_user(
        UserCreateRequest(username="Maria", password="secret123", password_confirm="secret123"),
        _request(),
        db,
        admin,
        OrgScope(admin, None),
    )

    memberships = db.query(UserGroup).filter(UserGroup.user_id == created.id).all()
    assert [m.group_id for m in memberships] == [_all_group_id(db)]


def test_remote_user_inherits_all_group_access(db):
    from app.models.user_group import UserGroup

    peer = peer_service.create_roadwarrior(
        db,
        RoadWarriorCreate(name="Juan iPhone", username="juan", password="secret123"),
        created_by=1,
    )

    memberships = db.query(UserGroup).filter(UserGroup.user_id == peer.user_id).all()
    assert [m.group_id for m in memberships] == [_all_group_id(db)]

    from app.services.membership import effective_groups
    assert _all_group_id(db) in effective_groups(db)[peer.id]


def test_disable_user_keeps_devices_but_takes_them_offline(db):
    from app.routers.users import disable_user, enable_user

    admin = User(username="root", password_hash="unused", is_admin=True, must_change_password=False)
    db.add(admin)
    db.commit()

    peer = peer_service.create_roadwarrior(
        db,
        RoadWarriorCreate(name="Juan iPhone", username="juan", password="secret123"),
        created_by=admin.id,
    )
    user = db.query(User).filter(User.username == "juan").one()

    disable_user(user.id, _request(), db, admin, OrgScope(admin, None))
    db.refresh(peer)
    assert peer.is_enabled is False
    assert db.query(User).filter(User.id == user.id).one().is_active is False
    # Nothing is deleted: the device and its account are still there.
    assert db.query(User).filter(User.id == user.id).count() == 1

    enable_user(user.id, _request(), db, admin, OrgScope(admin, None))
    db.refresh(peer)
    assert peer.is_enabled is True
    assert db.query(User).filter(User.id == user.id).one().is_active is True


def _make_group(db, name: str) -> int:
    from app.models.group import PeerGroup
    group = PeerGroup(name=name, description=f"{name} group")
    db.add(group)
    db.flush()
    return group.id


def test_chosen_groups_define_a_new_persons_access(db):
    """The wizard's group step must be honoured, including leaving All out."""
    from app.models.user_group import UserGroup
    from app.services.membership import effective_groups

    soporte = _make_group(db, "Soporte")

    peer = peer_service.create_roadwarrior(
        db,
        RoadWarriorCreate(name="Juan iPhone", username="juan", password="secret123", group_ids=[soporte]),
        created_by=1,
    )

    user = db.query(User).filter(User.username == "juan").one()
    memberships = db.query(UserGroup).filter(UserGroup.user_id == user.id).all()
    assert [m.group_id for m in memberships] == [soporte]
    assert effective_groups(db)[peer.id] == {soporte}


def test_enabling_a_user_leaves_devices_an_admin_switched_off(db):
    from datetime import datetime, timezone
    from app.routers.users import disable_user, enable_user

    admin = User(username="root", password_hash="unused", is_admin=True, must_change_password=False)
    db.add(admin)
    db.commit()
    phone = peer_service.create_roadwarrior(
        db, RoadWarriorCreate(name="Juan iPhone", username="juan", password="secret123"), created_by=admin.id
    )
    user = db.query(User).filter(User.username == "juan").one()
    laptop = peer_service.create_roadwarrior(
        db, RoadWarriorCreate(name="Juan laptop"), created_by=admin.id, owner_user_id=user.id
    )
    lost = peer_service.create_roadwarrior(
        db, RoadWarriorCreate(name="Juan tablet"), created_by=admin.id, owner_user_id=user.id
    )
    # An admin switched the laptop off and revoked the lost tablet before the account was disabled.
    peer_service.toggle_peer(db, laptop)
    lost.is_enabled = False
    lost.revoked_at = datetime.now(timezone.utc)
    db.commit()

    disable_user(user.id, _request(), db, admin, OrgScope(admin, None))
    enable_user(user.id, _request(), db, admin, OrgScope(admin, None))
    for p in (phone, laptop, lost):
        db.refresh(p)
    assert phone.is_enabled is True
    assert laptop.is_enabled is False
    assert lost.is_enabled is False and lost.revoked_at is not None
