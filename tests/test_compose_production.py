"""The committed production Compose file names its secrets and host-specific values; it never holds them."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "compose.production.yml").read_text()
CONF = yaml.safe_load(TEXT)
REFERENCE = re.compile(r"\$\{([A-Z0-9_]+)(?::[?-][^}]*)?\}")
SENSITIVE = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL", re.IGNORECASE)


def test_sensitive_settings_are_references_only():
    for name, service in CONF["services"].items():
        for key, value in (service.get("environment") or {}).items():
            if SENSITIVE.search(key):
                assert REFERENCE.fullmatch(str(value)), f"{name}.{key} must be a variable reference"


def test_images_volume_names_and_host_paths_are_references():
    assert all(REFERENCE.fullmatch(CONF["services"][s]["image"]) for s in ("api", "loader"))
    assert all(REFERENCE.fullmatch(v["name"]) for v in CONF["volumes"].values())
    for service in CONF["services"].values():
        for mount in service.get("volumes", []):
            source = mount.split(":", 1)[0]
            assert not source.startswith(("/", "~", ".")), f"host path written out: {mount}"


def test_every_reference_is_listed_in_the_example_file():
    listed = {line.split("=", 1)[0] for line in (ROOT / "compose.production.env.example").read_text().splitlines()
              if line and not line.startswith("#")}
    assert set(REFERENCE.findall(TEXT)) == listed


def test_example_file_holds_no_values():
    for line in (ROOT / "compose.production.env.example").read_text().splitlines():
        if line and not line.startswith("#"):
            assert line.endswith("="), line


def test_ports_are_loopback_only():
    for service in CONF["services"].values():
        assert all(str(port).startswith("127.0.0.1:") for port in service.get("ports", []))
