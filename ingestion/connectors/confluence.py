"""Connector that reads pages from one Confluence Cloud space via the REST API v2.

Cloud only: Confluence Data Center has no v2 API.  Authenticates with HTTP
Basic (account email + API token).  The token is never stored in the source
config: the config names an environment variable (the credentials reference)
that holds it.  Pages are fetched in storage format (XHTML), which the HTML
parser handles.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict

from ingestion.connectors.base import RawDocRef

_TIMEOUT = httpx.Timeout(30.0)


class ConfluenceConfig(BaseModel):
    """Config block for ``type: confluence`` sources.

    Attributes:
        base_url:       Confluence site URL (e.g. ``https://acme.atlassian.net/wiki``).
        space_key:      Space to ingest.
        username:       Atlassian account email used for API access.
        api_token_env:  Name of the env var holding the API token.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    base_url: str
    space_key: str
    username: str
    api_token_env: str


class ConfluenceConnector:
    """Lists and downloads current pages from one Confluence space."""

    def __init__(self, config: ConfluenceConfig) -> None:
        self._config = config
        self._base_url = config.base_url.rstrip("/")
        self._http = httpx.Client(timeout=_TIMEOUT)

    def _get(self, url: str) -> dict[str, Any]:
        """GET *url* (query string included) with Basic auth and return the JSON body."""
        # Token is read per request (not in __init__) so building the connector for
        # config validation does not require the secret to be present.
        token = os.environ.get(self._config.api_token_env)
        if not token:
            msg = f"Env var {self._config.api_token_env!r} with Confluence API token is not set"
            raise RuntimeError(msg)
        resp = self._http.get(url, auth=(self._config.username, token))
        resp.raise_for_status()
        body: dict[str, Any] = resp.json()
        return body

    def list_documents(self, since: datetime | None) -> Iterator[RawDocRef]:
        """Yield current pages in the space modified after *since*."""
        key = self._config.space_key
        spaces = self._get(f"{self._base_url}/api/v2/spaces?keys={quote(key)}")["results"]
        if not spaces:
            msg = f"Confluence space {key!r} not found or not visible to {self._config.username!r}"
            raise LookupError(msg)
        # ponytail: full scan each run; v2 has no modified-since filter, CQL search would add one.
        url: str | None = f"{self._base_url}/api/v2/spaces/{spaces[0]['id']}/pages?limit=250"
        while url:
            page = self._get(url)
            for item in page.get("results", []):
                modified_at = datetime.fromisoformat(item["version"]["createdAt"])
                if since is not None and modified_at <= since:
                    continue
                yield RawDocRef(
                    uri=f"confluence://{key}/{item['id']}",
                    mime_type="text/html",
                    modified_at=modified_at,
                    metadata={
                        "title": item["title"],
                        "url": self._base_url + item["_links"]["webui"],
                    },
                )
            # ``next`` is a site-origin-relative path that already includes ``/wiki``.
            next_path = page.get("_links", {}).get("next")
            url = str(httpx.URL(self._base_url).join(next_path)) if next_path else None

    def fetch(self, ref: RawDocRef) -> bytes:
        """Return the storage-format (XHTML) body of the page referenced by ``ref.uri``."""
        space_prefix = f"confluence://{self._config.space_key}/"
        page_id = ref.uri.removeprefix(space_prefix)
        # Numeric-only ids keep the URI from injecting paths into the API URL.
        if not ref.uri.startswith(space_prefix) or not (page_id.isascii() and page_id.isdigit()):
            msg = f"URI {ref.uri!r} does not belong to space {self._config.space_key!r}"
            raise PermissionError(msg)
        page = self._get(f"{self._base_url}/api/v2/pages/{page_id}?body-format=storage")
        storage: str = page["body"]["storage"]["value"]
        return storage.encode()
