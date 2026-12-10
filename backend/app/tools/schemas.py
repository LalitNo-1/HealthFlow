"""Typed inputs/outputs for every tool. External responses are untrusted and validated too."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from careflow_common.domain import (
    BED_ID_PATTERN,
    BedStatus,
    CleaningCategory,
    WorkOrderStatus,
)
from pydantic import BaseModel, ConfigDict, Field


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Out(BaseModel):
    # External systems may add fields; we keep only what we model.
    model_config = ConfigDict(extra="ignore", frozen=True)


class BedSnapshot(_Out):
    bed_id: str = Field(pattern=BED_ID_PATTERN)
    ward: str
    status: BedStatus
    isolation_flag: bool
    required_cleaning: CleaningCategory
    current_encounter_id: str | None = None
    version: int


class EncounterSnapshot(_Out):
    encounter_id: str
    bed_id: str
    ward: str
    status: Literal["admitted", "discharged"]


class StaffSnapshot(_Out):
    staff_id: str
    role: str
    ward: str
    on_shift: bool


class EquipmentSnapshot(_Out):
    equipment_id: str
    kind: str
    ward: str
    available: bool


class TransportSnapshot(_Out):
    available: int


class WorkOrderSnapshot(_Out):
    work_order_id: str
    bed_id: str
    ward: str
    cleaning_category: CleaningCategory
    priority: str
    status: WorkOrderStatus
    assigned_to: str | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None
    completed_by: str | None = None


class CreateWorkOrderInput(_In):
    bed_id: str = Field(pattern=BED_ID_PATTERN)
    cleaning_category: CleaningCategory
    priority: Literal["routine", "urgent"]
    requested_by: str = Field(max_length=64)
    correlation_id: str | None = Field(default=None, max_length=128)


class SetBedStatusInput(_In):
    bed_id: str = Field(pattern=BED_ID_PATTERN)
    # Allowlist: the ONLY status this system may ever write is "ready".
    status: Literal["ready"]
    actor: str = Field(max_length=64)
    reason: str | None = Field(default=None, max_length=200)
