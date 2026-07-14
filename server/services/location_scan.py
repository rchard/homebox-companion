"""Service wiring for persistent Scan Locations jobs."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException

from homebox_companion import HomeboxClient
from homebox_companion.core.persistent_settings import DATA_DIR
from homebox_companion.location_scan.commit import CommitEngine, StaleRevisionError
from homebox_companion.location_scan.models import (
    JournalEntry,
    ResolvedPlan,
    ScanJob,
    ScanJobState,
)
from homebox_companion.location_scan.store import ScanJobStore

from ..dependencies import get_client, get_token

_STORE = ScanJobStore(DATA_DIR / "scan_jobs")


class AsyncScanJobStore:
    """Adapt the atomic synchronous file store to the commit engine protocol."""

    def __init__(self, store: ScanJobStore) -> None:
        self.store = store

    async def set_plan(self, job_id: str, owner: str, plan: ResolvedPlan) -> None:
        self.store.set_plan(job_id, owner, plan)

    async def get_job(self, job_id: str, owner: str) -> ScanJob:
        return self.store.get_job(job_id, owner)

    async def begin_commit(
        self, job_id: str, owner: str, revision: str, idempotency_key: str
    ) -> ScanJob:
        job = self.store.get_job(job_id, owner)
        if job.plan is None or job.plan.revision != revision:
            raise StaleRevisionError("The reviewed plan revision is stale")
        if job.state is ScanJobState.DONE and job.idempotency_key == idempotency_key:
            return job
        return self.store.transition(job_id, owner, ScanJobState.COMMITTING, idempotency_key)

    async def append_journal(self, job_id: str, owner: str, entry: JournalEntry) -> None:
        self.store.append_journal(job_id, owner, entry)

    async def set_state(
        self, job_id: str, owner: str, state: ScanJobState, error: str | None = None
    ) -> None:
        current = self.store.get_job(job_id, owner)
        if current.state is state:
            return
        # CommitEngine.resume deliberately continues a failed job without asking
        # for a new key. Bridge the persisted lifecycle through COMMITTING before
        # recording a successful resumed outcome.
        if current.state is ScanJobState.FAILED_RESUMABLE and state is ScanJobState.DONE:
            self.store.transition(
                job_id,
                owner,
                ScanJobState.COMMITTING,
                current.idempotency_key,
            )
        self.store.transition(job_id, owner, state, error=error)


def get_scan_store() -> ScanJobStore:
    return _STORE


async def get_scan_owner(
    token: Annotated[str, Depends(get_token)],
    client: Annotated[HomeboxClient, Depends(get_client)],
) -> str:
    """Return the primary group ID as owner identity.

    Homebox tokens can refresh, while a user's group membership ID remains stable.
    Sorting makes the choice deterministic if an account belongs to several groups.
    """
    groups = await client.list_groups(token)
    group_ids = sorted(str(group["id"]) for group in groups if group.get("id"))
    if not group_ids:
        raise HTTPException(status_code=403, detail="Authenticated account has no Homebox group")
    return group_ids[0]


async def get_commit_engine(
    client: Annotated[HomeboxClient, Depends(get_client)],
    store: Annotated[ScanJobStore, Depends(get_scan_store)],
) -> CommitEngine:
    return CommitEngine(client, AsyncScanJobStore(store))
