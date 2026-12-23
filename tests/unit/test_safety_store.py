"""The safety records' naming and store port (spec Part 03 §3.11.1; Part 09 §9.1 "Storage from containers", §9.7;
REQ-C1-17; I-8, I-16; M4c.5a, ADR-078): the object name and body, the directory store, the process's store from its
environment, and the Google client over a mock transport behind its pin."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import httpx
import pytest

from es.shell.safety import (
    DirectoryStore,
    ReadOnlyStore,
    SafetyStoreError,
    object_name,
    record_body,
    store_from_env,
)
from es.vendors.google import GOOGLE, STORAGE_HOST, TOKEN_PATH, GoogleStore
from es.vendors.pinned import HostNotPinnedError

BODY = record_body("suppress", "suppressions", "0190", {"basis": "policy"}, "2026-01-01T00:00:00+00:00")


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def test_the_object_is_named_by_seq_and_the_content_hash() -> None:
    assert object_name(42, BODY) == f"safety/000000000042-{hashlib.sha256(BODY).hexdigest()[:8]}.json"
    assert object_name(42, BODY) != object_name(42, BODY + b" ")  # one seq, two contents: two names
    for seq in (0, 10**12):
        with pytest.raises(ValueError, match="12 digits"):
            object_name(seq, BODY)


def test_the_body_is_canonical_and_holds_the_five_members() -> None:
    again = record_body("suppress", "suppressions", "0190", {"basis": "policy"}, "2026-01-01T00:00:00+00:00")
    assert again == BODY and b" " not in BODY  # a retry rebuilds the same bytes
    assert json.loads(BODY) == {"op": "suppress", "table_name": "suppressions", "pk": "0190",
                                "image": {"basis": "policy"}, "at": "2026-01-01T00:00:00+00:00"}  # fmt: skip


def test_the_directory_store_creates_never_overwrites_and_lists_and_reads(tmp_path: Path) -> None:
    store = DirectoryStore(tmp_path)
    name = object_name(1, BODY)
    run(store.put(name, BODY))
    run(store.put(name, BODY))  # a retry of the same record: a no-op
    with pytest.raises(SafetyStoreError, match="other content"):
        run(store.put(name, b"{}"))
    run(store.put(object_name(2, b"{}"), b"{}"))
    assert run(store.list("safety/")) == [name, object_name(2, b"{}")]
    assert run(store.get(name)) == BODY
    assert not [p for p in tmp_path.rglob(".put-*")]  # no partial file is left
    for bad in ("../escape.json", "/abs.json", ""):
        with pytest.raises(SafetyStoreError, match="refused"):
            run(store.put(bad, BODY))
    assert run(DirectoryStore(tmp_path / "absent").list("safety/")) == []


def test_the_process_store_comes_from_the_environment(tmp_path: Path) -> None:
    assert isinstance(store_from_env({"ES_SAFETY_DIR": str(tmp_path)}), DirectoryStore)
    for env in ({}, {"ES_MODE": "test", "ES_BACKUP_BUCKET": "p-es-backup"}):
        store = store_from_env(env)
        with pytest.raises(SafetyStoreError, match="no safety store"):  # a restriction fails; none goes unrecorded
            run(store.put(object_name(1, BODY), BODY))
    drill = store_from_env(
        {"ES_MODE": "drill", "ES_BACKUP_BUCKET": "p-es-backup"}
    )  # M4c.5b: the gate reads, never writes
    assert isinstance(drill, ReadOnlyStore)
    with pytest.raises(SafetyStoreError, match="no Cloud Storage write in ES_MODE=drill"):
        run(drill.put(object_name(1, BODY), BODY))
    assert isinstance(store_from_env({"ES_MODE": "production", "ES_BACKUP_BUCKET": "p-es-backup"}), GoogleStore)


class _Bucket:
    """Cloud Storage's JSON API, as far as the store uses it, over a mock transport."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/upload/storage/v1/b/p-es-backup/o":
            assert request.url.params["ifGenerationMatch"] == "0" and request.url.params["uploadType"] == "media"
            name = request.url.params["name"]
            if name in self.objects:
                return httpx.Response(412)
            self.objects[name] = request.content
            return httpx.Response(200, json={"name": name})
        if path == "/storage/v1/b/p-es-backup/o":
            names = sorted(n for n in self.objects if n.startswith(request.url.params["prefix"]))
            page = int(request.url.params.get("pageToken", "0"))
            more = {"nextPageToken": str(page + 1)} if page + 1 < len(names) else {}
            return httpx.Response(200, json={"items": [{"name": names[page]}] if names else []} | more)
        if path.startswith("/storage/v1/b/p-es-backup/o/") and request.url.params.get("alt") == "media":
            name = httpx.URL(str(request.url)).raw_path.decode().split("/o/", 1)[1].split("?")[0]
            found = self.objects.get(name.replace("%2F", "/"))
            return httpx.Response(200, content=found) if found is not None else httpx.Response(404)
        return httpx.Response(400)


def test_the_google_store_puts_lists_and_gets_through_its_pin(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("synthetic-token\n")
    bucket = _Bucket()
    store = GoogleStore.over("p-es-backup", httpx.MockTransport(bucket), token)
    first, second = object_name(1, BODY), object_name(2, b"{}")
    run(store.put(first, BODY))
    run(store.put(first, BODY))  # 412: the name exists, and its name is its content's hash: done already
    run(store.put(second, b"{}"))
    assert run(store.list("safety/")) == [first, second]  # two pages
    assert run(store.get(first)) == BODY
    assert {r.url.host for r in bucket.requests} == {STORAGE_HOST}
    assert {r.headers["Authorization"] for r in bucket.requests} == {"Bearer synthetic-token"}
    assert GOOGLE.describe() == f"https://{STORAGE_HOST}:443"
    assert Path("/run/es/gcp/token") == TOKEN_PATH


@pytest.mark.parametrize("failure", ["no token", "status 403", "timeout", "transport"])
def test_a_google_failure_names_its_class_and_never_the_token(tmp_path: Path, failure: str) -> None:
    token = tmp_path / "token"
    if failure != "no token":
        token.write_text("synthetic-secret-token")

    def answer(request: httpx.Request) -> httpx.Response:
        if failure == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if failure == "transport":
            raise httpx.ConnectError("down", request=request)
        return httpx.Response(403, text="synthetic-secret-token denied")

    store = GoogleStore.over("p-es-backup", httpx.MockTransport(answer), token)
    with pytest.raises(SafetyStoreError) as caught:
        run(store.put(object_name(1, BODY), BODY))
    assert str(caught.value) == f"google put: {failure}" and "synthetic-secret-token" not in str(caught.value)


@pytest.mark.parametrize("reply", [b"not json", b"[]", b'{"items": [{"id": 1}]}', b'{"items": 7}'])
def test_a_malformed_list_is_a_store_error(tmp_path: Path, reply: bytes) -> None:
    """The restore gate (M4c.5b) reads ``list``: a reply it cannot read is ``SafetyStoreError``, not a raw error."""
    token = tmp_path / "token"
    token.write_text("synthetic-token")
    store = GoogleStore.over("p-es-backup", httpx.MockTransport(lambda r: httpx.Response(200, content=reply)), token)
    with pytest.raises(SafetyStoreError, match=r"^google list: malformed$"):
        run(store.list("safety/"))


def test_the_google_client_refuses_another_host_before_sending(tmp_path: Path) -> None:
    sent: list[str] = []
    token = tmp_path / "token"
    token.write_text("t")

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return httpx.Response(200)

    transport = httpx.MockTransport(answer)
    store = GoogleStore.over("p-es-backup", transport, token)

    async def body() -> None:
        with pytest.raises(HostNotPinnedError):
            await store._http.get("https://example.org/storage/v1/b/p-es-backup/o")

    run(body())
    assert sent == []
    with pytest.raises(ValueError, match="bucket name"):
        GoogleStore.over("Not A Bucket/../x", httpx.MockTransport(lambda r: httpx.Response(200)), token)


def test_the_token_path_is_the_host_s_mount() -> None:
    """The containers read the token where ``es-gcp-token`` writes it (``compose.prod.yaml`` mounts the host's
    ``/run/es/gcp`` at the same path)."""
    from es_host.gcp_token import token_path

    assert token_path() == TOKEN_PATH
