"""Connector authentication: managed-identity bearer tokens for the hospital system APIs.

Locally (mocks) there is no auth. In Azure, set CAREFLOW_HOSPITAL_API_SCOPE and the worker's
user-assigned managed identity obtains tokens for that scope (cached and refreshed by
azure-identity). No connector secrets exist anywhere in configuration.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import httpx

from app.config import Settings


class ManagedIdentityAuth(httpx.Auth):
    def __init__(self, credential: Any, scope: str) -> None:
        self.credential = credential
        self.scope = scope

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        request.headers["Authorization"] = f"Bearer {self.credential.get_token(self.scope).token}"
        yield request


def connector_auth(settings: Settings, credential: Any = None) -> httpx.Auth | None:
    if not settings.hospital_api_scope:
        return None
    if credential is None:  # pragma: no cover - requires Azure
        from azure.identity import DefaultAzureCredential

        credential = DefaultAzureCredential()
    return ManagedIdentityAuth(credential, settings.hospital_api_scope)
