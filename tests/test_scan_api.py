"""HTTP contract tests for fixture-mode Scan Locations."""

import json
from copy import deepcopy

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from pydantic import SecretStr

from homebox_companion import HomeboxClient, HomeboxGateway
from homebox_companion.core.config import Settings
from homebox_companion.homebox.auth import HomeboxAccess, HomeboxAuthKind
from homebox_companion.location_scan.store import ScanJobStore
from server.api.scan_locations import router
from server.dependencies import get_client
from server.services.location_scan import get_scan_owner, get_scan_store


def fixture_response(unit_name: str = "ShelfStor1") -> str:
    return json.dumps(
        {
            "root": "ignored",
            "units": [
                {
                    "id": unit_name,
                    "order": 1,
                    "shelf_count": 2,
                    "observations": [
                        {
                            "frame_id": "frame_001",
                            "bbox_norm": [0.0, 0.0, 1.0, 1.0],
                            "identity_anchors": ["blue tote"],
                            "visibility": "full",
                        }
                    ],
                    "shelves": [
                        {
                            "number": number,
                            "label": f"Shelf {number}",
                            "evidence_frames": ["frame_001"],
                            "visibility": "clear",
                            "confidence": "high",
                        }
                        for number in (1, 2)
                    ],
                    "needs_review": False,
                }
            ],
            "needs_review": False,
            "review_reasons": [],
        }
    )


class FakeClient:
    def __init__(self) -> None:
        self.entities: dict[str, dict] = {}
        self.counter = 0

    async def list_groups(self, token: str) -> list[dict]:
        return [{"id": "owner-a"}]

    async def get_location_tree(self, token: str) -> list[dict]:
        copies: dict[str, dict] = {key: {**value, "children": []} for key, value in self.entities.items()}
        roots = []
        for entity in copies.values():
            parent = entity.get("parentId")
            if parent and parent in copies:
                copies[parent]["children"].append(entity)
            else:
                roots.append(entity)
        return deepcopy(roots)

    async def get_location(self, token: str, location_id: str) -> dict:
        return deepcopy(self.entities[location_id])

    async def create_location(self, token: str, name: str, description: str, parent_id: str | None) -> dict:
        self.counter += 1
        entity = {
            "id": f"location-{self.counter}",
            "name": name,
            "description": description,
            "parentId": parent_id,
        }
        self.entities[entity["id"]] = entity
        return deepcopy(entity)


@pytest_asyncio.fixture
async def api(tmp_path):
    app = FastAPI()
    app.include_router(router, prefix="/scan-locations")
    fake = FakeClient()
    store = ScanJobStore(tmp_path / "jobs")
    owner = {"value": "owner-a"}

    async def fake_client():
        return fake

    async def fake_store():
        return store

    async def fake_owner():
        return owner["value"]

    app.dependency_overrides[get_client] = fake_client
    app.dependency_overrides[get_scan_store] = fake_store
    app.dependency_overrides[get_scan_owner] = fake_owner
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer token"},
    ) as client:
        yield client, fake, owner


async def analyze(client: httpx.AsyncClient, root_name: str = "Garage East") -> dict:
    response = await client.post(
        "/scan-locations/analyze",
        json={"root_name": root_name, "parent_entity_id": None, "fixture_response": fixture_response()},
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.asyncio
async def test_full_happy_flow_analyze_edit_dry_run_commit(api):
    client, fake, _ = api
    created = await analyze(client)
    proposal = created["proposal"]
    proposal["root_name"] = "Garage West"
    edited = await client.put(f"/scan-locations/jobs/{created['job_id']}/proposal", json=proposal)
    assert edited.status_code == 200
    dry_run = await client.post(f"/scan-locations/jobs/{created['job_id']}/dry-run")
    assert dry_run.status_code == 200
    assert dry_run.json()["summary"] == "will create 1 root + 1 units + 2 shelves"
    outcome = await client.post(
        f"/scan-locations/jobs/{created['job_id']}/commit",
        json={"revision": dry_run.json()["revision"], "idempotency_key": "one"},
    )
    assert outcome.status_code == 200
    assert outcome.json()["verified_by_readback"] is True
    assert len(fake.entities) == 4


@pytest.mark.asyncio
async def test_parse_error_is_422_with_violations(api):
    client, _, _ = api
    response = await client.post(
        "/scan-locations/analyze",
        json={"root_name": "Garage", "parent_entity_id": None, "fixture_response": "{"},
    )
    assert response.status_code == 422
    assert "violations" in response.json()["detail"]


@pytest.mark.asyncio
async def test_invalid_semantic_edit_is_422(api):
    client, _, _ = api
    created = await analyze(client)
    proposal = created["proposal"]
    proposal["root_name"] = "   "
    response = await client.put(f"/scan-locations/jobs/{created['job_id']}/proposal", json=proposal)
    assert response.status_code == 422
    assert response.json()["detail"]["violations"]


@pytest.mark.asyncio
async def test_wrong_owner_is_403(api):
    client, _, owner = api
    created = await analyze(client)
    owner["value"] = "owner-b"
    response = await client.get(f"/scan-locations/jobs/{created['job_id']}")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_unknown_job_is_404(api):
    client, _, _ = api
    assert (await client.get("/scan-locations/jobs/missing")).status_code == 404


@pytest.mark.asyncio
async def test_commit_stale_revision_is_409(api):
    client, _, _ = api
    created = await analyze(client)
    await client.post(f"/scan-locations/jobs/{created['job_id']}/dry-run")
    response = await client.post(
        f"/scan-locations/jobs/{created['job_id']}/commit",
        json={"revision": "stale", "idempotency_key": "one"},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_dry_run_collision_is_409_with_conflicts(api):
    client, fake, _ = api
    fake.entities["existing"] = {"id": "existing", "name": "Garage East", "parentId": None}
    created = await analyze(client)
    response = await client.post(f"/scan-locations/jobs/{created['job_id']}/dry-run")
    assert response.status_code == 409
    assert response.json()["detail"]["conflicts"][0]["kind"] == "name_exists"


@pytest.mark.asyncio
async def test_idempotent_commit_replay_returns_same_outcome(api):
    client, fake, _ = api
    created = await analyze(client)
    dry_run = (await client.post(f"/scan-locations/jobs/{created['job_id']}/dry-run")).json()
    url = f"/scan-locations/jobs/{created['job_id']}/commit"
    payload = {"revision": dry_run["revision"], "idempotency_key": "same"}
    first = await client.post(url, json=payload)
    count = len(fake.entities)
    replay = await client.post(url, json=payload)
    assert first.status_code == replay.status_code == 200
    assert replay.json()["state"] == first.json()["state"] == "done"
    assert len(fake.entities) == count


@pytest.mark.asyncio
async def test_get_job_returns_persisted_plan(api):
    client, _, _ = api
    created = await analyze(client)
    await client.post(f"/scan-locations/jobs/{created['job_id']}/dry-run")
    job = await client.get(f"/scan-locations/jobs/{created['job_id']}")
    assert job.status_code == 200
    assert job.json()["state"] == "reviewed"
    assert job.json()["plan"]["revision"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("memberships", "group", "expected"),
    [
        (["a", "b"], "b", "user:b"),
        (["a"], None, "user:a"),
        (["a"], "b", None),
        (["a", "b"], None, None),
        ([], None, None),
    ],
)
async def test_scan_owner_requires_an_unambiguous_authorized_group(memberships, group, expected):
    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/groups/all"
        return httpx.Response(200, json=[{"id": member} for member in memberships])

    access = HomeboxAccess(SecretStr("token"), HomeboxAuthKind.LEGACY, "user", group)
    async with HomeboxClient(base_url="http://homebox.test", transport=httpx.MockTransport(upstream)) as client:
        gateway = HomeboxGateway(client, access)
        if expected is None:
            with pytest.raises(HTTPException) as exc:
                await get_scan_owner(gateway)
            assert exc.value.status_code == 403
        else:
            assert await get_scan_owner(gateway) == expected


@pytest.mark.asyncio
async def test_switching_accounts_isolates_jobs_and_location_type_cache(tmp_path):
    trees: dict[str, list[dict]] = {"a": [], "b": []}

    def upstream(request: httpx.Request) -> httpx.Response:
        account = request.headers["Authorization"].removeprefix("Bearer ")
        path = request.url.path
        if path == "/users/self":
            return httpx.Response(200, json={"id": f"user-{account}", "defaultGroupId": "shared"})
        if path == "/groups/all":
            return httpx.Response(200, json=[{"id": "other"}, {"id": "shared"}])
        assert request.headers["X-Tenant"] == "shared"
        if path == "/entity-types":
            return httpx.Response(200, json=[{"id": f"type-{account}", "isLocation": True}])
        if path == "/entities/tree":
            return httpx.Response(200, json=trees[account])
        assert request.method == "POST" and path == "/entities"
        entity = json.loads(request.content)
        if entity["entityTypeId"] != f"type-{account}":
            return httpx.Response(404, json={"message": "Unknown entity type"})
        entity["id"] = f"{account}-{len(trees[account])}"
        trees[account].append(entity)
        return httpx.Response(201, json=entity)

    app = FastAPI()
    app.include_router(router, prefix="/scan-locations")
    app.state.settings = Settings(_env_file=None, homebox_api_key=None)
    app.state.homebox_identities = {}
    store = ScanJobStore(tmp_path / "jobs")
    app.dependency_overrides[get_scan_store] = lambda: store
    async with (
        HomeboxClient(base_url="http://homebox.test", transport=httpx.MockTransport(upstream)) as shared,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://companion.test") as client,
    ):
        app.state.homebox_client = shared
        for account in ("a", "b"):
            client.headers["Authorization"] = f"Bearer {account}"
            created = await analyze(client)
            job = f"/scan-locations/jobs/{created['job_id']}"
            assert (await client.get(job, headers={"X-Group-Id": "other"})).status_code == 403
            other = "b" if account == "a" else "a"
            assert (await client.get(job, headers={"Authorization": f"Bearer {other}"})).status_code == 403
            plan = await client.post(f"{job}/dry-run")
            assert plan.status_code == 200
            outcome = await client.post(
                f"{job}/commit", json={"revision": plan.json()["revision"], "idempotency_key": account}
            )
            assert outcome.status_code == 200
            assert outcome.json()["verified_by_readback"] is True
            assert len(trees[account]) == 4
