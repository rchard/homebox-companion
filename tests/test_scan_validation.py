"""Tests for Scan Locations proposal parsing and validation."""

import json
from typing import Any

import pytest

from homebox_companion.location_scan.models import ScanProposal
from homebox_companion.location_scan.validation import (
    PROPOSAL_JSON_SCHEMA,
    ProposalParseError,
    parse_llm_proposal,
    validate_proposal,
)


def proposal_data() -> dict[str, Any]:
    return {
        "root": "Model root",
        "units": [
            {
                "id": "ShelfStor1",
                "order": 1,
                "shelf_count": 2,
                "observations": [
                    {
                        "frame_id": "frame_001",
                        "bbox_norm": [0.1, 0.2, 0.8, 0.9],
                        "identity_anchors": ["blue tote", "left upright"],
                        "visibility": "full",
                    }
                ],
                "shelves": [
                    {
                        "number": 1,
                        "label": "Shelf 1",
                        "evidence_frames": ["frame_001", "unknown_frame", "frame_001"],
                        "visibility": "clear",
                        "confidence": "high",
                    },
                    {
                        "number": 2,
                        "label": "Shelf 2",
                        "evidence_frames": ["frame_001"],
                        "visibility": "partial",
                        "confidence": "medium",
                    },
                ],
                "needs_review": False,
            }
        ],
        "needs_review": False,
        "review_reasons": [],
    }


def parse(data: dict[str, object]) -> ScanProposal:
    return parse_llm_proposal(json.dumps(data), "Garage", "parent-123")


def test_valid_full_round_trip_preserves_evidence_and_contract_values() -> None:
    result = parse(proposal_data())
    assert result.root_name == "Garage"
    assert result.parent_entity_id == "parent-123"
    assert result.units[0].name == "ShelfStor1"
    assert result.units[0].observations[0].bbox_norm == [0.1, 0.2, 0.8, 0.9]
    assert result.units[0].shelves[0].evidence_frames == ["frame_001", "unknown_frame", "frame_001"]
    assert validate_proposal(result) == []


def test_schema_is_strict_and_does_not_request_node_ids() -> None:
    response_schema = PROPOSAL_JSON_SCHEMA["json_schema"]
    assert isinstance(response_schema, dict)
    assert response_schema["strict"] is True
    unit_schema = response_schema["schema"]["properties"]["units"]["items"]
    assert unit_schema["additionalProperties"] is False
    assert "node_id" not in unit_schema["properties"]
    assert unit_schema["required"] == ["id", "order", "shelf_count", "observations", "shelves", "needs_review"]


def test_count_mismatch_is_repaired_with_warning() -> None:
    data = proposal_data()
    data["units"][0]["shelf_count"] = 7
    result = parse(data)
    assert result.units[0].shelf_count == 2
    assert any("shelf_count was 7" in reason and "normalized to 2" in reason for reason in result.review_reasons)


def test_order_gap_is_sorted_and_renumbered() -> None:
    data = proposal_data()
    second = dict(data["units"][0])
    second.update(id="First by order", order=2)
    data["units"] = [dict(data["units"][0], id="Second by order", order=4), second]
    result = parse(data)
    assert [(unit.name, unit.order) for unit in result.units] == [("First by order", 1), ("Second by order", 2)]
    assert any("Unit orders were non-contiguous" in reason for reason in result.review_reasons)


def test_shelf_number_gap_is_repaired_but_evidence_is_untouched() -> None:
    data = proposal_data()
    data["units"][0]["shelves"][1]["number"] = 4
    result = parse(data)
    assert [shelf.number for shelf in result.units[0].shelves] == [1, 2]
    assert result.units[0].shelves[0].evidence_frames.count("frame_001") == 2
    assert any("shelf numbers were non-contiguous" in reason for reason in result.review_reasons)


def test_unparseable_json_raises_with_parser_detail() -> None:
    with pytest.raises(ProposalParseError, match=r"unparseable JSON:.*line 1 column"):
        parse_llm_proposal('{"root":', "Garage", None)


def test_missing_required_key_raises_and_names_nested_key() -> None:
    data = proposal_data()
    del data["units"][0]["observations"][0]["visibility"]
    with pytest.raises(ProposalParseError, match=r"units\.0\.observations\.0\.visibility: Field required"):
        parse(data)


def test_duplicate_unit_order_is_non_repairable() -> None:
    data = proposal_data()
    data["units"].append(dict(data["units"][0], id="Other"))
    with pytest.raises(ProposalParseError, match=r"duplicate unit order values: \[1\]"):
        parse(data)


def test_decreasing_shelf_numbers_are_non_repairable() -> None:
    data = proposal_data()
    data["units"][0]["shelves"][0]["number"] = 2
    data["units"][0]["shelves"][1]["number"] = 1
    with pytest.raises(ProposalParseError, match="shelf numbers are not strictly increasing"):
        parse(data)


def test_node_ids_are_deterministic_after_final_order() -> None:
    data = proposal_data()
    later = dict(data["units"][0], id="Later", order=5)
    earlier = dict(data["units"][0], id="Earlier", order=2)
    data["units"] = [later, earlier]
    result = parse(data)
    assert [(unit.name, unit.node_id) for unit in result.units] == [("Earlier", "u1"), ("Later", "u2")]
    assert [shelf.node_id for shelf in result.units[1].shelves] == ["u2s1", "u2s2"]


def test_empty_units_is_valid() -> None:
    data = proposal_data()
    data["units"] = []
    result = parse(data)
    assert result.units == []
    assert validate_proposal(result) == []


def test_validate_catches_long_name_and_duplicate_node_ids() -> None:
    result = parse(proposal_data())
    result.units[0].name = "x" * 256
    result.units[0].shelves[0].node_id = result.units[0].node_id
    violations = validate_proposal(result)
    assert any("at most 255 characters (got 256)" in violation for violation in violations)
    assert any("duplicates: u1" in violation for violation in violations)


def test_validate_catches_all_edited_sequence_and_count_invariants() -> None:
    result = parse(proposal_data())
    result.units[0].order = 3
    result.units[0].shelf_count = 8
    result.units[0].shelves[1].number = 1
    violations = validate_proposal(result)
    assert any("Unit orders" in violation for violation in violations)
    assert any("shelf_count is 8" in violation for violation in violations)
    assert any("shelf numbers" in violation for violation in violations)


def test_llm_supplied_root_is_ignored() -> None:
    data = proposal_data()
    data["root"] = "Malicious override"
    result = parse_llm_proposal(json.dumps(data), "Trusted root", None)
    assert result.root_name == "Trusted root"
    assert result.parent_entity_id is None
