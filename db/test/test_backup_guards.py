"""Exercise the production restore script before it may touch a live service."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "damage", ["database", "files", "missing_file", "missing_hash", "duplicate_hash", "none"]
)
def test_damaged_or_incomplete_backup_is_refused_before_docker(tmp_path, damage):
    bash = shutil.which("bash")
    # Windows may put a WSL launcher on PATH even without a Linux distribution.
    if os.name == "nt":
        candidate = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe"
        if candidate.is_file():
            bash = str(candidate)
    if bash is None:
        pytest.skip("The production shell scripts require bash for this test")
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    shutil.copy2(ROOT / "deploy/restore.sh", deploy / "restore.sh")
    backup = deploy / "backup"
    backup.mkdir()
    contents = {"database.dump": b"invented database", "files.tar.gz": b"invented archive"}
    lines = []
    for name, data in contents.items():
        (backup / name).write_bytes(data)
        lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
    (backup / "SHA256SUMS").write_text("".join(lines), encoding="ascii", newline="\n")
    if damage in ("database", "files"):
        (backup / ("database.dump" if damage == "database" else "files.tar.gz")).write_bytes(
            b"damaged"
        )
    elif damage == "missing_file":
        (backup / "files.tar.gz").unlink()
    elif damage == "missing_hash":
        (backup / "SHA256SUMS").write_text(lines[1], encoding="ascii", newline="\n")
    elif damage == "duplicate_hash":
        (backup / "SHA256SUMS").write_text(lines[1] * 2, encoding="ascii", newline="\n")
    # A fake executable records any attempt to reach Docker. No real service is used.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "docker"
    fake.write_text(
        '#!/bin/sh\nprintf called >> "$DOCKER_CALL_LOG"\nexit 99\n', encoding="ascii", newline="\n"
    )
    fake.chmod(0o755)
    marker = tmp_path / "docker-called"
    result = subprocess.run(
        [bash, "restore.sh", "backup", "--yes"],
        cwd=deploy,
        env={
            **os.environ,
            "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
            "DOCKER_CALL_LOG": str(marker),
        },
        capture_output=True,
        timeout=15,
    )
    assert result.returncode != 0
    if damage == "none":
        assert marker.exists(), "A complete valid manifest must pass preflight and reach Docker"
        assert result.returncode == 99
        return
    assert not marker.exists(), "Restore reached Docker before rejecting the incomplete backup"
    assert b"nothing was changed" in result.stderr
