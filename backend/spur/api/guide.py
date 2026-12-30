"""The methods guide of a case: what fits the evidence, and what this data can never show."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from spur.agents.methods import BLIND_SPOTS, fitting_methods
from spur.api.access import Database, role_needed
from spur.api.cases import READERS, CaseId, find_case, rows
from spur.verification.claims import LedgerEntry

router = APIRouter(prefix="/cases", tags=["guide"], dependencies=[role_needed(*READERS)])


class MethodView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    name: str
    how_it_works: str
    signs: str
    innocent: str
    not_shown: str
    source_name: str
    source_url: str


class BlindSpot(BaseModel):
    name: str
    needed: str


class Guide(BaseModel):
    methods: list[MethodView]
    blind_spots: list[BlindSpot]
    note: str = "A card explains a method. It does not say that this customer used it."


@router.get("/{case_id}/guide")
def get_guide(case_id: CaseId, db: Database) -> Guide:
    """Use the evidence of the newest run. Without a run there is no evidence, so no cards."""
    run_id = find_case(db, case_id)["run_id"]
    calls = rows(
        db,
        """SELECT number, tool, inputs, facts, record_ids AS records, result AS rows
           FROM ops.tool_calls WHERE run_id = %s ORDER BY number""",
        (run_id,),
    )
    found = fitting_methods([LedgerEntry(**call) for call in calls])
    return Guide(
        methods=[MethodView.model_validate(method) for method in found],
        blind_spots=[BlindSpot(name=name, needed=needed) for name, needed in BLIND_SPOTS],
    )
