"""The user list carries each person's groups, so the UI can show them as chips."""
from app.models.user import User
from app.services.auth_service import hash_password


def _login(client, db) -> None:
    db.add(
        User(
            username="admin",
            password_hash=hash_password("secret123"),
            is_admin=True,
            must_change_password=False,
        )
    )
    db.commit()
    login = client.post("/api/auth/login", json={"username": "admin", "password": "secret123"})
    assert login.status_code == 200, login.text
    client.headers.update({"x-csrf-token": login.cookies.get("csrf_token")})


def test_user_list_includes_groups(client, db):
    _login(client, db)

    created = client.post(
        "/api/v1/users",
        json={"username": "juan", "password": "secret123", "password_confirm": "secret123"},
    )
    assert created.status_code == 201, created.text

    listed = client.get("/api/v1/users")
    assert listed.status_code == 200
    by_name = {u["username"]: u for u in listed.json()}

    # New people land in the default "All" group.
    assert [g["name"] for g in by_name["juan"]["groups"]] == ["All"]
    assert by_name["admin"]["groups"] == []
    assert by_name["juan"]["is_active"] is True


def test_user_list_keeps_search_and_filters(client, db):
    _login(client, db)
    for name in ("ana", "luis"):
        client.post(
            "/api/v1/users",
            json={"username": name, "password": "secret123", "password_confirm": "secret123"},
        )
    client.post(
        "/api/v1/users",
        json={"username": "zoe", "password": "secret123", "password_confirm": "secret123", "is_admin": True},
    )

    assert {u["username"] for u in client.get("/api/v1/users", params={"search": "an"}).json()} == {"ana"}
    assert {u["username"] for u in client.get("/api/v1/users", params={"is_admin": "true"}).json()} == {"admin", "zoe"}
