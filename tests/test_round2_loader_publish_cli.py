"""Direct tests for publish_crosswalks_to_r2 environment loading, client construction and main()."""

from __future__ import annotations

import hashlib
import importlib
import json
import logging
import os
import sys
from types import ModuleType, SimpleNamespace

import pytest

v2 = importlib.import_module("scripts.query_v2")
publisher = importlib.import_module("publish_crosswalks_to_r2")

R2_NAMES = ("R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")


def forget_env(monkeypatch, *names):
    """Remove variables now and make sure pytest restores their original state."""
    for name in names:
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)


@pytest.fixture
def clean_r2_env(monkeypatch):
    forget_env(monkeypatch, *R2_NAMES)


def write_env(directory, text):
    (directory / ".env").write_text(text, encoding="utf-8")


def test_load_dotenv_without_file_changes_nothing(tmp_path, monkeypatch):
    forget_env(monkeypatch, "FAKE_UE_ALPHA")
    before = dict(os.environ)
    assert publisher.load_dotenv(tmp_path) is None
    assert dict(os.environ) == before


def test_load_dotenv_directory_named_env_is_ignored(tmp_path, monkeypatch):
    forget_env(monkeypatch, "FAKE_UE_ALPHA")
    (tmp_path / ".env").mkdir()
    publisher.load_dotenv(tmp_path)
    assert "FAKE_UE_ALPHA" not in os.environ


def test_load_dotenv_parses_assignments_and_strips_quotes(tmp_path, monkeypatch):
    forget_env(monkeypatch, "FAKE_UE_PLAIN", "FAKE_UE_DOUBLE", "FAKE_UE_SINGLE", "FAKE_UE_EQUALS", "FAKE_UE_SPACED")
    write_env(
        tmp_path,
        "FAKE_UE_PLAIN=plain-value\n"
        'FAKE_UE_DOUBLE="double value"\n'
        "FAKE_UE_SINGLE='single'\n"
        "FAKE_UE_EQUALS=a=b=c\n"
        "  FAKE_UE_SPACED  =  spaced  \n",
    )
    publisher.load_dotenv(tmp_path)
    assert {name: os.environ[name] for name in (
        "FAKE_UE_PLAIN", "FAKE_UE_DOUBLE", "FAKE_UE_SINGLE", "FAKE_UE_EQUALS", "FAKE_UE_SPACED"
    )} == {
        "FAKE_UE_PLAIN": "plain-value",
        "FAKE_UE_DOUBLE": "double value",
        "FAKE_UE_SINGLE": "single",
        "FAKE_UE_EQUALS": "a=b=c",
        "FAKE_UE_SPACED": "spaced",
    }


def test_load_dotenv_skips_comments_blank_lines_and_lines_without_equals(tmp_path, monkeypatch):
    forget_env(monkeypatch, "FAKE_UE_COMMENTED", "FAKE_UE_NOEQUALS", "FAKE_UE_KEPT")
    write_env(tmp_path, "# FAKE_UE_COMMENTED=1\n\nFAKE_UE_NOEQUALS\n   \nFAKE_UE_KEPT=yes\n")
    publisher.load_dotenv(tmp_path)
    assert "FAKE_UE_COMMENTED" not in os.environ
    assert "FAKE_UE_NOEQUALS" not in os.environ
    assert os.environ["FAKE_UE_KEPT"] == "yes"


def test_load_dotenv_never_overrides_existing_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_UE_EXISTING", "from-process")
    write_env(tmp_path, "FAKE_UE_EXISTING=from-file\n")
    publisher.load_dotenv(tmp_path)
    assert os.environ["FAKE_UE_EXISTING"] == "from-process"


def test_load_dotenv_empty_value_is_set_to_empty_string(tmp_path, monkeypatch):
    forget_env(monkeypatch, "FAKE_UE_EMPTY")
    write_env(tmp_path, "FAKE_UE_EMPTY=\n")
    publisher.load_dotenv(tmp_path)
    assert os.environ["FAKE_UE_EMPTY"] == ""


def test_load_dotenv_keeps_export_prefix_as_part_of_the_name(tmp_path, monkeypatch):
    forget_env(monkeypatch, "export FAKE_UE_EXPORTED", "FAKE_UE_EXPORTED")
    write_env(tmp_path, "export FAKE_UE_EXPORTED=1\n")
    publisher.load_dotenv(tmp_path)
    assert os.environ["export FAKE_UE_EXPORTED"] == "1"
    assert "FAKE_UE_EXPORTED" not in os.environ


@pytest.mark.parametrize("missing", ["R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"])
def test_build_client_requires_every_credential(monkeypatch, clean_r2_env, missing):
    for name in ("R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        if name != missing:
            monkeypatch.setenv(name, "made-up")
    monkeypatch.setitem(sys.modules, "boto3", None)
    with pytest.raises(
        publisher.PublishError,
        match="R2 credentials are missing; set R2_ENDPOINT_URL, R2_ACCESS_KEY_ID, and R2_SECRET_ACCESS_KEY",
    ):
        publisher.build_client()


class FakeConfig:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


def install_fake_boto(monkeypatch):
    created = []
    sentinel = object()
    boto3 = ModuleType("boto3")
    boto3.client = lambda *args, **kwargs: created.append((args, kwargs)) or sentinel
    botocore = ModuleType("botocore")
    config = ModuleType("botocore.config")
    config.Config = FakeConfig
    botocore.config = config
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    monkeypatch.setitem(sys.modules, "botocore", botocore)
    monkeypatch.setitem(sys.modules, "botocore.config", config)
    return created, sentinel


def test_build_client_passes_credentials_to_the_library_constructor(monkeypatch, clean_r2_env):
    created, sentinel = install_fake_boto(monkeypatch)
    monkeypatch.setenv("R2_ENDPOINT_URL", "https://example.invalid/r2")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "made-up-id")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "made-up-secret")
    client, bucket = publisher.build_client()
    assert client is sentinel
    assert bucket == "universalevidence-data"
    assert len(created) == 1
    args, kwargs = created[0]
    config = kwargs.pop("config")
    assert args == ("s3",)
    assert kwargs == {
        "endpoint_url": "https://example.invalid/r2",
        "aws_access_key_id": "made-up-id",
        "aws_secret_access_key": "made-up-secret",
        "region_name": "auto",
    }
    assert config.kwargs == {"read_timeout": 300, "retries": {"mode": "standard", "max_attempts": 10}}


def test_build_client_honours_bucket_override(monkeypatch, clean_r2_env):
    install_fake_boto(monkeypatch)
    monkeypatch.setenv("R2_ENDPOINT_URL", "https://example.invalid/r2")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "made-up-id")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "made-up-secret")
    monkeypatch.setenv("R2_BUCKET", "made-up-bucket")
    assert publisher.build_client()[1] == "made-up-bucket"


def make_repo(tmp_path, count=18):
    crosswalks = tmp_path / "vocabularies" / "crosswalks"
    crosswalks.mkdir(parents=True)
    lines = ["@prefix ue: <https://universalevidence.com/ontology/> ."]
    for i in range(count):
        name = f"made-up-{i:02d}-crosswalk.ttl"
        (crosswalks / name).write_text(f"# crosswalk {i}\n", encoding="utf-8")
        lines.append(f'[] ue:crosswalk "vocabularies/crosswalks/{name}" .')
    sources = tmp_path / "vocabularies" / "sources.ttl"
    sources.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sources


@pytest.fixture
def cli(tmp_path, monkeypatch):
    """A canonical 18-file registry plus recording stand-ins for every R2 touchpoint."""
    sources = make_repo(tmp_path)
    log = SimpleNamespace(events=[])
    client = object()
    monkeypatch.setattr(publisher, "load_dotenv", lambda root: log.events.append(("dotenv", root)))
    monkeypatch.setattr(publisher, "build_client", lambda: log.events.append(("client",)) or (client, "made-up-bucket"))
    monkeypatch.setattr(
        publisher,
        "dry_run",
        lambda *a, **kw: log.events.append(("dry_run", a, kw)) or {"zeta": 1, "alpha": [2]},
    )
    monkeypatch.setattr(publisher, "execute_release", lambda *a, **kw: log.events.append(("execute", a, kw)))
    log.client = client
    log.sources = sources
    log.base = ["--sources-file", str(sources), "--repo-root", str(tmp_path)]
    return log


def test_main_list_prints_hashes_and_never_touches_r2(cli, capsys):
    assert publisher.main(["--list", *cli.base]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 19
    assert lines[0].split("\t")[:4] == [
        "vocabularies/crosswalks/made-up-00-crosswalk.ttl",
        "crosswalks/made-up-00-crosswalk.ttl",
        "14",
        hashlib.sha256(b"# crosswalk 0\n").hexdigest(),
    ]
    assert lines[-1] == "canonical_count\t18"
    assert cli.events == []


def test_main_dry_run_prints_sorted_manifest(cli, tmp_path, capsys):
    assert publisher.main(["--dry-run", "--backup-prefix", "made-up/prefix", *cli.base]) == 0
    assert capsys.readouterr().out == json.dumps({"alpha": [2], "zeta": 1}, indent=2) + "\n"
    objects = publisher.derive_canonical_objects(cli.sources, tmp_path)
    assert cli.events == [
        ("dotenv", tmp_path),
        ("client",),
        ("dry_run", (cli.client, "made-up-bucket", objects), {"backup_prefix": "made-up/prefix"}),
    ]


def test_main_dry_run_writes_new_manifest_file(cli, tmp_path, capsys):
    target = tmp_path / "out" / "plan.json"
    assert publisher.main(["--dry-run", "--manifest", str(target), *cli.base]) == 0
    assert target.read_text() == json.dumps({"alpha": [2], "zeta": 1}, indent=2) + "\n"
    assert capsys.readouterr().out == ""


def test_main_dry_run_refuses_to_overwrite_manifest(cli, tmp_path, caplog):
    target = tmp_path / "plan.json"
    target.write_text("keep me")
    with caplog.at_level(logging.ERROR, logger=publisher.logger.name):
        assert publisher.main(["--dry-run", "--manifest", str(target), *cli.base]) == 1
    assert target.read_text() == "keep me"
    assert f"refusing to overwrite existing manifest: {target.resolve()}" in caplog.text


def test_main_execute_calls_release_with_prefix_and_manifest(cli, tmp_path):
    target = tmp_path / "release.json"
    argv = ["--execute", "--backup-prefix", "made-up/prefix", "--manifest", str(target), *cli.base]
    assert publisher.main(argv) == 0
    objects = publisher.derive_canonical_objects(cli.sources, tmp_path)
    assert cli.events[-1] == (
        "execute",
        (cli.client, "made-up-bucket", objects),
        {"backup_prefix": "made-up/prefix", "manifest_path": target},
    )
    assert [event[0] for event in cli.events] == ["dotenv", "client", "execute"]


def test_main_execute_without_prefix_exits_before_any_work(cli):
    with pytest.raises(SystemExit) as info:
        publisher.main(["--execute", *cli.base])
    assert info.value.code == 2
    assert cli.events == []


def test_main_reports_wrong_crosswalk_count(tmp_path, monkeypatch, caplog):
    sources = make_repo(tmp_path, count=2)
    monkeypatch.setattr(publisher, "build_client", lambda: pytest.fail("no client expected"))
    with caplog.at_level(logging.ERROR, logger=publisher.logger.name):
        code = publisher.main(["--list", "--sources-file", str(sources), "--repo-root", str(tmp_path)])
    assert code == 1
    assert "sources registry declares 2 unique crosswalks; expected exactly 18" in caplog.text


def test_main_reports_missing_credentials_as_failure(cli, monkeypatch, caplog):
    def no_credentials():
        raise publisher.PublishError("R2 credentials are missing")

    monkeypatch.setattr(publisher, "build_client", no_credentials)
    with caplog.at_level(logging.ERROR, logger=publisher.logger.name):
        assert publisher.main(["--dry-run", *cli.base]) == 1
    assert "R2 credentials are missing" in caplog.text


def test_main_reports_missing_sources_file_as_failure(tmp_path, caplog):
    argv = ["--list", "--sources-file", str(tmp_path / "absent.ttl"), "--repo-root", str(tmp_path)]
    with caplog.at_level(logging.ERROR, logger=publisher.logger.name):
        assert publisher.main(argv) == 1
    assert "absent.ttl" in caplog.text
