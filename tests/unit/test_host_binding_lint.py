"""The ``host-binding`` lint row (``tests/lint/vendors.py``; M1.5 AC-11; manifest ruling (a), Part 09 §9.7, I-16): the
shipped tree has one host-binding primitive (M0.5's) and one secret-file reader (M1.2a's, the ``secret-reader`` row);
each planted violation is found."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tests.lint import harness
from tests.lint.vendors import GUARDED_MODULE, PINNED_MODULE, check_host_binding
from tests.support.pins import REPO_ROOT


def _plant(root: Path, rel: str, body: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return root


def test_the_row_is_a_rule_of_the_harness_and_the_tree_has_one_primitive_and_one_reader() -> None:
    ids = {r.id for r in harness.RULES}
    assert {"host-binding", "secret-reader"} <= ids
    assert check_host_binding(REPO_ROOT) == []
    pins = [p for p in (REPO_ROOT / "es").rglob("*.py") if "def pinned_client" in p.read_text(encoding="utf-8")]
    assert [p.relative_to(REPO_ROOT).as_posix() for p in pins] == [PINNED_MODULE]
    readers = [p for p in (REPO_ROOT / "es").rglob("*.py") if "class SecretFiles" in p.read_text(encoding="utf-8")]
    assert [p.relative_to(REPO_ROOT).as_posix() for p in readers] == ["es/config/secrets.py"]


PLANTED = [
    "import httpx\nc = httpx.Client(base_url='https://example.org')\n",
    "import httpx\nc = httpx.AsyncClient()\n",
    "import httpx\nt = httpx.HTTPTransport(retries=1)\n",
    "import httpx\nr = httpx.post('https://example.org', json={})\n",
    "import httpx\nr = httpx.request('GET', 'https://example.org')\n",
    "import httpx\nclass T(httpx.BaseTransport):\n    pass\n",
    "from httpx import Client\n",
    "import httpx2\nc = httpx2.AsyncClient()\n",
    "import httpx2\nclass T(httpx2.AsyncBaseTransport):\n    pass\n",
    "from httpx2 import AsyncHTTPTransport\n",
    "import httpx2 as web\nc = web.AsyncClient()\n",
    "c = AsyncAnthropic(api_key=key)\n",
    "c = AsyncAnthropic(api_key=key, http_client=http)\n",
    "http = anthropic.DefaultAsyncHttpxClient()\n",
    "import requests\n",
    "import aiohttp\n",
    "from urllib.request import urlopen\n",
    "import http.client\n",
]


@pytest.mark.parametrize("body", PLANTED)
def test_each_planted_binding_is_found(tmp_path: Path, body: str) -> None:
    found = check_host_binding(_plant(tmp_path, "es/vendors/rogue.py", body))
    assert found and {v.rule for v in found} == {"host-binding"} and {v.path for v in found} == {"es/vendors/rogue.py"}


def test_the_primitive_itself_and_the_pattern_pass(tmp_path: Path) -> None:
    _plant(tmp_path, PINNED_MODULE, "import httpx\nc = httpx.Client()\n")
    _plant(tmp_path, "es/vendors/ok.py", "import httpx\nt = httpx.Timeout(1.0)\ne = httpx.TimeoutException\n")
    assert check_host_binding(tmp_path) == []


def test_the_guarded_module_may_build_its_transport_and_nothing_else(tmp_path: Path) -> None:
    """M4a.3: the webhook client builds an ``httpx.AsyncHTTPTransport`` (Part 07 §7.6); any other binding there is
    found, as anywhere else."""
    transport = "import httpx\nt = httpx.AsyncHTTPTransport(trust_env=False)\n"
    assert check_host_binding(_plant(tmp_path, GUARDED_MODULE, transport)) == []
    assert check_host_binding(_plant(tmp_path / "other", "es/monitors/other.py", transport))
    for body in [*PLANTED, "import httpx2\nt = httpx2.AsyncHTTPTransport()\n"]:
        root = _plant(tmp_path / str(abs(hash(body))), GUARDED_MODULE, transport + body)
        assert {v.path for v in check_host_binding(root)} == {GUARDED_MODULE}, body
