"""Resources with domain destinations (docs/DESTINOS-DOMINIO.md): validation, compiler, firewall,
client routes and DNS, API and "test an access". DNS resolution is never done here: the stored
IPs are written directly, as the leader's job would."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.models.group import PeerGroup, PeerGroupMember, Policy
from app.models.ip_group import IpGroup, IpGroupDomain, IpGroupEntry
from app.models.network import Network
from app.models.peer import Peer
from app.models.server_config import ServerConfig
from app.schemas.ip_group import IpGroupDomainCreate, normalize_domain
from tests.test_migrations import fresh_db  # noqa: F401  (fixture)


# ── Validation ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw, expected", [
    ("intranet.empresa.com", "intranet.empresa.com"),
    ("  Intranet.Empresa.COM.  ", "intranet.empresa.com"),
    ("*.empresa.local", "*.empresa.local"),
    ("ñandú.com.ar", "xn--and-6ma2c.com.ar"),
    ("*.Bücher.de", "*.xn--bcher-kva.de"),
    ("a-b.c-d.example", "a-b.c-d.example"),
])
def test_domain_names_are_normalized(raw, expected):
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize("raw", [
    "",
    "https://intranet.empresa.com",
    "intranet.empresa.com/login",
    "intranet.empresa.com:8443",
    "user@intranet.empresa.com",
    "intranet empresa.com",
    "intranet",  # a single label
    "*.local",  # a wildcard over a top-level domain
    "intranet.*.com",  # wildcard only as the first label
    "*intranet.empresa.com",
    "-bad.empresa.com",
    "bad-.empresa.com",
    "a..b.com",
    "under_score.empresa.com",
    "192.168.1.10",
    "10.0.0.0/8",
    "::1",
    ("a" * 64) + ".com",  # label over 63
    ".".join(["abcdefghi"] * 26) + ".com",  # over 253
])
def test_bad_domain_names_are_rejected(raw):
    with pytest.raises(ValueError):
        normalize_domain(raw)


def test_domain_entry_schema_checks_ports_like_ip_entries():
    d = IpGroupDomainCreate(name="db.empresa.com", port_start=5432, port_end=5432)
    assert (d.protocol, d.port_start, d.port_end) == ("tcp", 5432, 5432)
    assert IpGroupDomainCreate(name="db.empresa.com", protocol="udp").protocol is None  # no port: all
    with pytest.raises(ValidationError):
        IpGroupDomainCreate(name="db.empresa.com", port_start=10, port_end=5)
    with pytest.raises(ValidationError):
        IpGroupDomainCreate(name="http://db.empresa.com")


def test_domain_model_reads_its_stored_ips(db):
    net = Network(name="Planta", subnet="10.10.10.0/24")
    db.add(net)
    db.flush()
    res = IpGroup(name="Intranet", network_id=net.id)
    db.add(res)
    db.flush()
    d = IpGroupDomain(ip_group_id=res.id, name="intranet.empresa.com",
                      resolved_ips=json.dumps(["10.10.10.5", "2001:db8::5"]))
    w = IpGroupDomain(ip_group_id=res.id, name="*.empresa.local")
    db.add_all([d, w])
    db.commit()
    assert d.ips == ["10.10.10.5", "2001:db8::5"]
    assert d.ipv4 == ["10.10.10.5"]
    assert not d.wildcard and w.wildcard
    assert w.ips == []
    assert [x.name for x in res.domains] == ["*.empresa.local", "intranet.empresa.com"]
    db.delete(res)
    db.commit()
    assert db.query(IpGroupDomain).count() == 0  # the resource takes its domains with it


def test_migration_creates_and_drops_the_table(fresh_db):
    from alembic import command
    from sqlalchemy import inspect

    url, cfg, connect = fresh_db
    command.upgrade(cfg, "d0a1e5000001")
    assert "ip_group_domains" in inspect(connect()).get_table_names()
    command.downgrade(cfg, "9057e0c40001")
    assert "ip_group_domains" not in inspect(connect()).get_table_names()
    command.upgrade(cfg, "d0a1e5000001")
    assert "ip_group_domains" in inspect(connect()).get_table_names()
