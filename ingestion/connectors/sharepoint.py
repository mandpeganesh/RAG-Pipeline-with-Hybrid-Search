"""Connector that reads files from a SharePoint document library via Microsoft Graph.

Authenticates with the OAuth2 client-credentials flow.  The client secret is
never stored in the source config: the config names an environment variable
(the credentials reference) that holds it.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from ingestion.connectors.base import RawDocRef

_GRAPH = "https://graph.microsoft.com/v1.0"
_TIMEOUT = httpx.Timeout(30.0)
# Refresh the token this long before Entra says it expires.
_TOKEN_SKEW_S = 60


class SharePointConfig(BaseModel):
    """Config block for ``type: sharepoint`` sources.

    Attributes:
        tenant_id:          Entra ID (Azure AD) tenant id.
        client_id:          App registration client id.
        client_secret_env:  Name of the env var holding the client secret.
        drive_id:           Graph drive id of the document library to ingest.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str
    client_id: str
    client_secret_env: str
    drive_id: str


class SharePointConnector:
    """Lists and downloads files from one SharePoint drive."""

    def __init__(self, config: SharePointConfig) -> None:
        self._config = config
        self._http = httpx.Client(timeout=_TIMEOUT, follow_redirects=True)
        self._token_expires_at = 0.0

    def _client(self) -> httpx.Client:
        """Return the Graph client, fetching a new app-only token only when it is near expiry."""
        if time.monotonic() < self._token_expires_at:
            return self._http
        secret = os.environ.get(self._config.client_secret_env)
        if not secret:
            msg = f"Env var {self._config.client_secret_env!r} with SharePoint secret is not set"
            raise RuntimeError(msg)
        token_resp = httpx.post(
            f"https://login.microsoftonline.com/{self._config.tenant_id}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": self._config.client_id,
                "client_secret": secret,
                "scope": "https://graph.microsoft.com/.default",
            },
            timeout=_TIMEOUT,
        )
        token_resp.raise_for_status()
        token: dict[str, Any] = token_resp.json()
        self._http.headers["Authorization"] = f"Bearer {token['access_token']}"
        self._token_expires_at = time.monotonic() + int(token["expires_in"]) - _TOKEN_SKEW_S
        return self._http

    def list_documents(self, since: datetime | None) -> Iterator[RawDocRef]:
        """Yield files in the drive (recursively) modified after *since*."""
        # ponytail: full delta scan each run; persist the deltaLink if drives get large.
        url: str | None = f"{_GRAPH}/drives/{self._config.drive_id}/root/delta"
        while url:
            # Token is checked per page so long listings survive token expiry.
            resp = self._client().get(url)
            resp.raise_for_status()
            page: dict[str, Any] = resp.json()
            for item in page.get("value", []):
                if "file" not in item or "deleted" in item:
                    continue
                modified_at = datetime.fromisoformat(item["lastModifiedDateTime"])
                if since is not None and modified_at <= since:
                    continue
                # The URI is an opaque item id, so pass the real name for MIME/title fallback.
                metadata = {"filename": item["name"], "url": item.get("webUrl", "")}
                author = item.get("createdBy", {}).get("user", {}).get("displayName")
                if author:
                    metadata["author"] = author
                yield RawDocRef(
                    uri=f"sharepoint://{self._config.drive_id}/{item['id']}",
                    mime_type=item["file"].get("mimeType", ""),
                    modified_at=modified_at,
                    metadata=metadata,
                )
            url = page.get("@odata.nextLink")

    def fetch(self, ref: RawDocRef) -> bytes:
        """Download the file content referenced by ``ref.uri``."""
        drive_prefix = f"sharepoint://{self._config.drive_id}/"
        if not ref.uri.startswith(drive_prefix):
            msg = f"URI {ref.uri!r} does not belong to drive {self._config.drive_id!r}"
            raise PermissionError(msg)
        item_id = ref.uri[len(drive_prefix) :]
        resp = self._client().get(
            f"{_GRAPH}/drives/{self._config.drive_id}/items/{item_id}/content"
        )
        resp.raise_for_status()
        return resp.content
