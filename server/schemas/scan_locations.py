"""Request and response schemas for Scan Locations."""

from pydantic import BaseModel, Field

from homebox_companion.location_scan.models import (
    CommitOutcome,
    ConflictResolution,
    ResolvedPlan,
    ScanJobState,
    ScanProposal,
)


class AnalyzeRequest(BaseModel):
    root_name: str
    parent_entity_id: str | None = None
    fixture_response: str


class AnalyzeResponse(BaseModel):
    job_id: str
    proposal: ScanProposal
    warnings: list[str] = Field(default_factory=list)


class JobResponse(BaseModel):
    job_id: str
    state: ScanJobState
    proposal: ScanProposal
    plan: ResolvedPlan | None = None


class DryRunResponse(ResolvedPlan):
    summary: str


class CommitRequest(BaseModel):
    revision: str
    idempotency_key: str = Field(min_length=1)


class ResumeRequest(BaseModel):
    resolutions: list[ConflictResolution] = Field(default_factory=list)


__all__ = [
    "AnalyzeRequest",
    "AnalyzeResponse",
    "CommitOutcome",
    "CommitRequest",
    "DryRunResponse",
    "JobResponse",
    "ResumeRequest",
]
