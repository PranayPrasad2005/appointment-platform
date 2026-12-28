"""No Compose file may publish a port to the network: only this computer may connect.

Docker listens on every address unless a port names one, so "5432:5432" would open the
database, with the development password, to everyone on the same Wi-Fi."""
import pytest
import yaml

from conftest import ROOT

LOOPBACK = {"127.0.0.1", "::1"}
FILES = sorted({*ROOT.glob("*compose*.y*ml"), *(ROOT / "infra").rglob("*compose*.y*ml")})


class Loader(yaml.SafeLoader):
    """Also reads Compose's own tags (!reset, !override), as the plain value behind them."""


def _untagged(loader, _suffix, node):
    kinds = {yaml.SequenceNode: loader.construct_sequence, yaml.MappingNode: loader.construct_mapping}
    if type(node) in kinds:
        return kinds[type(node)](node, deep=True)
    return loader.construct_scalar(node)


Loader.add_multi_constructor("!", _untagged)


def host_of(port) -> str | None:
    """The address a port is published on; None means all of them."""
    if isinstance(port, dict):
        return port.get("host_ip")
    parts = str(port).rsplit(":", 2)  # [address:]host port:container port
    return parts[0].strip("[]") if len(parts) == 3 else None


def exposed(text: str) -> list[str]:
    """Everything in a Compose file that other devices could connect to."""
    found = []
    for name, service in (yaml.load(text, Loader)["services"]).items():
        found += [f"{name}: {port}" for port in service.get("ports") or [] if host_of(port) not in LOOPBACK]
        if service.get("network_mode") == "host":  # the container's own ports, with no "ports" at all
            found.append(f"{name}: network_mode host")
    return found


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.relative_to(ROOT).as_posix())
def test_no_service_publishes_a_port_on_all_interfaces(path):
    assert exposed(path.read_text(encoding="utf-8")) == []


def test_the_compose_files_are_found():
    assert {ROOT / "docker-compose.yml", ROOT / "infra/n8n/check/compose.yml"} <= set(FILES)


def test_localhost_works_over_ipv4_and_ipv6():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    for name, port in (("postgres", 5432), ("redis", 6379), ("api", 8000)):
        assert services[name]["ports"] == [f"127.0.0.1:{port}:{port}", f"[::1]:{port}:{port}"]


@pytest.mark.parametrize("ports", [
    '["5432:5432"]', "[5432]", '["5432"]', '["5432:5432/tcp"]', '["5000-5010:5000-5010"]',
    '["0.0.0.0:5432:5432"]', '["[::]:5432:5432"]', '[":::5432:5432"]', '["192.168.1.20:5432:5432"]',
    '["${ADDRESS}:5432:5432"]', "[{target: 5432, published: 5432}]", "[{target: 5432, host_ip: 0.0.0.0}]",
    '["127.0.0.1:5432:5432", "5432:5432"]', '!override ["5432:5432"]',
])
def test_an_open_port_is_noticed(ports):
    assert len(exposed(f"services: {{db: {{ports: {ports}}}}}")) == 1


@pytest.mark.parametrize("ports", [
    '["127.0.0.1:5432:5432", "[::1]:5432:5432"]', '["127.0.0.1::5432"]', '["::1:5432:5432/tcp"]',
    "[{target: 5432, published: 5432, host_ip: 127.0.0.1}]", "!reset []", "[]",
])
def test_a_loopback_port_is_fine(ports):
    assert exposed(f"services: {{db: {{ports: {ports}}}}}") == []


def test_host_networking_is_noticed():
    assert exposed("services: {db: {network_mode: host}}") == ["db: network_mode host"]
