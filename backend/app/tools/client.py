"""Allowlisted, typed client for the hospital systems (mock APIs locally).

* Reads and writes are separate, named methods. There is no generic "call any URL" tool.
* Transient failures (5xx, 429, network) are retried a bounded number of times. Writes
  always reuse the SAME idempotency key across retries, so a retry can't cause a duplicate.
* All responses are validated into typed snapshots before use.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx
from careflow_common.logging import correlation_id_var
from pydantic import ValidationError

from app.tools.schemas import (
    BedSnapshot,
    CreateWorkOrderInput,
    EncounterSnapshot,
    EquipmentSnapshot,
    SetBedStatusInput,
    StaffSnapshot,
    TransportSnapshot,
    WorkOrderSnapshot,
)

_TRANSPORT_ERRORS: tuple[type[BaseException], ...] = (httpx.TransportError, OSError)
try:  # Starlette's TestClient may be backed by httpx2
    import httpx2  # type: ignore[import-not-found]

    _TRANSPORT_ERRORS = (*_TRANSPORT_ERRORS, httpx2.TransportError)
except ImportError:  # pragma: no cover
    pass


class ToolError(Exception):
    def __init__(self, code: str, detail: str = "", attempts: int = 0) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.attempts = attempts


class TransientToolError(ToolError):
    """Retries exhausted on 5xx/429/network errors."""


class PermanentToolError(ToolError):
    """4xx or invalid response: retrying will not help."""


class HospitalSystemsClient:
    def __init__(
        self,
        http: Any,
        base_url: str = "",
        *,
        max_attempts: int = 3,
        backoff_seconds: float = 0.2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.http = http
        self.base = base_url.rstrip("/")
        self.max_attempts = max_attempts
        self.backoff = backoff_seconds
        self.sleep = sleep

    # --- transport --------------------------------------------------------------------

    def _request(
        self, method: str, path: str, *, json: dict | None = None, params: dict | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[Any, int]:
        headers = {"x-correlation-id": correlation_id_var.get() or ""}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        last = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                resp = self.http.request(method, f"{self.base}{path}", json=json, params=params, headers=headers)
            except _TRANSPORT_ERRORS as exc:
                last = type(exc).__name__
            else:
                if resp.status_code < 400:
                    return resp.json(), attempt
                if resp.status_code == 429 or resp.status_code >= 500:
                    last = f"HTTP_{resp.status_code}"
                else:
                    raise PermanentToolError(f"HTTP_{resp.status_code}", path, attempts=attempt)
            if attempt < self.max_attempts and self.backoff:
                self.sleep(self.backoff * (2 ** (attempt - 1)))
        raise TransientToolError(last or "UNKNOWN", path, attempts=self.max_attempts)

    @staticmethod
    def _parse(model, data):
        try:
            if isinstance(data, list):
                return [model.model_validate(d) for d in data]
            return model.model_validate(data)
        except ValidationError as exc:
            raise PermanentToolError("INVALID_RESPONSE", model.__name__) from exc

    # --- reads ------------------------------------------------------------------------

    def get_bed(self, bed_id: str) -> BedSnapshot:
        return self._parse(BedSnapshot, self._request("GET", f"/beds/{bed_id}")[0])

    def list_beds(self, ward: str, status: str | None = None) -> list[BedSnapshot]:
        params = {"ward": ward} | ({"status": status} if status else {})
        return self._parse(BedSnapshot, self._request("GET", "/beds", params=params)[0])

    def get_encounter(self, encounter_id: str) -> EncounterSnapshot:
        return self._parse(EncounterSnapshot, self._request("GET", f"/ehr/encounters/{encounter_id}")[0])

    def list_roster(self, ward: str) -> list[StaffSnapshot]:
        return self._parse(StaffSnapshot, self._request("GET", "/housekeeping/roster", params={"ward": ward})[0])

    def list_equipment(self, ward: str) -> list[EquipmentSnapshot]:
        return self._parse(EquipmentSnapshot, self._request("GET", "/resources/equipment", params={"ward": ward})[0])

    def get_transport(self) -> TransportSnapshot:
        return self._parse(TransportSnapshot, self._request("GET", "/resources/transport")[0])

    def get_work_order(self, work_order_id: str) -> WorkOrderSnapshot:
        return self._parse(WorkOrderSnapshot, self._request("GET", f"/housekeeping/work-orders/{work_order_id}")[0])

    # --- writes (only reachable through the policy gateway) ---------------------------

    def create_work_order(self, body: CreateWorkOrderInput, idempotency_key: str) -> tuple[WorkOrderSnapshot, int]:
        data, attempts = self._request(
            "POST", "/housekeeping/work-orders", json=body.model_dump(mode="json"), idempotency_key=idempotency_key
        )
        return self._parse(WorkOrderSnapshot, data), attempts

    def set_bed_status(self, body: SetBedStatusInput, idempotency_key: str) -> tuple[BedSnapshot, int]:
        data, attempts = self._request(
            "PUT",
            f"/beds/{body.bed_id}/status",
            json=body.model_dump(mode="json", exclude={"bed_id"}),
            idempotency_key=idempotency_key,
        )
        return self._parse(BedSnapshot, data), attempts


# The complete tool allowlist. Agents can use only these; writes go via the gateway.
READ_TOOLS = frozenset(
    {"get_bed", "list_beds", "get_encounter", "list_roster", "list_equipment", "get_transport", "get_work_order"}
)
WRITE_TOOLS = frozenset({"create_work_order", "set_bed_status"})
