"""Unit tests for the Confluence and Git connectors and image OCR parsing."""

from __future__ import annotations

import dataclasses
import io
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image
from pydantic import ValidationError

from ingestion import parsers
from ingestion.connectors.base import RawDocRef
from ingestion.connectors.confluence import ConfluenceConfig, ConfluenceConnector
from ingestion.connectors.git import GitConfig, GitConnector
from ingestion.connectors.registry import build_connector

_BASE = "https://acme.atlassian.net/wiki"


# ---------------------------------------------------------------------------
# Image OCR
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(("fmt", "mime_type"), [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_images_are_ocrd(monkeypatch: pytest.MonkeyPatch, fmt: str, mime_type: str) -> None:
    seen: list[tuple[int, int]] = []

    def fake_ocr(image: Image.Image) -> str:
        seen.append(image.size)
        return "Quote of the day"

    monkeypatch.setattr(parsers.pytesseract, "image_to_string", fake_ocr)
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(buf, format=fmt)
    assert parsers.PARSERS[mime_type](buf.getvalue()) == "Quote of the day"
    assert seen == [(40, 20)]


@pytest.mark.unit
def test_pdf_page_with_only_a_stamp_is_ocrd(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_ingestion_loading import _pdf

    body = "Scanned contract body text recovered by OCR, well past the threshold."
    monkeypatch.setattr(parsers.pytesseract, "image_to_string", lambda image: body)
    assert parsers.parse_pdf(_pdf("ABC-000123")) == body


@pytest.mark.unit
def test_confluence_macro_parameters_are_dropped() -> None:
    xhtml = (
        b'<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">python'
        b"</ac:parameter><ac:plain-text-body>print(1)</ac:plain-text-body>"
        b"</ac:structured-macro>"
    )
    text = parsers.parse_html(xhtml)
    assert "print(1)" in text
    assert "python" not in text


# ---------------------------------------------------------------------------
# Confluence
# ---------------------------------------------------------------------------


def _confluence(monkeypatch: pytest.MonkeyPatch, pages: dict[str, Any]) -> ConfluenceConnector:
    """Return a connector whose HTTP calls are served from *pages* (URL -> JSON)."""
    monkeypatch.setenv("CONF_TOKEN", "secret")
    connector = ConfluenceConnector(
        ConfluenceConfig(
            base_url=_BASE, space_key="ENG", username="me@acme.com", api_token_env="CONF_TOKEN"
        )
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"].startswith("Basic ")
        return httpx.Response(200, json=pages[str(request.url)])

    connector._http = httpx.Client(transport=httpx.MockTransport(handler))
    return connector


def _page(page_id: str, title: str, created: str) -> dict[str, Any]:
    return {
        "id": page_id,
        "title": title,
        "version": {"createdAt": created},
        "_links": {"webui": f"/spaces/ENG/pages/{page_id}"},
    }


_CONFLUENCE_API = {
    f"{_BASE}/api/v2/spaces?keys=ENG": {"results": [{"id": "99"}]},
    f"{_BASE}/api/v2/spaces/99/pages?limit=250": {
        "results": [_page("1", "Old", "2026-01-01T00:00:00.000Z")],
        "_links": {"next": "/wiki/api/v2/spaces/99/pages?limit=250&cursor=abc"},
    },
    f"{_BASE}/api/v2/spaces/99/pages?limit=250&cursor=abc": {
        "results": [_page("2", "New", "2026-06-01T00:00:00.000Z")],
        "_links": {},
    },
    f"{_BASE}/api/v2/pages/2?body-format=storage": {
        "body": {"storage": {"value": "<h1>New</h1><p>Body</p>"}}
    },
}


@pytest.mark.unit
def test_confluence_lists_all_pages_and_fetches_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    connector = _confluence(monkeypatch, _CONFLUENCE_API)
    refs = list(connector.list_documents(since=None))
    assert [r.uri for r in refs] == ["confluence://ENG/1", "confluence://ENG/2"]
    assert refs[1].metadata == {"title": "New", "url": f"{_BASE}/spaces/ENG/pages/2"}
    assert refs[1].mime_type == "text/html"
    assert connector.fetch(refs[1]) == b"<h1>New</h1><p>Body</p>"


@pytest.mark.unit
def test_confluence_since_filters_old_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    connector = _confluence(monkeypatch, _CONFLUENCE_API)
    since = datetime(2026, 3, 1, tzinfo=UTC)
    assert [r.uri for r in connector.list_documents(since)] == ["confluence://ENG/2"]


@pytest.mark.unit
@pytest.mark.parametrize("uri", ["confluence://OTHER/2", "confluence://ENG/../spaces", "x"])
def test_confluence_refuses_foreign_uris(monkeypatch: pytest.MonkeyPatch, uri: str) -> None:
    connector = _confluence(monkeypatch, _CONFLUENCE_API)
    ref = RawDocRef(uri=uri, mime_type="text/html", modified_at=datetime.now(UTC))
    with pytest.raises(PermissionError):
        connector.fetch(ref)


@pytest.mark.unit
def test_confluence_missing_token_env(monkeypatch: pytest.MonkeyPatch) -> None:
    connector = _confluence(monkeypatch, _CONFLUENCE_API)
    monkeypatch.delenv("CONF_TOKEN")
    with pytest.raises(RuntimeError, match="CONF_TOKEN"):
        list(connector.list_documents(since=None))


# ---------------------------------------------------------------------------
# Git
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "url",
    [
        "file:///repo",
        "ext::sh -c id",
        "-uhack",
        "git@host:r.git",
        "https://x:ghp_secret@github.com/o/r.git",
    ],
)
def test_git_rejects_non_https_urls(url: str) -> None:
    with pytest.raises(ValidationError):
        build_connector("git", {"repo_url": url})


@pytest.fixture
def local_repo(tmp_path: Path) -> Path:
    """Create a one-commit repo with two Markdown files."""
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "a.md").write_text("# A", encoding="utf-8")
    (repo / "docs" / "b.md").write_text("# B", encoding="utf-8")

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)  # noqa: S603, S607

    git("init", "-b", "main")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init")
    return repo


@pytest.mark.unit
def test_git_clones_lists_and_fetches(local_repo: Path) -> None:
    # model_construct skips the https-only validator so a local path can be cloned.
    connector = GitConnector(GitConfig.model_construct(repo_url=str(local_repo), branch="main"))
    refs = sorted(connector.list_documents(since=None), key=lambda r: r.uri)
    assert [r.uri for r in refs] == ["a.md", "docs/b.md"]  # nothing from .git/
    assert connector.fetch(refs[1]) == b"# B"
    with pytest.raises(OSError):  # repo internals live outside the work tree
        connector.fetch(dataclasses.replace(refs[0], uri=".git/config"))
    # Commit time != push time, so `since` must not hide files (content_hash dedups later).
    later = refs[0].modified_at + timedelta(days=1)
    assert len(list(connector.list_documents(since=later))) == 2


@pytest.mark.unit
def test_git_fetch_before_list_fails() -> None:
    connector = GitConnector(GitConfig(repo_url="https://example.com/r.git"))
    with pytest.raises(RuntimeError):
        connector.fetch(RawDocRef(uri="a.md", mime_type="", modified_at=datetime.now(UTC)))
