"""Connector that ingests files from one branch of a remote Git repository.

Each listing shallow-clones the branch into a temp dir with the ``git`` CLI and
delegates file enumeration and reads to ``LocalFsConnector``.  An access token
for private repos is never stored in the source config: the config names an
environment variable (the credentials reference) that holds it, and the token
reaches git through env-based config, never argv or the clone URL.
"""

from __future__ import annotations

import base64
import dataclasses
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, field_validator

from ingestion.connectors.base import RawDocRef
from ingestion.connectors.local_fs import LocalFsConfig, LocalFsConnector

_TIMEOUT_S = 300


class GitConfig(BaseModel):
    """Config block for ``type: git`` sources.

    Attributes:
        repo_url:   HTTPS clone URL.
        branch:     Branch to ingest.
        glob:       Pattern selecting files within the repo.
        token_env:  Name of the env var holding an access token, if needed.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    repo_url: str
    branch: str = "main"
    glob: str = "**/*"
    token_env: str | None = None

    @field_validator("repo_url")
    @classmethod
    def _https_only(cls, v: str) -> str:
        # Blocks file://, ssh, ext:: (runs commands) and "-..." option injection.
        if not v.startswith("https://"):
            msg = "repo_url must start with https://"
            raise ValueError(msg)
        # Credentials belong in token_env, not in a URL that lands in argv and logs.
        if "@" in urlsplit(v).netloc:
            msg = "repo_url must not embed credentials; use token_env"
            raise ValueError(msg)
        return v


class GitConnector:
    """Lists and reads files from a shallow clone of one branch."""

    def __init__(self, config: GitConfig) -> None:
        self._config = config
        self._clone: LocalFsConnector | None = None
        # TemporaryDirectory removes itself on GC and handles read-only pack files on Windows.
        self._tmp: tempfile.TemporaryDirectory[str] | None = None

    def _git(self, *args: str, env: dict[str, str] | None = None) -> str:
        """Run git with *args* and return stdout."""
        git = shutil.which("git")
        if git is None:
            msg = "git executable not found on PATH"
            raise RuntimeError(msg)
        # Fixed arg list, resolved binary, no shell; repo_url is validated as https://.
        result = subprocess.run(  # noqa: S603
            [git, *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_S,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
        )
        if result.returncode != 0:
            # Surface git's reason (bad branch, 403, ...); the token is in env, never here.
            msg = f"git {args[0]} failed ({result.returncode}): {result.stderr.strip()}"
            raise RuntimeError(msg)
        return result.stdout

    def _auth_env(self) -> dict[str, str]:
        """Return git env-config carrying the token as an HTTP header (empty if public)."""
        if self._config.token_env is None:
            return {}
        token = os.environ.get(self._config.token_env)
        if not token:
            msg = f"Env var {self._config.token_env!r} with Git token is not set"
            raise RuntimeError(msg)
        # GitHub wants "x-access-token"; GitLab accepts any username with a PAT.
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        return {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        }

    def list_documents(self, since: datetime | None) -> Iterator[RawDocRef]:  # noqa: ARG002
        """Clone the branch afresh and yield every matching file.

        *since* is ignored: a commit's timestamp is when it was authored, not when it
        reached the branch (late pushes, force-push rollbacks), so it can't safely
        filter.  Downstream ``content_hash`` diffing skips unchanged files.
        """
        # ponytail: full shallow clone every run; persist the last ingested HEAD SHA
        # (compare via `git ls-remote`) to skip unchanged branches, and check out only
        # paths matching the glob if monorepos make the full checkout too heavy.
        self._clone = None
        if self._tmp is not None:
            self._tmp.cleanup()  # drop the previous clone
        self._tmp = tempfile.TemporaryDirectory(prefix="git-connector-", ignore_cleanup_errors=True)
        # Repo internals live outside the work tree, so LocalFs never sees (or serves) .git/.
        git_dir = str(Path(self._tmp.name, "git"))
        work_dir = Path(self._tmp.name, "work")
        cfg = self._config
        self._git(
            "clone",
            "--depth=1",
            "--single-branch",
            "--no-tags",
            f"--branch={cfg.branch}",
            f"--separate-git-dir={git_dir}",
            "--",
            cfg.repo_url,
            str(work_dir),
            env=self._auth_env(),
        )
        (work_dir / ".git").unlink()  # gitlink file pointing at git_dir
        # A depth-1 clone has no per-file history, so every file gets the HEAD commit time.
        head_at = datetime.fromtimestamp(
            int(self._git(f"--git-dir={git_dir}", "log", "-1", "--format=%ct")), tz=UTC
        )
        self._clone = LocalFsConnector(LocalFsConfig(root=str(work_dir), glob=cfg.glob))
        for ref in self._clone.list_documents(None):
            yield dataclasses.replace(ref, modified_at=head_at)

    def fetch(self, ref: RawDocRef) -> bytes:
        """Read the repo-relative file at ``ref.uri`` from the latest clone."""
        if self._clone is None:
            msg = "fetch() called before list_documents(); no clone to read from"
            raise RuntimeError(msg)
        return self._clone.fetch(ref)
