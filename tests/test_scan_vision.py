"""Tests for the live Scan Locations vision path."""

from __future__ import annotations

import base64
import io
from typing import cast

import httpx
import pillow_heif
import pytest
import pytest_asyncio
from fastapi import FastAPI
from PIL import Image

from homebox_companion.location_scan import vision
from homebox_companion.location_scan.models import ScanProposal
from homebox_companion.location_scan.store import ScanJobStore
from server.api.scan_locations import router
from server.services.location_scan import get_scan_owner, get_scan_store


def image_bytes(color: tuple[int, int, int] = (255, 0, 0), fmt: str = "PNG") -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(output, format=fmt)
    return output.getvalue()


def llm_proposal(*, order: int = 1, shelf_count: int = 1, shelves: list[dict] | None = None) -> dict:
    if shelves is None:
        shelves = [
            {
                "number": 1,
                "label": "Shelf 1",
                "evidence_frames": ["frame_001"],
                "visibility": "clear",
                "confidence": "high",
            }
        ]
    return {
        "root": "model root is ignored",
        "units": [
            {
                "id": "ShelfStor1",
                "order": order,
                "shelf_count": shelf_count,
                "observations": [
                    {
                        "frame_id": "frame_001",
                        "bbox_norm": [0.0, 0.0, 1.0, 1.0],
                        "identity_anchors": ["blue tote"],
                        "visibility": "full",
                    }
                ],
                "shelves": shelves,
                "needs_review": False,
            }
        ],
        "needs_review": False,
        "review_reasons": [],
    }


def decode_data_uri(uri: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1])))


def test_system_prompt_distinguishes_identical_adjacent_rack_units() -> None:
    prompt = " ".join(vision.SYSTEM_PROMPT.lower().split())
    assert "different contents on same-model racks mean different units" in prompt
    assert "same neighboring objects on both sides" in prompt
    assert "split a continuous run of rack bays at each vertical upright pair" in prompt


def test_system_prompt_treats_drawer_units_as_zero_shelf_units() -> None:
    prompt = vision.SYSTEM_PROMPT.lower()
    assert "shelf_count=0 and an empty shelves array" in prompt
    assert 'mention "drawers" in their identity_anchors' in prompt
    assert "never enumerate drawers as shelves" in prompt


def test_prepare_frames_preserves_user_order() -> None:
    frames = vision.prepare_frames(
        [("second.png", image_bytes((0, 255, 0))), ("first.png", image_bytes((255, 0, 0)))]
    )
    assert len(frames) == 2
    green = cast(tuple[int, int, int], decode_data_uri(frames[0]).convert("RGB").getpixel((0, 0)))
    red = cast(tuple[int, int, int], decode_data_uri(frames[1]).convert("RGB").getpixel((0, 0)))
    assert green[1] > 240
    assert red[0] > 240


def test_prepare_frames_decodes_real_heic() -> None:
    heic = io.BytesIO()
    pillow_heif.from_pillow(Image.new("RGB", (7, 5), (20, 40, 60))).save(heic)
    frames = vision.prepare_frames([("iphone.heic", heic.getvalue())])
    decoded = decode_data_uri(frames[0])
    assert decoded.size == (7, 5)
    assert decoded.format == "JPEG"


@pytest.mark.asyncio
async def test_analyze_photos_happy_path_normalizes_node_ids(monkeypatch) -> None:
    calls = []

    async def fake_completion(system_prompt, user_prompt, images, **kwargs):
        calls.append((system_prompt, user_prompt, images, kwargs))
        return llm_proposal()

    monkeypatch.setattr(vision, "vision_completion", fake_completion)
    proposal, warnings = await vision.analyze_photos(
        [("wall.jpg", image_bytes())], "Garage", "parent-1"
    )
    assert proposal.root_name == "Garage"
    assert proposal.parent_entity_id == "parent-1"
    assert proposal.units[0].node_id == "u1"
    assert proposal.units[0].shelves[0].node_id == "u1s1"
    assert warnings == []
    assert calls[0][3]["response_model"] is vision.LlmProposal


@pytest.mark.asyncio
async def test_frame_labels_are_assigned_by_position_in_prompt(monkeypatch) -> None:
    prompts = []

    async def fake_completion(_system, user_prompt, _images, **_kwargs):
        prompts.append(user_prompt)
        return llm_proposal()

    monkeypatch.setattr(vision, "vision_completion", fake_completion)
    await vision.analyze_photos(
        [("z.jpg", image_bytes()), ("a.jpg", image_bytes())], "Garage", None
    )
    assert "frame_001: z.jpg" in prompts[0]
    assert "frame_002: a.jpg" in prompts[0]


@pytest.mark.asyncio
async def test_repairable_output_surfaces_warning(monkeypatch) -> None:
    async def fake_completion(*_args, **_kwargs):
        return llm_proposal(order=4, shelf_count=8)

    monkeypatch.setattr(vision, "vision_completion", fake_completion)
    proposal, warnings = await vision.analyze_photos([("x.png", image_bytes())], "Garage", None)
    assert proposal.units[0].order == 1
    assert proposal.units[0].shelf_count == 1
    assert any("renumbered" in warning for warning in warnings)
    assert any("normalized" in warning for warning in warnings)


@pytest.mark.asyncio
async def test_invalid_output_requeries_once_with_violation(monkeypatch) -> None:
    prompts = []

    async def fake_completion(_system, prompt, _images, **_kwargs):
        prompts.append(prompt)
        return {"invalid": True} if len(prompts) == 1 else llm_proposal()

    monkeypatch.setattr(vision, "vision_completion", fake_completion)
    proposal, _ = await vision.analyze_photos([("x.png", image_bytes())], "Garage", None)
    assert proposal.units[0].node_id == "u1"
    assert len(prompts) == 2
    assert "proposal structure violations" in prompts[1]
    assert "root: Field required" in prompts[1]


@pytest.mark.asyncio
async def test_double_failure_raises_scan_analysis_error(monkeypatch) -> None:
    calls = 0

    async def fake_completion(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return {"invalid": calls}

    monkeypatch.setattr(vision, "vision_completion", fake_completion)
    with pytest.raises(vision.ScanAnalysisError) as caught:
        await vision.analyze_photos([("x.png", image_bytes())], "Garage", None)
    assert calls == 2
    assert caught.value.violations
    assert "proposal structure violations" in str(caught.value)


@pytest_asyncio.fixture
async def api_client(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/scan-locations")
    store = ScanJobStore(tmp_path / "jobs")

    async def fake_store():
        return store

    async def fake_owner():
        return "owner-a"

    app.dependency_overrides[get_scan_store] = fake_store
    app.dependency_overrides[get_scan_owner] = fake_owner
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, store, monkeypatch


def normalized_proposal(root: str, parent: str | None) -> ScanProposal:
    import json

    from homebox_companion.location_scan.validation import parse_llm_proposal

    return parse_llm_proposal(json.dumps(llm_proposal()), root, parent)


@pytest.mark.asyncio
async def test_endpoint_preserves_multipart_order_and_creates_job(api_client) -> None:
    client, store, monkeypatch = api_client
    received = []

    async def fake_analyze(raw_images, root_name, parent_entity_id):
        received.extend((name, contents) for name, contents in raw_images)
        proposal = normalized_proposal(root_name, parent_entity_id)
        return proposal, ["review this"]

    monkeypatch.setattr(vision, "analyze_photos", fake_analyze)
    response = await client.post(
        "/scan-locations/analyze-photos",
        data={"root_name": "Garage", "parent_entity_id": "parent-7"},
        files=[("files", ("b.jpg", b"second", "image/jpeg")), ("files", ("a.jpg", b"first", "image/jpeg"))],
    )
    assert response.status_code == 200
    assert received == [("b.jpg", b"second"), ("a.jpg", b"first")]
    body = response.json()
    assert body["warnings"] == ["review this"]
    assert store.get_job(body["job_id"], "owner-a").proposal.root_name == "Garage"


@pytest.mark.asyncio
async def test_endpoint_rejects_more_than_ten_files(api_client) -> None:
    client, _store, _monkeypatch = api_client
    files = [("files", (f"{index}.jpg", b"x", "image/jpeg")) for index in range(11)]
    response = await client.post(
        "/scan-locations/analyze-photos", data={"root_name": "Garage"}, files=files
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_endpoint_maps_scan_analysis_error_to_502(api_client) -> None:
    client, _store, monkeypatch = api_client

    async def fake_analyze(*_args, **_kwargs):
        raise vision.ScanAnalysisError(["duplicate unit order values: [1]"])

    monkeypatch.setattr(vision, "analyze_photos", fake_analyze)
    response = await client.post(
        "/scan-locations/analyze-photos",
        data={"root_name": "Garage"},
        files=[("files", ("one.jpg", b"x", "image/jpeg"))],
    )
    assert response.status_code == 502
    assert response.json()["detail"]["violations"] == ["duplicate unit order values: [1]"]
