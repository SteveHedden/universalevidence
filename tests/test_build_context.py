"""The image build copies the whole directory, so private paths must be excluded."""

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# Directories and files that can hold private material in a working checkout.
PRIVATE_PATHS = (
    ".git",
    ".env",
    ".env.*",
    ".mcp.json",
    "ops/",
    "docs/",
    "reference/",
    "reports/",
    "output/",
    ".claude/",
    ".codex/",
    ".agents/",
    ".taskmaster/",
)


def _exclusions() -> set[str]:
    lines = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def test_private_paths_are_excluded_from_the_build_context():
    missing = [path for path in PRIVATE_PATHS if path not in _exclusions()]
    assert missing == []


def test_no_tracked_file_lives_under_an_excluded_private_directory():
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    directories = tuple(path for path in PRIVATE_PATHS if path.endswith("/"))
    assert [path for path in tracked if path.startswith(directories)] == []
