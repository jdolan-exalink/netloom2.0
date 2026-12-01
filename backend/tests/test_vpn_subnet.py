import ipaddress
import random

import pytest

from app.config import settings
from app.models.server_config import ServerConfig
from app.services import vpn_subnet
from app.utils.ip_utils import get_random_available_ip, random_vpn_subnet

CGNAT = ipaddress.ip_network("100.64.0.0/10")


def test_random_vpn_subnet_is_a_16_inside_cgnat():
    seen = set()
    for seed in range(200):
        net = ipaddress.ip_network(random_vpn_subnet(rng=random.Random(seed)))
        assert net.prefixlen == 16 and net.subnet_of(CGNAT)
        assert net.network_address.packed[1] not in (64, 100)
        seen.add(net)
    assert len(seen) > 20  # actually random


def test_random_vpn_subnet_avoids_given_networks():
    avoid = [f"100.{o}.0.0/16" for o in range(65, 127)] + ["10.0.0.0/8"]
    assert random_vpn_subnet(avoid=avoid, rng=random.Random(1)) == "100.127.0.0/16"
    with pytest.raises(ValueError):
        random_vpn_subnet(avoid=["100.64.0.0/10"])


def test_random_available_ip_skips_server_and_used():
    rng = random.Random(3)
    used = []
    for _ in range(5):
        ip = get_random_available_ip("10.9.0.0/29", used, rng=rng)
        assert ip not in used
        assert ip.split("/")[0] not in ("10.9.0.0", "10.9.0.1", "10.9.0.7")
        used.append(ip)
    with pytest.raises(ValueError, match="exhausted"):
        get_random_available_ip("10.9.0.0/29", used, rng=rng)


def test_auto_mode_picks_random_and_then_follows_server_address(db, monkeypatch):
    monkeypatch.setattr(settings, "subnet", "auto")
    monkeypatch.setattr(vpn_subnet, "_local_ipv4_networks", lambda: [])
    picked = vpn_subnet.pick_new_subnet()
    assert ipaddress.ip_network(picked).subnet_of(CGNAT)

    db.add(ServerConfig(interface_name="wg0", private_key="k", public_key="p", listen_port=51820,
                        address="100.77.0.1/16", endpoint="vpn.example.com"))
    db.commit()
    assert vpn_subnet.current_subnet(db) == "100.77.0.0/16"


def test_fixed_subnet_is_respected(monkeypatch):
    monkeypatch.setattr(settings, "subnet", "10.44.0.0/16")
    assert vpn_subnet.pick_new_subnet() == "10.44.0.0/16"
    assert vpn_subnet.current_subnet() == "10.44.0.0/16"


def test_renamed_admin_is_not_recreated(db):
    from app.models.user import User
    from app.services.auth_service import create_admin_user

    create_admin_user(db)
    admin = db.query(User).filter(User.username == "admin").one()
    admin.username = "juan"
    db.commit()
    create_admin_user(db)
    assert [u.username for u in db.query(User).all()] == ["juan"]
