import ipaddress


def is_valid_cidr(value: str) -> bool:
    try:
        ipaddress.ip_network(value, strict=False)
        return True
    except ValueError:
        return False


def subnets_overlap(cidr_a: str, cidr_b: str) -> bool:
    try:
        net_a = ipaddress.ip_network(cidr_a, strict=False)
        net_b = ipaddress.ip_network(cidr_b, strict=False)
        return net_a.overlaps(net_b)
    except ValueError:
        return False


def get_next_available_ip(subnet_cidr: str, used_ips: list[str]) -> str:
    """
    Return the next available host IP in the subnet as a /32 CIDR.
    Skips the first host (reserved for the server gateway).
    Raises ValueError if the subnet is exhausted.
    """
    network = ipaddress.ip_network(subnet_cidr, strict=False)
    hosts = list(network.hosts())

    if not hosts:
        raise ValueError(f"Subnet {subnet_cidr} has no usable hosts")

    # First host is the server gateway — skip it
    available = hosts[1:]

    used_set = set()
    for ip in used_ips:
        # Normalise: strip /32 suffix if present
        used_set.add(ip.split("/")[0])

    for host in available:
        if str(host) not in used_set:
            return f"{host}/32"

    raise ValueError(f"Subnet {subnet_cidr} is exhausted (no IPs available)")


def get_server_ip(subnet_cidr: str) -> str:
    """Return the first host IP (server gateway) for a subnet."""
    network = ipaddress.ip_network(subnet_cidr, strict=False)
    hosts = list(network.hosts())
    if not hosts:
        raise ValueError(f"Subnet {subnet_cidr} has no usable hosts")
    return f"{hosts[0]}/{network.prefixlen}"


def get_usable_host_count(subnet_cidr: str) -> int:
    """Total usable hosts minus 1 (server gateway)."""
    network = ipaddress.ip_network(subnet_cidr, strict=False)
    return max(0, network.num_addresses - 3)  # network + broadcast + server


def format_allowed_ips(cidrs: list[str]) -> str:
    """Join a list of CIDRs into a comma-separated AllowedIPs string."""
    return ", ".join(cidrs)


# --- Random addressing (NetBird/Netmaker style) -----------------------------

CGNAT_RANGE = ipaddress.ip_network("100.64.0.0/10")
# /16s inside 100.64.0.0/10 we never pick: 100.64 is the one ISPs use most for
# CGNAT and 100.100 hosts Tailscale's MagicDNS (100.100.100.100).
_AVOIDED_SECOND_OCTETS = {64, 100}


def random_vpn_subnet(avoid: list[str] | None = None, rng=None) -> str:
    """Pick a random /16 inside 100.64.0.0/10 that overlaps none of ``avoid``."""
    import random

    rng = rng or random.SystemRandom()
    avoid_nets = []
    for cidr in avoid or []:
        try:
            avoid_nets.append(ipaddress.ip_network(cidr, strict=False))
        except ValueError:
            continue
    candidates = []
    for second in range(64, 128):
        if second in _AVOIDED_SECOND_OCTETS:
            continue
        net = ipaddress.ip_network(f"100.{second}.0.0/16")
        if any(net.overlaps(a) for a in avoid_nets if a.version == 4):
            continue
        candidates.append(net)
    if not candidates:
        raise ValueError("No free /16 left inside 100.64.0.0/10")
    return str(rng.choice(candidates))


def get_random_available_ip(subnet_cidr: str, used_ips: list[str], rng=None) -> str:
    """Like get_next_available_ip, but picks a random free host (as /32).

    The first host stays reserved for the server gateway.
    """
    import random

    rng = rng or random.SystemRandom()
    network = ipaddress.ip_network(subnet_cidr, strict=False)
    first = int(network.network_address) + 2  # .0 network, .1 server
    last = int(network.broadcast_address) - 1
    if last < first:
        raise ValueError(f"Subnet {subnet_cidr} has no usable hosts")
    used = {int(ipaddress.ip_address(ip.split("/")[0])) for ip in used_ips if ip}
    free_count = (last - first + 1) - sum(1 for u in used if first <= u <= last)
    if free_count <= 0:
        raise ValueError(f"Subnet {subnet_cidr} is exhausted (no IPs available)")
    # Random probing is fast while the subnet is mostly free; fall back to a scan.
    for _ in range(64):
        candidate = rng.randint(first, last)
        if candidate not in used:
            return f"{ipaddress.ip_address(candidate)}/32"
    free = [h for h in range(first, last + 1) if h not in used]
    return f"{ipaddress.ip_address(rng.choice(free))}/32"
