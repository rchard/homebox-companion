"""Behavior tests for the file-backed Scan Locations job store."""

from datetime import UTC, datetime, timedelta

import pytest

from homebox_companion.location_scan.models import (
    JournalEntry,
    PlanNode,
    ResolvedPlan,
    ScanJobState,
    ScanProposal,
    TreeSnapshot,
)
from homebox_companion.location_scan.store import (
    IllegalTransitionError,
    JobAccessError,
    JobCorruptError,
    JobNotFoundError,
    ScanJobStore,
)


def proposal(name: str = "Garage East") -> ScanProposal:
    return ScanProposal(root_name=name, units=[])


def plan() -> ResolvedPlan:
    return ResolvedPlan(
        nodes=[PlanNode(node_id="root", name="Garage East")],
        snapshot=TreeSnapshot(),
        revision="revision-1",
    )


def test_create_get_round_trip_preserves_proposal(tmp_path):
    store = ScanJobStore(tmp_path)
    created = store.create_job("alice", proposal())

    loaded = store.get_job(created.job_id, "alice")

    assert loaded == created
    assert loaded.proposal.root_name == "Garage East"
    assert loaded.state is ScanJobState.DRAFT
    assert loaded.expires_at is not None
    assert loaded.expires_at > loaded.created_at


def test_wrong_owner_cannot_read_job(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())

    with pytest.raises(JobAccessError):
        store.get_job(job.job_id, "bob")


def test_wrong_owner_cannot_write_job(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())

    with pytest.raises(JobAccessError):
        store.update_proposal(job.job_id, "bob", proposal("Other"))

    assert store.get_job(job.job_id, "alice").proposal.root_name == "Garage East"


def test_expired_job_is_not_found_and_gc_removes_it(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal(), ttl_days=-1)

    with pytest.raises(JobNotFoundError):
        store.get_job(job.job_id, "alice")

    assert store.gc_expired() == 1
    assert not (tmp_path / job.job_id).exists()


def test_set_plan_and_full_legal_state_walk(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())

    reviewed = store.set_plan(job.job_id, "alice", plan())
    committing = store.transition(job.job_id, "alice", ScanJobState.COMMITTING, "key-1")
    done = store.transition(job.job_id, "alice", ScanJobState.DONE)

    assert reviewed.state is ScanJobState.REVIEWED
    assert reviewed.plan is not None
    assert reviewed.plan.revision == "revision-1"
    assert committing.idempotency_key == "key-1"
    assert done.state is ScanJobState.DONE


def test_illegal_transition_raises_without_changing_state(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())

    with pytest.raises(IllegalTransitionError):
        store.transition(job.job_id, "alice", ScanJobState.DONE)

    assert store.get_job(job.job_id, "alice").state is ScanJobState.DRAFT


def test_same_idempotency_key_replays_but_different_key_fails(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())
    store.set_plan(job.job_id, "alice", plan())
    first = store.transition(job.job_id, "alice", ScanJobState.COMMITTING, "key-1")

    replay = store.transition(job.job_id, "alice", ScanJobState.COMMITTING, "key-1")
    with pytest.raises(IllegalTransitionError):
        store.transition(job.job_id, "alice", ScanJobState.COMMITTING, "key-2")

    assert replay == first


def test_failed_job_can_resume_with_original_key(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())
    store.set_plan(job.job_id, "alice", plan())
    store.transition(job.job_id, "alice", ScanJobState.COMMITTING, "key-1")
    failed = store.transition(job.job_id, "alice", ScanJobState.FAILED_RESUMABLE, error="timeout")

    resumed = store.transition(job.job_id, "alice", ScanJobState.COMMITTING, "key-1")

    assert failed.error == "timeout"
    assert resumed.state is ScanJobState.COMMITTING
    assert resumed.error is None


def test_journal_append_persists_across_store_instances(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())
    entry = JournalEntry(node_id="root", entity_id="uuid-1", name="Garage East")

    store.append_journal(job.job_id, "alice", entry)
    reloaded = ScanJobStore(tmp_path).get_job(job.job_id, "alice")

    assert reloaded.journal == [entry]


def test_atomic_append_leaves_no_temp_file(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())

    store.append_journal(
        job.job_id,
        "alice",
        JournalEntry(node_id="root", entity_id="uuid-1", name="Garage East"),
    )

    assert list(tmp_path.glob("*.tmp")) == []
    assert list(tmp_path.glob(".*.tmp")) == []


def test_corrupt_file_raises_job_corrupt(tmp_path):
    (tmp_path / "broken").write_text("{ definitely not json", encoding="utf-8")

    with pytest.raises(JobCorruptError):
        ScanJobStore(tmp_path).get_job("broken", "alice")


def test_update_proposal_rejected_while_committing(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())
    store.set_plan(job.job_id, "alice", plan())
    store.transition(job.job_id, "alice", ScanJobState.COMMITTING, "key-1")

    with pytest.raises(IllegalTransitionError):
        store.update_proposal(job.job_id, "alice", proposal("Changed"))

    assert store.get_job(job.job_id, "alice").proposal.root_name == "Garage East"


def test_expiry_is_checked_before_every_write(tmp_path):
    store = ScanJobStore(tmp_path)
    job = store.create_job("alice", proposal())
    persisted = store.get_job(job.job_id, "alice")
    persisted.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    (tmp_path / job.job_id).write_text(persisted.model_dump_json(), encoding="utf-8")

    with pytest.raises(JobNotFoundError):
        store.append_journal(
            job.job_id,
            "alice",
            JournalEntry(node_id="root", entity_id="uuid-1", name="Garage East"),
        )
