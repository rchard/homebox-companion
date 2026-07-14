"""Data contracts for the Scan Locations mode.

These models are the binding interface between the vision proposal pipeline
(validation.py), the persisted scan-job store (store.py), and the Homebox
commit engine (commit.py). Field semantics follow SPEC.md sections 6.2, 4.1,
and 7.2-7.5 of the scan-locations spec.
"""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ObservationVisibility(StrEnum):
    FULL = "full"
    PARTIAL = "partial"
    OCCLUDED = "occluded"


class ShelfVisibility(StrEnum):
    CLEAR = "clear"
    PARTIAL = "partial"
    UNCERTAIN = "uncertain"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Observation(BaseModel):
    """One sighting of a shelving unit in one frame."""

    frame_id: str
    bbox_norm: list[float] = Field(min_length=4, max_length=4)
    identity_anchors: list[str]
    visibility: ObservationVisibility


class ScanShelf(BaseModel):
    """One proposed shelf within a unit."""

    node_id: str
    number: int = Field(ge=1)
    label: str
    evidence_frames: list[str]
    visibility: ShelfVisibility
    confidence: Confidence
    user_named: bool = False
    manual: bool = False


class ScanUnit(BaseModel):
    """One proposed shelving unit."""

    node_id: str
    name: str
    order: int = Field(ge=1)
    shelf_count: int = Field(ge=0)
    observations: list[Observation]
    shelves: list[ScanShelf]
    needs_review: bool = False
    user_named: bool = False
    manual: bool = False


class ScanProposal(BaseModel):
    """The reviewed/editable tree proposed from a photo batch."""

    root_name: str
    parent_entity_id: str | None = None
    units: list[ScanUnit]
    needs_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)


class PlanNode(BaseModel):
    """One location to create, in a fully resolved dry-run plan.

    ``parent_node_id`` is None only for the root node; every other node's
    parent is another node in the same plan. ``description`` carries D6
    provenance text (scan date, source frames, anchors).
    """

    node_id: str
    name: str
    description: str = ""
    parent_node_id: str | None = None


class TreeSnapshot(BaseModel):
    """Fingerprint of the commit target's existing subtree (spec 7.4).

    ``entries`` maps entity UUID -> (name, parent UUID or None), covering the
    chosen parent (if any) and its direct children at dry-run time.
    """

    parent_entity_id: str | None = None
    entries: dict[str, tuple[str, str | None]] = Field(default_factory=dict)
    fingerprint: str = ""


class ResolvedPlan(BaseModel):
    """Validated, collision-resolved creation plan produced by the dry run."""

    nodes: list[PlanNode]
    snapshot: TreeSnapshot
    revision: str
    warnings: list[str] = Field(default_factory=list)


class ScanJobState(StrEnum):
    DRAFT = "draft"
    REVIEWED = "reviewed"
    COMMITTING = "committing"
    DONE = "done"
    FAILED_RESUMABLE = "failed_resumable"
    ABANDONED = "abandoned"


class JournalEntry(BaseModel):
    """Record of one successful entity creation (spec 7.3).

    Written atomically BEFORE the next create is attempted. Resume trusts
    only these UUIDs; it never adopts an entity by name match.
    """

    node_id: str
    entity_id: str
    name: str
    parent_entity_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ScanJob(BaseModel):
    """Persisted scan job: proposal lifecycle + commit journal (spec 4.1)."""

    job_id: str
    owner: str
    state: ScanJobState = ScanJobState.DRAFT
    proposal: ScanProposal
    plan: ResolvedPlan | None = None
    idempotency_key: str | None = None
    journal: list[JournalEntry] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None
    error: str | None = None


class ConflictKind(StrEnum):
    NAME_EXISTS = "name_exists"
    UNJOURNALED_MATCH = "unjournaled_match"
    PARENT_MISSING = "parent_missing"
    TREE_DRIFT = "tree_drift"


class Conflict(BaseModel):
    """A condition requiring explicit user resolution (spec 7.3/7.5)."""

    kind: ConflictKind
    node_id: str | None = None
    entity_id: str | None = None
    detail: str = ""


class ResolutionAction(StrEnum):
    ADOPT = "adopt"
    RENAME = "rename"
    SKIP = "skip"
    CANCEL = "cancel"


class ConflictResolution(BaseModel):
    """User's answer to one Conflict."""

    node_id: str
    action: ResolutionAction
    new_name: str | None = None
    adopt_entity_id: str | None = None


class NodeResult(BaseModel):
    """Outcome for one plan node after commit/resume."""

    node_id: str
    entity_id: str | None = None
    created: bool = False
    skipped: bool = False
    error: str | None = None


class CommitOutcome(BaseModel):
    """Result of a commit or resume attempt (spec 7.2-7.4)."""

    job_id: str
    state: ScanJobState
    results: list[NodeResult] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    verified_by_readback: bool = False
    error: str | None = None
