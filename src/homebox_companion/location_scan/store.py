"""File-backed persistence for Scan Locations jobs.

Jobs are isolated by owner, expire after a bounded lifetime, and are written
with same-directory atomic replacement so a crash cannot expose partial JSON.
"""

from __future__ import annotations

import os
import secrets
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from loguru import logger
from pydantic import ValidationError

from .models import JournalEntry, ResolvedPlan, ScanJob, ScanJobState, ScanProposal


class JobNotFoundError(Exception):
    """Raised when a scan job is missing or has expired."""


class JobAccessError(Exception):
    """Raised when an account attempts to access another account's job."""


class IllegalTransitionError(Exception):
    """Raised when a requested scan-job state change is not allowed."""


class JobCorruptError(Exception):
    """Raised when a persisted scan job cannot be decoded or validated."""


class ScanJobStore:
    """Persist scan jobs as individual JSON files under a data directory."""

    _locks_guard = threading.Lock()
    _locks: dict[Path, threading.RLock] = {}

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def create_job(self, owner: str, proposal: ScanProposal, ttl_days: int = 7) -> ScanJob:
        """Create and persist a new draft job with an unguessable identifier."""
        while True:
            job_id = secrets.token_urlsafe(32)
            path = self._path(job_id)
            with self._lock_for(path):
                if path.exists():
                    continue
                now = datetime.now(UTC)
                job = ScanJob(
                    job_id=job_id,
                    owner=owner,
                    state=ScanJobState.DRAFT,
                    proposal=proposal,
                    created_at=now,
                    expires_at=now + timedelta(days=ttl_days),
                )
                self._write(path, job)
                return job

    def get_job(self, job_id: str, owner: str) -> ScanJob:
        """Return a non-expired job after enforcing ownership."""
        path = self._path(job_id)
        with self._lock_for(path):
            return self._read_owned(path, owner)

    def update_proposal(self, job_id: str, owner: str, proposal: ScanProposal) -> ScanJob:
        """Replace the editable proposal while the job remains reviewable."""
        path = self._path(job_id)
        with self._lock_for(path):
            job = self._read_owned(path, owner)
            if job.state not in {ScanJobState.DRAFT, ScanJobState.REVIEWED}:
                raise IllegalTransitionError(f"Cannot update proposal in state {job.state}")
            job.proposal = proposal
            self._write(path, job)
            return job

    def set_plan(self, job_id: str, owner: str, plan: ResolvedPlan) -> ScanJob:
        """Persist a dry-run plan and mark a draft job reviewed."""
        path = self._path(job_id)
        with self._lock_for(path):
            job = self._read_owned(path, owner)
            if job.state not in {ScanJobState.DRAFT, ScanJobState.REVIEWED}:
                raise IllegalTransitionError(f"Cannot set plan in state {job.state}")
            job.plan = plan
            job.state = ScanJobState.REVIEWED
            self._write(path, job)
            return job

    def transition(
        self,
        job_id: str,
        owner: str,
        to_state: ScanJobState,
        idempotency_key: str | None = None,
        error: str | None = None,
    ) -> ScanJob:
        """Atomically apply one legal state transition to a job."""
        path = self._path(job_id)
        with self._lock_for(path):
            job = self._read_owned(path, owner)

            if job.state is ScanJobState.COMMITTING and to_state is ScanJobState.COMMITTING:
                if idempotency_key is not None and idempotency_key == job.idempotency_key:
                    return job
                raise IllegalTransitionError("Job is already committing with another idempotency key")

            allowed = {
                ScanJobState.DRAFT: {ScanJobState.REVIEWED},
                ScanJobState.REVIEWED: {ScanJobState.COMMITTING},
                ScanJobState.COMMITTING: {
                    ScanJobState.DONE,
                    ScanJobState.FAILED_RESUMABLE,
                    ScanJobState.ABANDONED,
                },
                ScanJobState.FAILED_RESUMABLE: {ScanJobState.COMMITTING, ScanJobState.ABANDONED},
            }
            if to_state not in allowed.get(job.state, set()):
                raise IllegalTransitionError(f"Cannot transition from {job.state} to {to_state}")
            if to_state is ScanJobState.COMMITTING:
                if not idempotency_key:
                    raise IllegalTransitionError("An idempotency key is required to begin committing")
                if job.idempotency_key is not None and idempotency_key != job.idempotency_key:
                    raise IllegalTransitionError("Cannot resume with another idempotency key")
                job.idempotency_key = idempotency_key
            job.state = to_state
            job.error = error
            self._write(path, job)
            return job

    def append_journal(self, job_id: str, owner: str, entry: JournalEntry) -> ScanJob:
        """Atomically append one successful create to the commit journal."""
        path = self._path(job_id)
        with self._lock_for(path):
            job = self._read_owned(path, owner)
            job.journal.append(entry)
            self._write(path, job)
            return job

    def gc_expired(self) -> int:
        """Remove expired valid job files and return the number deleted."""
        removed = 0
        now = datetime.now(UTC)
        for path in self.base_dir.iterdir():
            if not path.is_file() or path.name.endswith(".tmp"):
                continue
            with self._lock_for(path):
                try:
                    job = self._read(path)
                except JobCorruptError:
                    logger.warning(f"Skipping corrupt scan job during garbage collection: {path.name}")
                    continue
                if job.expires_at is not None and job.expires_at <= now:
                    try:
                        path.unlink()
                    except FileNotFoundError:
                        continue
                    removed += 1
        return removed

    def _path(self, job_id: str) -> Path:
        if not job_id or Path(job_id).name != job_id or job_id in {".", ".."}:
            raise JobNotFoundError(job_id)
        return self.base_dir / job_id

    @classmethod
    def _lock_for(cls, path: Path) -> threading.RLock:
        key = path.resolve()
        with cls._locks_guard:
            return cls._locks.setdefault(key, threading.RLock())

    def _read_owned(self, path: Path, owner: str) -> ScanJob:
        job = self._read(path)
        if job.expires_at is not None and job.expires_at <= datetime.now(UTC):
            raise JobNotFoundError(job.job_id)
        if job.owner != owner:
            raise JobAccessError(job.job_id)
        return job

    @staticmethod
    def _read(path: Path) -> ScanJob:
        try:
            return ScanJob.model_validate_json(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise JobNotFoundError(path.name) from exc
        except (OSError, UnicodeError, ValidationError, ValueError) as exc:
            raise JobCorruptError(path.name) from exc

    @staticmethod
    def _write(path: Path, job: ScanJob) -> None:
        temp_path = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
        try:
            with temp_path.open("w", encoding="utf-8") as handle:
                handle.write(job.model_dump_json())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, path)
        finally:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass
