"""Registry mapping a source's ``connector_type`` to its config model and connector.

``build_connector`` validates the source's ``connector_config`` against the
type's Pydantic model, so calling it at registration time doubles as config
validation.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from ingestion.connectors.base import SourceConnector
from ingestion.connectors.confluence import ConfluenceConfig, ConfluenceConnector
from ingestion.connectors.git import GitConfig, GitConnector
from ingestion.connectors.local_fs import LocalFsConfig, LocalFsConnector
from ingestion.connectors.s3 import S3Config, S3Connector
from ingestion.connectors.sharepoint import SharePointConfig, SharePointConnector


class UnknownConnectorTypeError(ValueError):
    """Raised when a source names a connector type that is not registered.

    Attributes:
        code: Stable error code surfaced to API clients.
    """

    code = "unknown_connector_type"

    def __init__(self, connector_type: str) -> None:
        super().__init__(f"Unknown connector type {connector_type!r}")


_REGISTRY: dict[str, tuple[type[BaseModel], Callable[[Any], SourceConnector]]] = {
    "local_fs": (LocalFsConfig, LocalFsConnector),
    "s3": (S3Config, S3Connector),
    "sharepoint": (SharePointConfig, SharePointConnector),
    "confluence": (ConfluenceConfig, ConfluenceConnector),
    "git": (GitConfig, GitConnector),
}


def build_connector(connector_type: str, config: dict[str, Any]) -> SourceConnector:
    """Validate *config* for *connector_type* and return a ready connector.

    Raises:
        UnknownConnectorTypeError: *connector_type* is not registered.
        pydantic.ValidationError: *config* does not match the type's config model.
    """
    try:
        config_model, factory = _REGISTRY[connector_type]
    except KeyError:
        raise UnknownConnectorTypeError(connector_type) from None
    return factory(config_model.model_validate(config))
