"""Connector that reads objects from an S3 (or S3-compatible, e.g. MinIO) bucket.

Credentials come from the default boto3 credential chain (env vars, shared
config, instance role); no secrets live in the source config.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any

import boto3
from pydantic import BaseModel, ConfigDict

from ingestion.connectors.base import RawDocRef


class S3Config(BaseModel):
    """Config block for ``type: s3`` sources.

    Attributes:
        bucket:       Bucket name.
        prefix:       Key prefix to restrict ingestion to.
        region:       AWS region; ``None`` uses the boto3 default.
        endpoint_url: Custom endpoint for S3-compatible stores (e.g. MinIO).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    bucket: str
    prefix: str = ""
    region: str | None = None
    endpoint_url: str | None = None


class S3Connector:
    """Lists and downloads objects under a bucket prefix."""

    def __init__(self, config: S3Config) -> None:
        self._bucket = config.bucket
        self._prefix = config.prefix
        self._client: Any = boto3.client(
            "s3", region_name=config.region, endpoint_url=config.endpoint_url
        )

    def list_documents(self, since: datetime | None) -> Iterator[RawDocRef]:
        """Yield objects under the prefix modified after *since*."""
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=self._prefix):
            for obj in page.get("Contents", []):
                key: str = obj["Key"]
                modified_at: datetime = obj["LastModified"]
                if key.endswith("/") or (since is not None and modified_at <= since):
                    continue
                # ListObjectsV2 carries no Content-Type; the normalizer guesses from the key.
                yield RawDocRef(
                    uri=f"s3://{self._bucket}/{key}", mime_type="", modified_at=modified_at
                )

    def fetch(self, ref: RawDocRef) -> bytes:
        """Download the object referenced by ``ref.uri``."""
        bucket_prefix = f"s3://{self._bucket}/"
        if not ref.uri.startswith(bucket_prefix):
            msg = f"URI {ref.uri!r} does not belong to bucket {self._bucket!r}"
            raise PermissionError(msg)
        response = self._client.get_object(Bucket=self._bucket, Key=ref.uri[len(bucket_prefix) :])
        body: bytes = response["Body"].read()
        return body
