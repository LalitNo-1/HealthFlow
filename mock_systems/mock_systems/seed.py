"""Deterministic synthetic seed data.

Every identifier is `SYN-` prefixed. No names, dates of birth, diagnoses, or any clinical
content exist anywhere in this dataset - only the minimum needed for bed logistics.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from careflow_common.domain import BedStatus, CleaningCategory


@dataclass
class Bed:
    bed_id: str
    ward: str
    status: BedStatus
    isolation_flag: bool
    required_cleaning: CleaningCategory
    current_encounter_id: str | None
    version: int = 1


@dataclass
class Encounter:
    encounter_id: str
    bed_id: str
    ward: str
    status: str  # admitted | discharged  (logistics status only, no clinical data)


@dataclass
class StaffMember:
    staff_id: str
    role: str  # housekeeper | inspector | bed_manager
    ward: str
    on_shift: bool


@dataclass
class Equipment:
    equipment_id: str
    kind: str  # cleaning_cart | uv_disinfection_unit
    ward: str
    available: bool


@dataclass
class Porter:
    porter_id: str
    available: bool


@dataclass
class SeedData:
    beds: dict[str, Bed] = field(default_factory=dict)
    encounters: dict[str, Encounter] = field(default_factory=dict)
    roster: list[StaffMember] = field(default_factory=list)
    equipment: list[Equipment] = field(default_factory=list)
    porters: list[Porter] = field(default_factory=list)


WARDS: dict[str, int] = {"SYN-WARD-3A": 12, "SYN-WARD-4B": 10, "SYN-WARD-ICU1": 6}
# Beds flagged for isolation (require isolation_deep_clean).
ISOLATION_BEDS = {"SYN-BED-3A-07", "SYN-BED-4B-03", "SYN-BED-ICU1-02"}
# Beds left empty & ready at boot (the rest are occupied).
READY_AT_BOOT = {"SYN-BED-3A-12", "SYN-BED-4B-10"}


def _ward_code(ward: str) -> str:
    return ward.removeprefix("SYN-WARD-")


def build_seed(epoch: int = 0) -> SeedData:
    """`epoch` changes only encounter ids (SYN-ENC-<epoch:04d><n:04d>), so each mock reset
    represents NEW patients - a replayed demo is a new turnover, not a stale duplicate."""
    data = SeedData()
    enc_no = 1000
    for ward, n in WARDS.items():
        code = _ward_code(ward)
        for i in range(1, n + 1):
            bed_id = f"SYN-BED-{code}-{i:02d}"
            isolation = bed_id in ISOLATION_BEDS
            occupied = bed_id not in READY_AT_BOOT
            enc_id = None
            if occupied:
                enc_no += 1
                enc_id = f"SYN-ENC-{epoch % 10000:04d}{enc_no:04d}"
                data.encounters[enc_id] = Encounter(enc_id, bed_id, ward, "admitted")
            data.beds[bed_id] = Bed(
                bed_id=bed_id,
                ward=ward,
                status=BedStatus.OCCUPIED if occupied else BedStatus.READY,
                isolation_flag=isolation,
                required_cleaning=(
                    CleaningCategory.ISOLATION_DEEP_CLEAN if isolation else CleaningCategory.DISCHARGE_TERMINAL
                ),
                current_encounter_id=enc_id,
            )

    staff_no = 100
    for ward in WARDS:
        for role, count in (("housekeeper", 3), ("inspector", 1), ("bed_manager", 1)):
            for k in range(count):
                staff_no += 1
                # Third housekeeper on each ward is off shift, to exercise roster checks.
                data.roster.append(
                    StaffMember(f"SYN-STAFF-{staff_no:03d}", role, ward, on_shift=not (role == "housekeeper" and k == 2))
                )
        code = _ward_code(ward)
        data.equipment.append(Equipment(f"SYN-EQ-{code}-CART1", "cleaning_cart", ward, True))
        data.equipment.append(Equipment(f"SYN-EQ-{code}-CART2", "cleaning_cart", ward, True))
        data.equipment.append(Equipment(f"SYN-EQ-{code}-UV1", "uv_disinfection_unit", ward, True))

    data.porters = [Porter(f"SYN-PORTER-{i:02d}", available=i <= 3) for i in range(1, 6)]
    return data
