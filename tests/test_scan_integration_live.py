"""Live Scan Locations integration against a fresh Homebox instance.

These tests bypass FastAPI deliberately: route dependency plumbing is covered by
``test_scan_api.py`` while this file exercises the real HomeboxClient, file store,
commit journal, and read-back path within the live-test time budget.
"""

import json
import os
import uuid

import httpx
import pytest

from homebox_companion import HomeboxClient
from homebox_companion.location_scan.commit import CommitEngine
from homebox_companion.location_scan.models import ConflictKind, ScanJobState
from homebox_companion.location_scan.store import ScanJobStore
from homebox_companion.location_scan.validation import parse_llm_proposal
from server.services.location_scan import AsyncScanJobStore

LIVE_URL = os.environ.get("HOMEBOX_LIVE_URL", "").rstrip("/")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not LIVE_URL, reason="HOMEBOX_LIVE_URL is not set"),
]


def fixture_response(unit_shelves: tuple[int, ...] = (2, 3)) -> str:
    return json.dumps(
        {
            "root": "ignored",
            "units": [
                {
                    "id": f"ShelfStor{unit_number}",
                    "order": unit_number,
                    "shelf_count": shelf_count,
                    "observations": [
                        {
                            "frame_id": f"frame_{unit_number:03}",
                            "bbox_norm": [0.0, 0.0, 1.0, 1.0],
                            "identity_anchors": [f"anchor {unit_number}"],
                            "visibility": "full",
                        }
                    ],
                    "shelves": [
                        {
                            "number": shelf_number,
                            "label": f"Shelf {shelf_number}",
                            "evidence_frames": [f"frame_{unit_number:03}"],
                            "visibility": "clear",
                            "confidence": "high",
                        }
                        for shelf_number in range(1, shelf_count + 1)
                    ],
                    "needs_review": False,
                }
                for unit_number, shelf_count in enumerate(unit_shelves, 1)
            ],
            "needs_review": False,
            "review_reasons": [],
        }
    )


async def registered_client() -> tuple[HomeboxClient, str]:
    email = f"scan-{uuid.uuid4().hex}@example.invalid"
    password = "ScanLocations-0262!"
    async with httpx.AsyncClient(base_url=LIVE_URL, timeout=10) as raw:
        response = await raw.post(
            "/api/v1/users/register",
            json={"name": "Scan Locations Test", "email": email, "password": password},
        )
        assert response.status_code in {200, 201, 204}, response.text
        response = await raw.post(
            "/api/v1/users/login",
            json={"username": email, "password": password, "stayLoggedIn": False},
        )
        response.raise_for_status()
        token = response.json()["token"]
        assert token.startswith("Bearer ")
        # HomeboxClient._auth_headers prepends "Bearer " itself; pass it stripped
        token = token.removeprefix("Bearer ")
    return HomeboxClient(base_url=f"{LIVE_URL}/api/v1"), token


def flatten(tree: list[dict], parent_id: str | None = None) -> list[dict]:
    result = []
    for source in tree:
        entity = source.copy()
        entity["parentId"] = source.get("parentId") or parent_id
        children = entity.pop("children", [])
        result.append(entity)
        result.extend(flatten(children, entity["id"]))
    return result


@pytest.mark.asyncio
async def test_live_full_flow_and_independent_tree_readback(tmp_path):
    client, token = await registered_client()
    try:
        proposal = parse_llm_proposal(fixture_response(), "Garage East", None)
        store = ScanJobStore(tmp_path / "full")
        job = store.create_job("live-owner", proposal)
        engine = CommitEngine(client, AsyncScanJobStore(store))
        plan = await engine.dry_run(token, job.job_id, "live-owner", proposal, "2026-07-14")
        outcome = await engine.commit(token, job.job_id, "live-owner", plan.revision, "live-full")
        assert outcome.verified_by_readback

        flat = flatten(await client.get_location_tree(token))
        by_id = {entity["id"]: entity for entity in flat}
        results = {result.node_id: result.entity_id for result in outcome.results}
        assert len(results) == 8  # root + 2 units + (2 + 3) shelves
        assert all(entity_id in by_id for entity_id in results.values())
        assert by_id[results["u1"]]["parentId"] == results["root"]
        assert by_id[results["u2"]]["parentId"] == results["root"]
        assert by_id[results["u1s1"]]["parentId"] == results["u1"]
        shelf_id = results["u2s3"]
        assert shelf_id is not None
        shelf = await client.get_location(token, shelf_id)
        assert shelf["description"].strip()
    finally:
        await client.aclose()


class FailUnitOnceClient:
    def __init__(self, client: HomeboxClient) -> None:
        self.client = client
        self.failed = False

    async def get_location_tree(self, token: str) -> list[dict]:
        return await self.client.get_location_tree(token)

    async def get_location(self, token: str, location_id: str) -> dict:
        return await self.client.get_location(token, location_id)

    async def create_location(self, token: str, name: str, description: str, parent_id: str | None) -> dict:
        if name == "ShelfStor1" and not self.failed:
            self.failed = True
            raise RuntimeError("simulated interruption after root")
        return await self.client.create_location(token, name, description, parent_id)


@pytest.mark.asyncio
async def test_live_resume_surfaces_unjournaled_match(tmp_path):
    client, token = await registered_client()
    try:
        proposal = parse_llm_proposal(fixture_response((1,)), "Garage Resume", None)
        store = ScanJobStore(tmp_path / "resume")
        job = store.create_job("live-owner", proposal)
        adapter = AsyncScanJobStore(store)
        engine = CommitEngine(FailUnitOnceClient(client), adapter)
        plan = await engine.dry_run(token, job.job_id, "live-owner", proposal, "2026-07-14")
        failed = await engine.commit(token, job.job_id, "live-owner", plan.revision, "live-resume")
        assert failed.state is ScanJobState.FAILED_RESUMABLE
        persisted = store.get_job(job.job_id, "live-owner")
        root_id = next(entry.entity_id for entry in persisted.journal if entry.node_id == "root")

        await client.create_location(token, "ShelfStor1", "out-of-band collision", root_id)
        resumed = await engine.resume(token, job.job_id, "live-owner", [])
        assert resumed.state is ScanJobState.FAILED_RESUMABLE
        assert resumed.conflicts[0].kind is ConflictKind.UNJOURNALED_MATCH
    finally:
        await client.aclose()
