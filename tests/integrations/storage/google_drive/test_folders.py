"""Folder operations and explicit ``parent_id`` uploads on ``GoogleDriveClient``."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from tempest_fastapi_sdk.integrations.storage.google_drive import (
    DRIVE_FOLDER_MIME_TYPE,
    GoogleDriveClient,
)
from tests.integrations.storage.google_drive.conftest import (
    TOKEN_URL,
    UPLOAD_PREFIX,
    stream,
    unescape,
)


class _StaticToken:
    """Minimal ``AccessTokenProvider`` for folder tests."""

    async def access_token(self) -> str:
        return "ya29.static"


@dataclass
class FolderFakeDrive:
    """In-memory Drive v3 supporting folders, pagination and resumable uploads."""

    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)
    page_size_cap: int = 100
    sessions: dict[str, dict[str, Any]] = field(default_factory=dict)

    def _matches_query(self, record: dict[str, Any], query: str) -> bool:
        if "trashed = false" in query and record.get("trashed", False):
            return False
        mime_match = re.search(r"mimeType = '((?:[^'\\]|\\.)*)'", query)
        if mime_match and record.get("mimeType") != unescape(mime_match[1]):
            return False
        name_match = re.search(r"name = '((?:[^'\\]|\\.)*)'", query)
        if name_match and record.get("name") != unescape(name_match[1]):
            return False
        parent_match = re.search(r"'((?:[^'\\]|\\.)*)' in parents", query)
        return not (
            parent_match and unescape(parent_match[1]) not in record.get("parents", [])
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        params = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        path = request.url.path
        if str(request.url) == TOKEN_URL:
            return httpx.Response(
                200, json={"access_token": "ya29.static", "expires_in": 3600}
            )
        if request.method == "POST" and path == "/drive/v3/files":
            body: dict[str, Any] = json.loads(request.content)
            item_id = f"item-{len(self.items) + 1}"
            record = {
                "id": item_id,
                "name": body["name"],
                "mimeType": body.get("mimeType"),
                "parents": body.get("parents", []),
                "trashed": False,
                "webViewLink": f"https://drive.google.com/drive/folders/{item_id}",
            }
            self.items[item_id] = record
            return httpx.Response(200, json=record)
        if request.method == "GET" and path == "/drive/v3/files":
            query = params.get("q", "")
            matched = [
                record
                for record in self.items.values()
                if self._matches_query(record, query)
            ]
            start = int(params.get("pageToken", "0"))
            end = start + self.page_size_cap
            page = matched[start:end]
            payload: dict[str, Any] = {"files": page}
            if end < len(matched):
                payload["nextPageToken"] = str(end)
            return httpx.Response(200, json=payload)
        if request.method == "GET" and path.startswith("/drive/v3/files/"):
            file_id = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=self.items[file_id])
        if request.method == "POST" and path == "/upload/drive/v3/files":
            metadata: dict[str, Any] = json.loads(request.content)
            upload_id = f"S{len(self.sessions) + 1}"
            self.sessions[upload_id] = metadata
            return httpx.Response(
                200,
                headers={
                    "Location": (
                        f"{UPLOAD_PREFIX}?uploadType=resumable&upload_id={upload_id}"
                    )
                },
            )
        if request.method == "PUT" and "upload_id" in params:
            metadata = self.sessions[params["upload_id"]]
            file_id = f"item-{len(self.items) + 1}"
            record = {
                "id": file_id,
                "name": metadata["name"],
                "mimeType": metadata.get("mimeType"),
                "parents": metadata.get("parents", []),
                "size": str(len(request.content)),
                "webViewLink": f"https://drive.google.com/file/d/{file_id}/view",
            }
            self.items[file_id] = record
            return httpx.Response(200, json=record)
        raise AssertionError(f"unexpected request {request.method} {request.url}")

    def folder_post_count(self) -> int:
        return sum(
            1
            for req in self.requests
            if req.method == "POST" and req.url.path == "/drive/v3/files"
        )


class TestFolders:
    async def test_create_and_find_folder_with_special_chars(self) -> None:
        fake = FolderFakeDrive()
        fake.items["trashed-1"] = {
            "id": "trashed-1",
            "name": "srv'01\\prod",
            "mimeType": DRIVE_FOLDER_MIME_TYPE,
            "parents": ["root-1"],
            "trashed": True,
        }
        fake.items["file-same-name"] = {
            "id": "file-same-name",
            "name": "srv'01\\prod",
            "mimeType": "text/plain",
            "parents": ["root-1"],
            "trashed": False,
        }

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            assert await client.find_folder("srv'01\\prod", "root-1") is None

            created = await client.create_folder("srv'01\\prod", "root-1")
            assert created.mime_type == DRIVE_FOLDER_MIME_TYPE
            assert created.name == "srv'01\\prod"

            found = await client.find_folder("srv'01\\prod", "root-1")
            assert found is not None
            assert found.id == created.id

        list_queries = [
            parse_qs(r.url.query.decode())["q"][0]
            for r in fake.requests
            if r.method == "GET" and r.url.path == "/drive/v3/files"
        ]
        assert "trashed = false" in list_queries[-1]
        assert f"mimeType = '{DRIVE_FOLDER_MIME_TYPE}'" in list_queries[-1]
        assert r"name = 'srv\'01\\prod'" in list_queries[-1]

    async def test_ensure_folder_path_is_idempotent(self) -> None:
        fake = FolderFakeDrive()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            first = await client.ensure_folder_path(
                ["maquina-a", "postgres"], root_id="root-backups"
            )
            assert fake.folder_post_count() == 2

            second = await client.ensure_folder_path(
                ["maquina-a", "postgres"], root_id="root-backups"
            )
            assert second.id == first.id
            assert fake.folder_post_count() == 2

            sibling = await client.ensure_folder_path(
                ["maquina-a", "redis"], root_id="root-backups"
            )
            assert sibling.id != first.id
            assert fake.folder_post_count() == 3

    async def test_ensure_folder_path_validates_segments(self) -> None:
        fake = FolderFakeDrive()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            with pytest.raises(ValueError, match="at least one segment"):
                await client.ensure_folder_path([])
            with pytest.raises(ValueError, match="Invalid folder segment"):
                await client.ensure_folder_path(["a/b"])
            with pytest.raises(ValueError, match="Invalid folder segment"):
                await client.ensure_folder_path([""])

    async def test_list_children_is_paginated_and_returns_empty_list(self) -> None:
        fake = FolderFakeDrive(page_size_cap=2)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            assert await client.list_children("empty-folder") == []

            for idx in range(5):
                fake.items[f"child-{idx}"] = {
                    "id": f"child-{idx}",
                    "name": f"file-{idx}.tar.gz",
                    "mimeType": "application/gzip",
                    "parents": ["parent-1"],
                    "trashed": False,
                }
            fake.items["trashed-child"] = {
                "id": "trashed-child",
                "name": "old.tar.gz",
                "mimeType": "application/gzip",
                "parents": ["parent-1"],
                "trashed": True,
            }

            children = await client.list_children("parent-1")
            assert [c.id for c in children] == [f"child-{idx}" for idx in range(5)]

    async def test_upload_accepts_explicit_parent_id_without_mutating_metadata(
        self,
    ) -> None:
        fake = FolderFakeDrive()
        metadata: dict[str, object] = {"name": "2026-12-20.tar.gz"}
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            folder = await client.ensure_folder_path(["host-1", "pg"], root_id="root-1")
            uploaded = await client.upload(
                stream(b"tar-bytes"),
                metadata=metadata,
                content_type="application/gzip",
                parent_id=folder.id,
            )

            with pytest.raises(ValueError, match="not both"):
                await client.upload(
                    stream(b"x"),
                    metadata={"name": "x"},
                    content_type="text/plain",
                    file_id="f1",
                    parent_id=folder.id,
                )

        assert "parents" not in metadata
        assert fake.items[uploaded.id]["parents"] == [folder.id]


class TestFindFolderPath:
    """``find_folder_path`` looks a path up and never creates a folder (#1113)."""

    async def test_missing_segment_returns_none_without_creating(self) -> None:
        fake = FolderFakeDrive()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            await client.ensure_folder_path(["maquina-a"], root_id="root-backups")
            created = fake.folder_post_count()

            found = await client.find_folder_path(
                ["maquina-a", "postgres", "2026"], root_id="root-backups"
            )

            assert found is None
            assert fake.folder_post_count() == created
            assert all(request.method == "GET" for request in fake.requests[-2:])

    async def test_existing_path_returns_the_leaf(self) -> None:
        fake = FolderFakeDrive()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            leaf = await client.ensure_folder_path(
                ["maquina-a", "postgres"], root_id="root-backups"
            )
            created = fake.folder_post_count()

            found = await client.find_folder_path(
                ["maquina-a", "postgres"], root_id="root-backups"
            )

            assert found is not None
            assert found.id == leaf.id
            assert fake.folder_post_count() == created

    async def test_validates_segments_like_ensure_folder_path(self) -> None:
        fake = FolderFakeDrive()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            with pytest.raises(ValueError, match="at least one segment"):
                await client.find_folder_path([])
            with pytest.raises(ValueError, match="Invalid folder segment"):
                await client.find_folder_path(["a/b"])
            assert fake.folder_post_count() == 0


class TestPathWalkWithoutRoot:
    """Without ``root_id`` both walks start at the same root folder (#1113)."""

    async def test_ensure_does_not_reuse_a_nested_folder_of_the_same_name(
        self,
    ) -> None:
        fake = FolderFakeDrive()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            nested = await client.ensure_folder_path(["outra", "x"], root_id="root-a")

            top = await client.ensure_folder_path(["x"])

            assert top.id != nested.id
            assert fake.items[top.id]["parents"] == ["root"]

    async def test_find_matches_what_ensure_created_and_skips_nested(self) -> None:
        fake = FolderFakeDrive()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            await client.ensure_folder_path(["outra", "x"], root_id="root-a")
            assert await client.find_folder_path(["x"]) is None

            top = await client.ensure_folder_path(["x", "y"])
            found = await client.find_folder_path(["x", "y"])

            assert found is not None
            assert found.id == top.id

    async def test_shared_drive_walk_starts_at_the_drive_root(self) -> None:
        fake = FolderFakeDrive()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            client = GoogleDriveClient(token_provider=_StaticToken(), http_client=http)
            leaf = await client.ensure_folder_path(["backups"], drive_id="drive-9")
            found = await client.find_folder_path(["backups"], drive_id="drive-9")

            assert fake.items[leaf.id]["parents"] == ["drive-9"]
            assert found is not None
            assert found.id == leaf.id
            first_query = next(
                parse_qs(r.url.query.decode())["q"][0]
                for r in fake.requests
                if r.method == "GET" and r.url.path == "/drive/v3/files"
            )
            assert "'drive-9' in parents" in first_query
