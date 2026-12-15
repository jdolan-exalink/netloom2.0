"""Which organization an outside identity (SSO email domain) belongs to. See docs/MULTITENANT.md.

AD/LDAP uses the organization of the matching group mapping (ad_mapping_service.org_for_mappings).
SSO (OpenID Connect) uses organizations.email_domains: a comma separated list of lowercase
domains, each one owned by at most one organization.
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.models.organization import Organization

# One DNS name: labels of letters, digits and inner hyphens, at least one dot, a letter TLD.
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
MAX_DOMAINS = 50

SSO_SOURCE = "oidc"
SSO_ROLE = "viewer"  # accounts SSO creates can look, never change; an admin promotes them


def parse_domains(value: str | list[str] | None) -> list[str]:
    """Normalize a comma (or whitespace) separated domain list. Raises ValueError when one is invalid."""
    if value is None:
        return []
    items = value if isinstance(value, list) else re.split(r"[,\s;]+", value)
    out: list[str] = []
    for raw in items:
        d = raw.strip().lower().lstrip("@").rstrip(".")
        if not d:
            continue
        if not _DOMAIN.match(d):
            raise ValueError(f"Dominio inválido: {raw.strip()[:80]}")
        if d not in out:
            out.append(d)
    if len(out) > MAX_DOMAINS:
        raise ValueError(f"Como máximo {MAX_DOMAINS} dominios por organización")
    return out


def domains_of(org: Organization) -> list[str]:
    return [d for d in (org.email_domains or "").split(",") if d]


def domain_owners(db: Session) -> dict[str, int]:
    """domain -> organization id."""
    out: dict[str, int] = {}
    for org in db.query(Organization).filter(Organization.email_domains.isnot(None)).order_by(Organization.id):
        for d in domains_of(org):
            out.setdefault(d, org.id)
    return out


def check_domains_free(db: Session, domains: list[str], org_id: int | None) -> None:
    """Every domain belongs to one organization only. Raises ValueError naming the clash."""
    owners = domain_owners(db)
    taken = [d for d in domains if owners.get(d) not in (None, org_id)]
    if taken:
        raise ValueError(f"El dominio {taken[0]} ya está asignado a otra organización")


def org_for_email(db: Session, email: str | None) -> int | None:
    """Organization owning the email's domain (exact match), or None."""
    if not email or "@" not in email:
        return None
    return domain_owners(db).get(email.rsplit("@", 1)[1].strip().lower())


def _free_username(db: Session, email: str) -> str:
    from app.models.user import User

    base = re.sub(r"[^a-z0-9._-]+", "-", email.split("@", 1)[0].lower()).strip("-.") or "sso"
    base = base[:40]
    name, n = base, 2
    while db.query(User.id).filter(User.username == name).first():
        name = f"{base}-{n}"
        n += 1
    return name


def provision_vpn_user(db: Session, email: str, subject: str, org_id: int):
    """Create the VPN account of a verified SSO email whose domain an organization owns, at its
    first sign-in from the app: no dashboard access, no local password, the organization's
    default access (the "All" group)."""
    from app.models.user import User
    from app.services.auth_service import NO_LOCAL_PASSWORD
    from app.services.membership import grant_default_all_group

    user = User(
        username=_free_username(db, email),
        email=email,
        password_hash=NO_LOCAL_PASSWORD,
        is_active=True,
        is_admin=False,
        is_superadmin=False,
        must_change_password=False,
        onboarding_completed=True,
        auth_source=SSO_SOURCE,
        oidc_subject=subject,
        org_id=org_id,
    )
    db.add(user)
    db.flush()
    grant_default_all_group(db, user.id, org_id)
    return user


def provision_sso_user(db: Session, email: str, subject: str, org_id: int):
    """Create the dashboard account of a verified SSO email whose domain an organization owns.

    It is a read-only (viewer) account of that organization, never a superadmin, with no
    local password: an administrator of the organization decides whether it gets more.
    """
    from app.models.user import User
    from app.services.auth_service import NO_LOCAL_PASSWORD

    user = User(
        username=_free_username(db, email),
        email=email,
        password_hash=NO_LOCAL_PASSWORD,
        is_active=True,
        is_admin=True,
        is_superadmin=False,
        role=SSO_ROLE,
        must_change_password=False,
        onboarding_completed=True,
        auth_source=SSO_SOURCE,
        oidc_subject=subject,
        org_id=org_id,
    )
    db.add(user)
    db.flush()
    return user
