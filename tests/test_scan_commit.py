"""Behavioral tests for the Scan Locations commit engine."""

from copy import deepcopy

import pytest

from homebox_companion.location_scan.commit import (
    CommitEngine,
    ConflictError,
    StaleRevisionError,
)
from homebox_companion.location_scan.models import (
    Confidence,
    ConflictKind,
    ConflictResolution,
    Observation,
    ObservationVisibility,
    ResolutionAction,
    ScanJob,
    ScanJobState,
    ScanProposal,
    ScanShelf,
    ScanUnit,
    ShelfVisibility,
)


def proposal(*, unit_name: str = "ShelfStor1", user_named: bool = False) -> ScanProposal:
    observation = Observation(
        frame_id="frame-2",
        bbox_norm=[0, 0, 1, 1],
        identity_anchors=["blue tote", "window", "third anchor"],
        visibility=ObservationVisibility.FULL,
    )
    return ScanProposal(
        root_name="Garage East",
        units=[
            ScanUnit(
                node_id="unit-1",
                name=unit_name,
                order=1,
                shelf_count=2,
                observations=[observation],
                shelves=[
                    ScanShelf(
                        node_id=f"shelf-{number}",
                        number=number,
                        label=f"Shelf {number}",
                        evidence_frames=[f"frame-{number}"],
                        visibility=ShelfVisibility.CLEAR,
                        confidence=Confidence.HIGH,
                    )
                    for number in (1, 2)
                ],
                user_named=user_named,
            )
        ],
    )


class FakeClient:
    def __init__(self, tree: list[dict] | None = None) -> None:
        self.entities: dict[str, dict] = {}
        self.events: list[str] = []
        self.fail_name: str | None = None
        self.counter = 0
        for entity in _flat(tree or []):
            self.entities[entity["id"]] = entity

    async def get_location_tree(self, token: str) -> list[dict]:
        roots: list[dict] = []
        copies: dict[str, dict] = {key: {**value, "children": []} for key, value in self.entities.items()}
        for entity in copies.values():
            parent = entity.get("parentId")
            if parent and parent in copies:
                copies[parent]["children"].append(entity)
            else:
                roots.append(entity)
        return deepcopy(roots)

    async def get_location(self, token: str, location_id: str) -> dict:
        if location_id not in self.entities:
            raise KeyError(location_id)
        return deepcopy(self.entities[location_id])

    async def create_location(self, token: str, name: str, description: str, parent_id: str | None) -> dict:
        self.events.append(f"create:{name}")
        if name == self.fail_name:
            raise RuntimeError("injected create failure")
        self.counter += 1
        entity = {
            "id": f"new-{self.counter}",
            "name": name,
            "description": description,
            "parentId": parent_id,
        }
        self.entities[entity["id"]] = entity
        return deepcopy(entity)


def _flat(tree: list[dict], parent: str | None = None) -> list[dict]:
    result = []
    for original in tree:
        entity = {**original, "parentId": original.get("parentId", parent)}
        children = entity.pop("children", [])
        result.append(entity)
        result.extend(_flat(children, entity["id"]))
    return result


class FakeStore:
    def __init__(self, client: FakeClient, prop: ScanProposal) -> None:
        self.client = client
        self.job = ScanJob(job_id="job", owner="owner", proposal=prop)

    async def set_plan(self, job_id, owner, plan):
        self.job.plan = plan
        self.job.state = ScanJobState.REVIEWED

    async def get_job(self, job_id, owner):
        return self.job.model_copy(deep=True)

    async def begin_commit(self, job_id, owner, revision, idempotency_key):
        if self.job.plan is None or revision != self.job.plan.revision:
            raise StaleRevisionError("stale")
        if self.job.idempotency_key not in (None, idempotency_key):
            raise ValueError("different idempotency key")
        self.job.idempotency_key = idempotency_key
        self.job.state = ScanJobState.COMMITTING
        return self.job.model_copy(deep=True)

    async def append_journal(self, job_id, owner, entry):
        self.client.events.append(f"journal:{entry.name}")
        self.job.journal.append(entry)

    async def set_state(self, job_id, owner, state, error=None):
        self.job.state = state
        self.job.error = error


async def prepared(prop=None, tree=None):
    prop = prop or proposal()
    client = FakeClient(tree)
    store = FakeStore(client, prop)
    engine = CommitEngine(client, store)
    plan = await engine.dry_run("token", "job", "owner", prop, "2026-07-14")
    return engine, client, store, plan


@pytest.mark.asyncio
async def test_happy_path_is_parent_first_with_parent_chaining_and_descriptions():
    engine, client, store, plan = await prepared()
    outcome = await engine.commit("token", "job", "owner", plan.revision, "once")
    assert outcome.state == ScanJobState.DONE
    created = list(client.entities.values())
    assert [item["name"] for item in created] == ["Garage East", "ShelfStor1", "Shelf 1", "Shelf 2"]
    assert [item["parentId"] for item in created] == [None, "new-1", "new-2", "new-2"]
    assert all("Created by Scan Locations 2026-07-14" in item["description"] for item in created)
    assert "blue tote, window" in created[1]["description"]


@pytest.mark.asyncio
async def test_journal_is_persisted_before_each_following_create():
    engine, client, _, plan = await prepared()
    await engine.commit("token", "job", "owner", plan.revision, "once")
    assert client.events == [
        "create:Garage East",
        "journal:Garage East",
        "create:ShelfStor1",
        "journal:ShelfStor1",
        "create:Shelf 1",
        "journal:Shelf 1",
        "create:Shelf 2",
        "journal:Shelf 2",
    ]


@pytest.mark.asyncio
async def test_success_is_verified_by_tree_readback():
    engine, _, _, plan = await prepared()
    outcome = await engine.commit("token", "job", "owner", plan.revision, "once")
    assert outcome.verified_by_readback is True
    assert all(result.entity_id for result in outcome.results)


@pytest.mark.asyncio
async def test_shelf_failure_is_resumable_and_preserves_partial_results():
    engine, client, store, plan = await prepared()
    client.fail_name = "Shelf 2"
    outcome = await engine.commit("token", "job", "owner", plan.revision, "once")
    assert outcome.state == ScanJobState.FAILED_RESUMABLE
    assert [entry.name for entry in store.job.journal] == ["Garage East", "ShelfStor1", "Shelf 1"]
    assert outcome.results[-1].node_id == "shelf-2" and outcome.results[-1].error


@pytest.mark.asyncio
async def test_resume_creates_only_unjournaled_nodes():
    engine, client, store, plan = await prepared()
    client.fail_name = "Shelf 2"
    await engine.commit("token", "job", "owner", plan.revision, "once")
    client.fail_name = None
    client.events.clear()
    outcome = await engine.resume("token", "job", "owner", [])
    assert outcome.state == ScanJobState.DONE
    assert client.events == ["create:Shelf 2", "journal:Shelf 2"]
    assert len(store.job.journal) == 4


@pytest.mark.asyncio
async def test_resume_never_auto_adopts_unjournaled_name_match():
    engine, client, store, plan = await prepared()
    client.fail_name = "Shelf 2"
    await engine.commit("token", "job", "owner", plan.revision, "once")
    client.fail_name = None
    client.entities["foreign"] = {"id": "foreign", "name": "Shelf 2", "parentId": "new-2"}
    outcome = await engine.resume("token", "job", "owner", [])
    assert outcome.conflicts[0].kind == ConflictKind.UNJOURNALED_MATCH
    assert all(entry.entity_id != "foreign" for entry in store.job.journal)


@pytest.mark.asyncio
async def test_adopt_resolution_journals_selected_existing_entity():
    engine, client, store, plan = await prepared()
    client.fail_name = "Shelf 2"
    await engine.commit("token", "job", "owner", plan.revision, "once")
    client.fail_name = None
    client.entities["foreign"] = {"id": "foreign", "name": "Shelf 2", "parentId": "new-2"}
    outcome = await engine.resume(
        "token",
        "job",
        "owner",
        [ConflictResolution(node_id="shelf-2", action=ResolutionAction.ADOPT, adopt_entity_id="foreign")],
    )
    assert outcome.state == ScanJobState.DONE
    assert store.job.journal[-1].entity_id == "foreign"
    assert store.job.journal[-1].node_id == "shelf-2"


@pytest.mark.asyncio
async def test_rename_resolution_creates_new_name_under_planned_parent():
    engine, client, _, plan = await prepared()
    client.fail_name = "Shelf 2"
    await engine.commit("token", "job", "owner", plan.revision, "once")
    client.fail_name = None
    client.entities["foreign"] = {"id": "foreign", "name": "Shelf 2", "parentId": "new-2"}
    outcome = await engine.resume(
        "token",
        "job",
        "owner",
        [ConflictResolution(node_id="shelf-2", action=ResolutionAction.RENAME, new_name="Upper Shelf")],
    )
    assert outcome.state == ScanJobState.DONE
    assert client.entities["new-4"]["name"] == "Upper Shelf"
    assert client.entities["new-4"]["parentId"] == "new-2"


@pytest.mark.asyncio
async def test_skip_resolution_skips_node_and_its_subtree():
    prop = proposal()
    prop.units[0].manual = True
    engine, client, store, plan = await prepared(prop)
    # Fail before the unit so its shelf descendants remain unjournaled.
    client.fail_name = "ShelfStor1"
    await engine.commit("token", "job", "owner", plan.revision, "once")
    client.fail_name = None
    outcome = await engine.resume(
        "token", "job", "owner", [ConflictResolution(node_id="unit-1", action=ResolutionAction.SKIP)]
    )
    assert outcome.state == ScanJobState.DONE
    assert {result.node_id for result in outcome.results if result.skipped} == {"unit-1", "shelf-1", "shelf-2"}
    assert [entry.name for entry in store.job.journal] == ["Garage East"]


@pytest.mark.asyncio
async def test_cancel_resolution_abandons_without_writes():
    engine, client, store, _ = await prepared()
    before = deepcopy(client.entities)
    outcome = await engine.resume(
        "token", "job", "owner", [ConflictResolution(node_id="root", action=ResolutionAction.CANCEL)]
    )
    assert outcome.state == ScanJobState.ABANDONED
    assert store.job.state == ScanJobState.ABANDONED
    assert client.entities == before


@pytest.mark.asyncio
async def test_tree_drift_blocks_all_writes():
    engine, client, _, plan = await prepared(tree=[{"id": "old", "name": "Existing"}])
    client.entities["later"] = {"id": "later", "name": "Concurrent", "parentId": None}
    outcome = await engine.commit("token", "job", "owner", plan.revision, "once")
    assert outcome.conflicts[0].kind == ConflictKind.TREE_DRIFT
    assert not any(event.startswith("create:") for event in client.events)


@pytest.mark.asyncio
async def test_generated_unit_is_renumbered_after_max_existing_collision():
    engine, _, _, plan = await prepared(tree=[{"id": "a", "name": "ShelfStor1"}, {"id": "b", "name": "ShelfStor4"}])
    assert next(node.name for node in plan.nodes if node.node_id == "unit-1") == "ShelfStor5"
    assert "ShelfStor1 to ShelfStor5" in plan.warnings[0]


@pytest.mark.asyncio
async def test_user_named_collision_is_an_explicit_dry_run_conflict():
    with pytest.raises(ConflictError) as caught:
        await prepared(proposal(user_named=True), [{"id": "a", "name": "ShelfStor1"}])
    assert caught.value.conflicts[0].kind == ConflictKind.NAME_EXISTS
    assert caught.value.conflicts[0].node_id == "unit-1"


@pytest.mark.asyncio
async def test_duplicate_shelf_labels_are_rejected_before_store():
    prop = proposal()
    prop.units[0].shelves[1].label = "Shelf 1"
    with pytest.raises(ConflictError) as caught:
        await prepared(prop)
    assert "Duplicate proposed sibling label" in str(caught.value)


@pytest.mark.asyncio
async def test_stale_revision_is_rejected_before_tree_or_create():
    engine, client, _, _ = await prepared()
    client.events.clear()
    with pytest.raises(StaleRevisionError):
        await engine.commit("token", "job", "owner", "obsolete", "once")
    assert client.events == []
