"""Fakes of ``docker`` and of the metadata server for ``es_host.images`` (M4c.10a, ADR-087): the unit tests of the
helper (``tests/unit/test_es_images.py``) and of ``es-drill``'s ``images`` step (``tests/unit/test_userstate.py``)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from es_host import images

PROJECT = "es-test-project"
REGISTRY = f"us-central1-docker.pkg.dev/{PROJECT}/es"
APP = "sha256:" + "a" * 64
DB = "sha256:" + "d" * 64
TOKEN = "ya29.fake-metadata-token-value"  # noqa: S105 - a fake's value, asserted absent from every line


@dataclass
class World:
    """``docker`` and the metadata server: ``present`` is the local store; ``fail`` names a command to fail."""

    run_dir: Path
    present: set[str] = field(default_factory=set)
    fail: str | None = None
    project: str = PROJECT
    calls: list[list[str]] = field(default_factory=list)
    stdins: list[bytes | None] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    configs: list[str] = field(default_factory=list)  # each login's directory, as it existed during the call

    def run(self, argv: Sequence[str], stdin: bytes | None) -> subprocess.CompletedProcess[bytes]:
        argv = list(argv)
        self.calls.append(argv)
        self.stdins.append(stdin)
        if "login" in argv:
            config = argv[argv.index("--config") + 1]
            assert Path(config).is_dir() and Path(config).parent == self.run_dir
            self.configs.append(config)
        words = " ".join(argv)
        if self.fail and self.fail in words:
            return subprocess.CompletedProcess(argv, 1, b"", b"denied: the reason\n")
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(argv, 0 if argv[-1] in self.present else 1, b"sha256:id\n", b"")
        if "pull" in argv:
            self.present.add(argv[-1])
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    def read(self, leaf: str) -> bytes:
        self.reads.append(leaf)
        if leaf == images.PROJECT:
            return self.project.encode()
        assert leaf == images.TOKEN
        return json.dumps({"access_token": TOKEN, "expires_in": 3599}).encode()


def release(tmp_path: Path, registry: str = REGISTRY, app: str = APP, db: str = DB) -> Path:
    directory = tmp_path / "release"
    directory.mkdir(exist_ok=True)
    (directory / "release.env").write_text(f"ES_REGISTRY={registry}\nES_APP_DIGEST={app}\nES_DB_DIGEST={db}\n"
                                           "ES_GIT_SHA=" + "c" * 40 + "\n")  # fmt: skip
    return directory
