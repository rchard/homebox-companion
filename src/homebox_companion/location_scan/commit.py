"""Fail-closed planning and commit support for location scans."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from typing import Protocol

from loguru import logger

from .models import (
    CommitOutcome,
    Conflict,
    ConflictKind,
    ConflictResolution,
    JournalEntry,
    NodeResult,
    PlanNode,
    ResolutionAction,
    ResolvedPlan,
    ScanJob,
    ScanJobState,
    ScanProposal,
    TreeSnapshot,
)


class CommitClient(Protocol):
    """The subset of the Homebox client used by the commit engine."""

    async def create_location(self, token: str, name: str, description: str, parent_id: str | None) -> dict: ...

    async def get_location_tree(self, token: str) -> list[dict]: ...

    async def get_location(self, token: str, location_id: str) -> dict: ...


class ScanJobStore(Protocol):
    """Persistence operations required by :class:`CommitEngine`."""

    async def set_plan(self, job_id: str, owner: str, plan: ResolvedPlan) -> None: ...

    async def get_job(self, job_id: str, owner: str) -> ScanJob: ...

    async def begin_commit(
        self,
        job_id: str,
        owner: str,
        revision: str,
        idempotency_key: str,
    ) -> ScanJob: ...

    async def append_journal(self, job_id: str, owner: str, entry: JournalEntry) -> None: ...

    async def set_state(
        self,
        job_id: str,
        owner: str,
        state: ScanJobState,
        error: str | None = None,
    ) -> None: ...


class ConflictError(Exception):
    """Raised when a plan requires an explicit user decision."""

    def __init__(self, conflicts: list[Conflict]) -> None:
        self.conflicts = conflicts
        super().__init__("; ".join(conflict.detail for conflict in conflicts))


class StaleRevisionError(Exception):
    """Raised when commit does not reference the reviewed plan revision."""


def _entity_id(entity: dict) -> str:
    return str(entity.get("id") or entity.get("entityId") or "")


def _parent_id(entity: dict) -> str | None:
    value = entity.get("parentId", entity.get("parent_id"))
    if isinstance(value, dict):
        value = value.get("id")
    return str(value) if value else None


def _children(entity: dict) -> list[dict]:
    children = entity.get("children", [])
    return children if isinstance(children, list) else []


def _flatten(tree: Sequence[dict], parent: str | None = None) -> list[dict]:
    flattened: list[dict] = []
    for raw in tree:
        entity = dict(raw)
        entity_id = _entity_id(entity)
        if not _parent_id(entity) and parent:
            entity["parentId"] = parent
        flattened.append(entity)
        flattened.extend(_flatten(_children(entity), entity_id))
    return flattened


def _snapshot(tree: list[dict], parent_id: str | None) -> TreeSnapshot:
    flat = _flatten(tree)
    entries: dict[str, tuple[str, str | None]] = {}
    if parent_id is not None:
        parent = next((item for item in flat if _entity_id(item) == parent_id), None)
        if parent is not None:
            entries[parent_id] = (str(parent.get("name", "")), _parent_id(parent))
    for entity in flat:
        if _parent_id(entity) == parent_id:
            entries[_entity_id(entity)] = (str(entity.get("name", "")), parent_id)
    serial = sorted((entity_id, name, parent) for entity_id, (name, parent) in entries.items())
    fingerprint = hashlib.sha256(json.dumps(serial, separators=(",", ":")).encode()).hexdigest()
    return TreeSnapshot(parent_entity_id=parent_id, entries=entries, fingerprint=fingerprint)


def _revision(nodes: list[PlanNode], fingerprint: str) -> str:
    payload = {
        "nodes": [node.model_dump(mode="json") for node in nodes],
        "snapshot": fingerprint,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class CommitEngine:
    """Build, validate, and safely materialize a reviewed location tree."""

    def __init__(self, client: CommitClient, store: ScanJobStore) -> None:
        self.client = client
        self.store = store

    def build_plan(self, proposal: ScanProposal, scan_date: str) -> list[PlanNode]:
        frames = sorted({ob.frame_id for unit in proposal.units for ob in unit.observations})
        root_description = (
            f"Created by Scan Locations {scan_date}; frames: {', '.join(frames) or 'none'}; anchors: batch summary"
        )
        nodes = [PlanNode(node_id="root", name=proposal.root_name, description=root_description)]
        for unit in sorted(proposal.units, key=lambda item: item.order):
            unit_frames = sorted({ob.frame_id for ob in unit.observations})
            anchors = [anchor for ob in unit.observations for anchor in ob.identity_anchors]
            description = self._description(scan_date, unit_frames, anchors)
            nodes.append(
                PlanNode(
                    node_id=unit.node_id,
                    name=unit.name,
                    description=description,
                    parent_node_id="root",
                )
            )
            for shelf in sorted(unit.shelves, key=lambda item: item.number):
                nodes.append(
                    PlanNode(
                        node_id=shelf.node_id,
                        name=shelf.label,
                        description=self._description(scan_date, shelf.evidence_frames, anchors),
                        parent_node_id=unit.node_id,
                    )
                )
        return nodes

    @staticmethod
    def _description(scan_date: str, frames: Sequence[str], anchors: Sequence[str]) -> str:
        return (
            f"Created by Scan Locations {scan_date}; frames: "
            f"{', '.join(dict.fromkeys(frames)) or 'none'}; anchors: "
            f"{', '.join(list(dict.fromkeys(anchors))[:2]) or 'none'}"
        )

    async def dry_run(
        self,
        token: str,
        job_id: str,
        owner: str,
        proposal: ScanProposal,
        scan_date: str,
    ) -> ResolvedPlan:
        tree = await self.client.get_location_tree(token)
        nodes = self.build_plan(proposal, scan_date)
        snapshot = _snapshot(tree, proposal.parent_entity_id)
        siblings = {name for name, _ in snapshot.entries.values()}
        warnings: list[str] = []
        conflicts: list[Conflict] = []
        self._reject_duplicate_siblings(nodes, conflicts)

        root = nodes[0]
        if root.name in siblings:
            conflicts.append(self._name_conflict(root, root.name))

        unit_by_id = {unit.node_id: unit for unit in proposal.units}
        generated = re.compile(r"^ShelfStor(\d+)$")
        existing_numbers = [int(match.group(1)) for name in siblings if (match := generated.fullmatch(name))]
        next_number = max(existing_numbers, default=0) + 1
        # Units are children of the newly-created root, so existing target siblings
        # matter only when the proposal itself targets equivalent generated labels.
        proposed_names: set[str] = set()
        for node in nodes[1:]:
            if node.parent_node_id != "root":
                continue
            unit = unit_by_id[node.node_id]
            if node.name in proposed_names:
                continue
            if node.name in siblings:
                match = generated.fullmatch(node.name)
                if match and not unit.user_named and not unit.manual:
                    old_name = node.name
                    while f"ShelfStor{next_number}" in siblings | proposed_names:
                        next_number += 1
                    node.name = f"ShelfStor{next_number}"
                    warnings.append(f"Renamed {old_name} to {node.name} due to collision")
                    next_number += 1
                else:
                    conflicts.append(self._name_conflict(node, node.name))
            proposed_names.add(node.name)
        if conflicts:
            raise ConflictError(conflicts)
        plan = ResolvedPlan(
            nodes=nodes,
            snapshot=snapshot,
            revision=_revision(nodes, snapshot.fingerprint),
            warnings=warnings,
        )
        await self.store.set_plan(job_id, owner, plan)
        return plan

    @staticmethod
    def _name_conflict(node: PlanNode, name: str) -> Conflict:
        return Conflict(
            kind=ConflictKind.NAME_EXISTS,
            node_id=node.node_id,
            detail=f"Location name already exists: {name}",
        )

    @staticmethod
    def _reject_duplicate_siblings(nodes: list[PlanNode], conflicts: list[Conflict]) -> None:
        seen: set[tuple[str | None, str]] = set()
        for node in nodes:
            key = (node.parent_node_id, node.name)
            if key in seen:
                conflicts.append(
                    Conflict(
                        kind=ConflictKind.NAME_EXISTS,
                        node_id=node.node_id,
                        detail=f"Duplicate proposed sibling label: {node.name}",
                    )
                )
            seen.add(key)

    async def commit(
        self,
        token: str,
        job_id: str,
        owner: str,
        revision: str,
        idempotency_key: str,
    ) -> CommitOutcome:
        try:
            job = await self.store.begin_commit(job_id, owner, revision, idempotency_key)
        except StaleRevisionError:
            raise
        if job.plan is None or job.plan.revision != revision:
            raise StaleRevisionError("The reviewed plan revision is stale")
        if job.state in {ScanJobState.DONE, ScanJobState.ABANDONED}:
            return self._outcome(job)
        current = _snapshot(
            await self.client.get_location_tree(token),
            job.plan.snapshot.parent_entity_id,
        )
        if current.fingerprint != job.plan.snapshot.fingerprint:
            conflict = Conflict(
                kind=ConflictKind.TREE_DRIFT,
                detail="The target location tree changed after review",
            )
            await self.store.set_state(job_id, owner, ScanJobState.FAILED_RESUMABLE, conflict.detail)
            return CommitOutcome(
                job_id=job_id,
                state=ScanJobState.FAILED_RESUMABLE,
                conflicts=[conflict],
                error=conflict.detail,
            )
        return await self._create_remaining(token, job_id, owner, job, {})

    async def resume(
        self,
        token: str,
        job_id: str,
        owner: str,
        resolutions: list[ConflictResolution],
    ) -> CommitOutcome:
        job = await self.store.get_job(job_id, owner)
        if job.plan is None:
            raise ValueError("Job has no resolved plan")
        resolution_map = {resolution.node_id: resolution for resolution in resolutions}
        verified, conflicts = await self._verify_journal(token, job)
        if conflicts:
            return CommitOutcome(
                job_id=job_id,
                state=ScanJobState.FAILED_RESUMABLE,
                results=verified,
                conflicts=conflicts,
            )
        if any(item.action == ResolutionAction.CANCEL for item in resolutions):
            await self.store.set_state(job_id, owner, ScanJobState.ABANDONED)
            return CommitOutcome(job_id=job_id, state=ScanJobState.ABANDONED, results=verified)
        return await self._create_remaining(token, job_id, owner, job, resolution_map, verified)

    async def _verify_journal(self, token: str, job: ScanJob) -> tuple[list[NodeResult], list[Conflict]]:
        results: list[NodeResult] = []
        conflicts: list[Conflict] = []
        for entry in job.journal:
            try:
                entity = await self.client.get_location(token, entry.entity_id)
            except Exception as exc:
                conflicts.append(
                    Conflict(
                        kind=ConflictKind.PARENT_MISSING,
                        node_id=entry.node_id,
                        entity_id=entry.entity_id,
                        detail=f"Journaled location is missing: {exc}",
                    )
                )
                continue
            if str(entity.get("name", "")) != entry.name or _parent_id(entity) != entry.parent_entity_id:
                conflicts.append(
                    Conflict(
                        kind=ConflictKind.TREE_DRIFT,
                        node_id=entry.node_id,
                        entity_id=entry.entity_id,
                        detail="Journaled location no longer matches its recorded name or parent",
                    )
                )
            else:
                results.append(NodeResult(node_id=entry.node_id, entity_id=entry.entity_id))
        return results, conflicts

    async def _create_remaining(
        self,
        token: str,
        job_id: str,
        owner: str,
        job: ScanJob,
        resolutions: dict[str, ConflictResolution],
        results: list[NodeResult] | None = None,
    ) -> CommitOutcome:
        assert job.plan is not None
        results = list(results or [])
        entities = {entry.node_id: entry.entity_id for entry in job.journal}
        names = {entry.node_id: entry.name for entry in job.journal}
        skipped: set[str] = set()
        for node in job.plan.nodes:
            if node.node_id in entities:
                continue
            if node.parent_node_id in skipped:
                skipped.add(node.node_id)
                results.append(NodeResult(node_id=node.node_id, skipped=True))
                continue
            resolution = resolutions.get(node.node_id)
            if resolution and resolution.action == ResolutionAction.SKIP:
                skipped.add(node.node_id)
                results.append(NodeResult(node_id=node.node_id, skipped=True))
                continue
            parent_id = (
                job.plan.snapshot.parent_entity_id if node.parent_node_id is None else entities.get(node.parent_node_id)
            )
            if node.parent_node_id is not None and parent_id is None:
                return await self._fail(job_id, owner, results, "Planned parent is unavailable", node.node_id)
            name: str = node.name
            if resolution and resolution.action == ResolutionAction.RENAME:
                if not resolution.new_name:
                    return await self._fail(
                        job_id, owner, results, "Rename resolution requires a new name", node.node_id
                    )
                name = resolution.new_name
            matches = await self._same_name_children(token, parent_id, name)
            if matches:
                if resolution and resolution.action == ResolutionAction.ADOPT:
                    adopted = next(
                        (item for item in matches if _entity_id(item) == resolution.adopt_entity_id),
                        None,
                    )
                    if adopted is None:
                        return await self._conflict_outcome(job_id, owner, results, node, matches[0])
                    entry = JournalEntry(
                        node_id=node.node_id,
                        entity_id=_entity_id(adopted),
                        name=name,
                        parent_entity_id=parent_id,
                    )
                    await self.store.append_journal(job_id, owner, entry)
                    entities[node.node_id] = entry.entity_id
                    names[node.node_id] = name
                    results.append(NodeResult(node_id=node.node_id, entity_id=entry.entity_id))
                    continue
                return await self._conflict_outcome(job_id, owner, results, node, matches[0])
            try:
                created = await self.client.create_location(token, name, node.description, parent_id)
                entity_id = _entity_id(created)
                if not entity_id:
                    raise ValueError("Create response did not contain an id")
                entry = JournalEntry(
                    node_id=node.node_id,
                    entity_id=entity_id,
                    name=name,
                    parent_entity_id=parent_id,
                )
                await self.store.append_journal(job_id, owner, entry)
                entities[node.node_id] = entity_id
                names[node.node_id] = name
                results.append(NodeResult(node_id=node.node_id, entity_id=entity_id, created=True))
            except Exception as exc:
                logger.warning("Location scan create failed for {}: {}", node.node_id, exc)
                return await self._fail(job_id, owner, results, str(exc), node.node_id)
        verified = await self._readback(token, job.plan, entities, names, skipped)
        if not verified:
            return await self._fail(job_id, owner, results, "Read-back verification failed")
        await self.store.set_state(job_id, owner, ScanJobState.DONE)
        return CommitOutcome(
            job_id=job_id,
            state=ScanJobState.DONE,
            results=results,
            verified_by_readback=True,
        )

    async def _same_name_children(self, token: str, parent_id: str | None, name: str) -> list[dict]:
        flat = _flatten(await self.client.get_location_tree(token))
        return [item for item in flat if _parent_id(item) == parent_id and str(item.get("name", "")) == name]

    async def _conflict_outcome(
        self,
        job_id: str,
        owner: str,
        results: list[NodeResult],
        node: PlanNode,
        match: dict,
    ) -> CommitOutcome:
        conflict = Conflict(
            kind=ConflictKind.UNJOURNALED_MATCH,
            node_id=node.node_id,
            entity_id=_entity_id(match),
            detail=f"Unjournaled matching location exists: {node.name}",
        )
        await self.store.set_state(job_id, owner, ScanJobState.FAILED_RESUMABLE, conflict.detail)
        return CommitOutcome(
            job_id=job_id,
            state=ScanJobState.FAILED_RESUMABLE,
            results=results,
            conflicts=[conflict],
        )

    async def _fail(
        self,
        job_id: str,
        owner: str,
        results: list[NodeResult],
        error: str,
        node_id: str | None = None,
    ) -> CommitOutcome:
        if node_id:
            results.append(NodeResult(node_id=node_id, error=error))
        await self.store.set_state(job_id, owner, ScanJobState.FAILED_RESUMABLE, error)
        return CommitOutcome(
            job_id=job_id,
            state=ScanJobState.FAILED_RESUMABLE,
            results=results,
            error=error,
        )

    async def _readback(
        self,
        token: str,
        plan: ResolvedPlan,
        entities: dict[str, str],
        names: dict[str, str],
        skipped: set[str],
    ) -> bool:
        flat = {_entity_id(item): item for item in _flatten(await self.client.get_location_tree(token))}
        node_map = {node.node_id: node for node in plan.nodes}
        for node_id, entity_id in entities.items():
            if node_id in skipped:
                continue
            entity = flat.get(entity_id)
            node = node_map[node_id]
            expected_parent = (
                plan.snapshot.parent_entity_id if node.parent_node_id is None else entities.get(node.parent_node_id)
            )
            if entity is None or str(entity.get("name", "")) != names[node_id] or _parent_id(entity) != expected_parent:
                return False
        return all(node.node_id in entities or node.node_id in skipped for node in plan.nodes)

    @staticmethod
    def _outcome(job: ScanJob) -> CommitOutcome:
        return CommitOutcome(
            job_id=job.job_id,
            state=job.state,
            results=[NodeResult(node_id=entry.node_id, entity_id=entry.entity_id) for entry in job.journal],
            verified_by_readback=job.state == ScanJobState.DONE,
            error=job.error,
        )
