from app.version import VERSION


def test_version_is_netloom_2():
    assert VERSION.startswith("2.0")
