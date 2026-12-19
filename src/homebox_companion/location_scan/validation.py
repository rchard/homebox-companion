"""Validation and normalization for Scan Locations vision proposals."""

import json
from typing import Annotated, Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from homebox_companion.location_scan.models import (
    Confidence,
    Observation,
    ScanProposal,
    ScanShelf,
    ScanUnit,
    ShelfVisibility,
)

PROPOSAL_JSON_SCHEMA: dict[str, object] = {
    "type": "json_schema",
    "json_schema": {
        "name": "scan_location_proposal",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "root": {"type": "string"},
                "units": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "order": {"type": "integer", "minimum": 1},
                            "shelf_count": {"type": "integer", "minimum": 0},
                            "observations": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "frame_id": {"type": "string"},
                                        "bbox_norm": {
                                            "type": "array",
                                            "items": {"type": "number", "minimum": 0, "maximum": 1},
                                            "minItems": 4,
                                            "maxItems": 4,
                                        },
                                        "identity_anchors": {"type": "array", "items": {"type": "string"}},
                                        "visibility": {"type": "string", "enum": ["full", "partial", "occluded"]},
                                    },
                                    "required": ["frame_id", "bbox_norm", "identity_anchors", "visibility"],
                                    "additionalProperties": False,
                                },
                            },
                            "shelves": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "number": {"type": "integer", "minimum": 1},
                                        "label": {"type": "string"},
                                        "evidence_frames": {"type": "array", "items": {"type": "string"}},
                                        "visibility": {
                                            "type": "string",
                                            "enum": ["clear", "partial", "uncertain"],
                                        },
                                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                                    },
                                    "required": ["number", "label", "evidence_frames", "visibility", "confidence"],
                                    "additionalProperties": False,
                                },
                            },
                            "needs_review": {"type": "boolean"},
                        },
                        "required": ["id", "order", "shelf_count", "observations", "shelves", "needs_review"],
                        "additionalProperties": False,
                    },
                },
                "needs_review": {"type": "boolean"},
                "review_reasons": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["root", "units", "needs_review", "review_reasons"],
            "additionalProperties": False,
        },
    },
}


class ProposalParseError(Exception):
    """Raised when model output is not a structurally usable proposal."""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _LlmObservation(_StrictModel):
    frame_id: str
    bbox_norm: list[Annotated[float, Field(ge=0, le=1)]] = Field(min_length=4, max_length=4)
    identity_anchors: list[str]
    visibility: Literal["full", "partial", "occluded"]


class _LlmShelf(_StrictModel):
    number: int = Field(ge=1)
    label: str
    evidence_frames: list[str]
    visibility: Literal["clear", "partial", "uncertain"]
    confidence: Literal["high", "medium", "low"]


class _LlmUnit(_StrictModel):
    id: str
    order: int = Field(ge=1)
    shelf_count: int = Field(ge=0)
    observations: list[_LlmObservation]
    shelves: list[_LlmShelf]
    needs_review: bool


class _LlmProposal(_StrictModel):
    root: str
    units: list[_LlmUnit]
    needs_review: bool
    review_reasons: list[str]


def _validation_violations(exc: ValidationError) -> list[str]:
    violations: list[str] = []
    for error in exc.errors(include_url=False, include_context=False, include_input=False):
        location = ".".join(str(part) for part in error["loc"])
        violations.append(f"{location}: {error['msg']}")
    return violations


def parse_llm_proposal(raw: str, root_name: str, parent_entity_id: str | None) -> ScanProposal:
    """Parse, deterministically normalize, and bind an LLM proposal."""
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProposalParseError(f"unparseable JSON: {exc.msg} at line {exc.lineno} column {exc.colno}") from exc

    try:
        llm = _LlmProposal.model_validate(value)
    except ValidationError as exc:
        violations = _validation_violations(exc)
        raise ProposalParseError("proposal structure violations: " + "; ".join(violations)) from exc

    orders = [unit.order for unit in llm.units]
    duplicate_orders = sorted(order for order in set(orders) if orders.count(order) > 1)
    if duplicate_orders:
        raise ProposalParseError(f"duplicate unit order values: {duplicate_orders}")

    warnings = list(llm.review_reasons)
    ordered_units = sorted(llm.units, key=lambda unit: unit.order)
    if [unit.order for unit in ordered_units] != list(range(1, len(ordered_units) + 1)):
        warnings.append("Unit orders were non-contiguous and were renumbered from 1.")

    units: list[ScanUnit] = []
    for unit_index, source_unit in enumerate(ordered_units, start=1):
        shelf_numbers = [shelf.number for shelf in source_unit.shelves]
        if any(current >= following for current, following in zip(shelf_numbers, shelf_numbers[1:], strict=False)):
            raise ProposalParseError(
                f"unit {source_unit.id!r} shelf numbers are not strictly increasing: {shelf_numbers}"
            )

        if source_unit.shelf_count != len(source_unit.shelves):
            warnings.append(
                f"Unit {source_unit.id!r} shelf_count was {source_unit.shelf_count}; "
                f"normalized to {len(source_unit.shelves)}."
            )
        if shelf_numbers != list(range(1, len(source_unit.shelves) + 1)):
            warnings.append(f"Unit {source_unit.id!r} shelf numbers were non-contiguous and were renumbered from 1.")

        unit_node_id = f"u{unit_index}"
        shelves = [
            ScanShelf(
                node_id=f"{unit_node_id}s{shelf_index}",
                number=shelf_index,
                label=shelf.label,
                evidence_frames=shelf.evidence_frames,
                visibility=ShelfVisibility(shelf.visibility),
                confidence=Confidence(shelf.confidence),
            )
            for shelf_index, shelf in enumerate(source_unit.shelves, start=1)
        ]
        units.append(
            ScanUnit(
                node_id=unit_node_id,
                name=source_unit.id,
                order=unit_index,
                shelf_count=len(shelves),
                observations=[
                    Observation.model_validate(observation.model_dump()) for observation in source_unit.observations
                ],
                shelves=shelves,
                needs_review=source_unit.needs_review,
            )
        )

    if len(warnings) > len(llm.review_reasons):
        logger.warning("Normalized LLM scan proposal: {}", warnings[len(llm.review_reasons) :])
    return ScanProposal(
        root_name=root_name,
        parent_entity_id=parent_entity_id,
        units=units,
        needs_review=llm.needs_review,
        review_reasons=warnings,
    )


def validate_proposal(proposal: ScanProposal) -> list[str]:
    """Return invariant violations for an edited proposal without changing it."""
    violations: list[str] = []
    unit_orders = [unit.order for unit in proposal.units]
    if sorted(unit_orders) != list(range(1, len(proposal.units) + 1)):
        violations.append("Unit orders must be unique and contiguous from 1.")

    named_nodes = [("root", proposal.root_name)]
    node_ids: list[str] = []
    for unit in proposal.units:
        named_nodes.append((f"unit {unit.node_id}", unit.name))
        node_ids.append(unit.node_id)
        if unit.shelf_count != len(unit.shelves):
            violations.append(
                f"Unit {unit.node_id} shelf_count is {unit.shelf_count}, but it contains {len(unit.shelves)} shelves."
            )
        shelf_numbers = [shelf.number for shelf in unit.shelves]
        if sorted(shelf_numbers) != list(range(1, len(unit.shelves) + 1)):
            violations.append(f"Unit {unit.node_id} shelf numbers must be unique and contiguous from 1.")
        for shelf in unit.shelves:
            named_nodes.append((f"shelf {shelf.node_id}", shelf.label))
            node_ids.append(shelf.node_id)

    for description, name in named_nodes:
        if not name.strip():
            violations.append(f"{description.capitalize()} name must not be empty.")
        if len(name) > 255:
            violations.append(f"{description.capitalize()} name must be at most 255 characters (got {len(name)}).")

    duplicates = sorted(node_id for node_id in set(node_ids) if node_ids.count(node_id) > 1)
    if duplicates:
        violations.append(f"Node IDs must be unique; duplicates: {', '.join(duplicates)}.")
    return violations
