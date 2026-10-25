"""Connector that reads documents from a directory on the local filesystem."""

from __future__ import annotations

import stat
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from ingestion.connectors.base import RawDocRef


class LocalFsConfig(BaseModel):
    """Config block for ``type: local_fs`` sources.

    Attributes:
        root: Directory to ingest from.
        glob: Pattern (relative to *root*) selecting files to ingest.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    root: str
    glob: str = "**/*"


class LocalFsConnector:
    """Lists and reads files under a root directory."""

    def __init__(self, config: LocalFsConfig) -> None:
        self._root = Path(config.root).resolve()
        self._glob = config.glob

    def list_documents(self, since: datetime | None) -> Iterator[RawDocRef]:
        """Yield files under the root modified after *since*."""
        for path in self._root.glob(self._glob):
            try:
                st = path.lstat()
            except OSError:  # file removed mid-listing
                continue
            # lstat: symlinks are skipped, since fetch() would refuse ones leaving the root.
            if not stat.S_ISREG(st.st_mode):
                continue
            modified_at = datetime.fromtimestamp(st.st_mtime, tz=UTC)
            if since is not None and modified_at <= since:
                continue
            # Root-relative so doc ids survive the directory being mounted elsewhere.
            uri = path.relative_to(self._root).as_posix()
            yield RawDocRef(uri=uri, mime_type="", modified_at=modified_at)

    def fetch(self, ref: RawDocRef) -> bytes:
        """Read the root-relative file at ``ref.uri``; refuses paths outside the root."""
        path = (self._root / ref.uri).resolve()
        if not path.is_relative_to(self._root):
            msg = f"Path {ref.uri!r} is outside connector root {str(self._root)!r}"
            raise PermissionError(msg)
        return path.read_bytes()
