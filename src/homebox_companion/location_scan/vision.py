"""Live multi-frame vision analysis for Scan Locations."""

from __future__ import annotations

import io
import json
from typing import Annotated, Any, Literal

import pillow_heif
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from homebox_companion.ai.images import (
    encode_image_bytes_to_data_uri,
    optimize_image_for_vision,
)
from homebox_companion.ai.llm import vision_completion
from homebox_companion.location_scan.models import ScanProposal
from homebox_companion.location_scan.validation import ProposalParseError, parse_llm_proposal

# Register once at import time so Pillow can decode HEIC/HEIF uploads. The
# registration function is idempotent and also covers images reopened by the
# shared optimization helper.
pillow_heif.register_heif_opener()


class _StrictLlmModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class LlmObservation(_StrictLlmModel):
    frame_id: str
    bbox_norm: list[Annotated[float, Field(ge=0, le=1)]] = Field(min_length=4, max_length=4)
    identity_anchors: list[str]
    visibility: Literal["full", "partial", "occluded"]


class LlmShelf(_StrictLlmModel):
    number: int = Field(ge=1)
    label: str
    evidence_frames: list[str]
    visibility: Literal["clear", "partial", "uncertain"]
    confidence: Literal["high", "medium", "low"]


class LlmUnit(_StrictLlmModel):
    id: str
    order: int = Field(ge=1)
    shelf_count: int = Field(ge=0)
    observations: list[LlmObservation]
    shelves: list[LlmShelf]
    needs_review: bool


class LlmProposal(_StrictLlmModel):
    """Strict provider-facing model matching ``PROPOSAL_JSON_SCHEMA``."""

    root: str
    units: list[LlmUnit]
    needs_review: bool
    review_reasons: list[str]


class ScanAnalysisError(Exception):
    """Raised after both model proposals fail strict server-side parsing."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = violations
        super().__init__("; ".join(violations))


SYSTEM_PROMPT = """Extract the physical storage structure from ordered, overlapping wall photos.
Ground every claim in visible evidence and never infer hidden shelves.
Adjacent frames overlap, so FIRST reconcile recurring units across frames using uprights, shelf edges,
contents, and neighbors as identity anchors. Identical-looking shelving units are common because people
often buy multiples of the same rack. Treat two sightings as the same unit only when overlap evidence
agrees: the same neighboring objects on both sides and the same contents on the shared shelves.
Different contents on same-model racks mean different units. Split a continuous run of rack bays at
each vertical upright pair into separate units, counted left-to-right.
Units whose storage is drawers, including tool chests, file cabinets, and dressers, are still units but
must have shelf_count=0 and an empty shelves array. Mention "drawers" in their identity_anchors and
never enumerate drawers as shelves.
THEN number unique units left-to-right and shelves bottom-to-top. Count physical storage levels only;
exclude the floor, top cap, and loose boards.
Set needs_review and add a review reason for occlusion, conflicting counts, uncertain unit boundaries,
or weak identity matches."""


def prepare_frames(raw_images: list[tuple[str, bytes]]) -> list[str]:
    """Decode and optimize uploaded frames, preserving user-specified order."""
    frames: list[str] = []
    for _filename, raw_bytes in raw_images:
        # Force Pillow to decode the upload before handing normalized pixels to
        # the shared vision optimizer. Saving as PNG avoids retaining a lazy
        # decoder tied to the input buffer (and normalizes HEIC input safely).
        with Image.open(io.BytesIO(raw_bytes)) as image:
            image.load()
            decoded = io.BytesIO()
            image.save(decoded, format="PNG")
        optimized, mime_type = optimize_image_for_vision(decoded.getvalue())
        frames.append(encode_image_bytes_to_data_uri(optimized, mime_type, optimize=False))
    return frames


def _user_prompt(raw_images: list[tuple[str, bytes]], root_name: str) -> str:
    labels = "\n".join(
        f"- frame_{index:03d}: {filename}" for index, (filename, _contents) in enumerate(raw_images, 1)
    )
    return (
        f"Build a scan proposal for root {root_name!r}. Images are attached in exactly this order; "
        "use these frame IDs in observations and evidence_frames:\n"
        f"{labels}\nReturn only the structured proposal."
    )


def _raw_json(result: Any) -> str:
    """Serialize valid structured results canonically, retaining invalid ones for parser errors."""
    try:
        return LlmProposal.model_validate(result).model_dump_json()
    except ValidationError:
        return json.dumps(result)


async def analyze_photos(
    raw_images: list[tuple[str, bytes]], root_name: str, parent_entity_id: str | None
) -> tuple[ScanProposal, list[str]]:
    """Analyze all photos in one call, with one parser-guided retry on invalid output."""
    frames = prepare_frames(raw_images)
    prompt = _user_prompt(raw_images, root_name)
    violations: list[str] = []

    for attempt in range(2):
        result = await vision_completion(
            SYSTEM_PROMPT,
            prompt,
            frames,
            response_model=LlmProposal,
        )
        try:
            proposal = parse_llm_proposal(_raw_json(result), root_name, parent_entity_id)
            return proposal, list(proposal.review_reasons)
        except ProposalParseError as exc:
            violations = [str(exc)]
            if attempt == 0:
                enumerated = "\n".join(f"{index}. {text}" for index, text in enumerate(violations, 1))
                prompt += (
                    "\n\nYour previous proposal was invalid. Correct every violation below and return "
                    f"the complete structured proposal again:\n{enumerated}"
                )

    raise ScanAnalysisError(violations)


__all__ = [
    "LlmObservation",
    "LlmProposal",
    "LlmShelf",
    "LlmUnit",
    "ScanAnalysisError",
    "analyze_photos",
    "prepare_frames",
]
