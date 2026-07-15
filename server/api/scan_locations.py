"""Scan Locations API routes."""

from datetime import UTC, datetime
from typing import Annotated, Never

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from homebox_companion.location_scan import vision as scan_vision
from homebox_companion.location_scan.commit import CommitEngine, ConflictError, StaleRevisionError
from homebox_companion.location_scan.models import CommitOutcome, ScanJob, ScanProposal
from homebox_companion.location_scan.store import (
    IllegalTransitionError,
    JobAccessError,
    JobNotFoundError,
    ScanJobStore,
)
from homebox_companion.location_scan.validation import (
    ProposalParseError,
    parse_llm_proposal,
    validate_proposal,
)
from homebox_companion.location_scan.vision import ScanAnalysisError

from ..dependencies import get_token
from ..schemas.scan_locations import (
    AnalyzeRequest,
    AnalyzeResponse,
    CommitRequest,
    DryRunResponse,
    JobResponse,
    ResumeRequest,
)
from ..services.location_scan import get_commit_engine, get_scan_owner, get_scan_store

router = APIRouter()

Token = Annotated[str, Depends(get_token)]
Owner = Annotated[str, Depends(get_scan_owner)]
Store = Annotated[ScanJobStore, Depends(get_scan_store)]
Engine = Annotated[CommitEngine, Depends(get_commit_engine)]


def _job_response(job: ScanJob) -> JobResponse:
    return JobResponse(job_id=job.job_id, state=job.state, proposal=job.proposal, plan=job.plan)


def _raise_store_error(exc: Exception) -> Never:
    if isinstance(exc, JobNotFoundError):
        raise HTTPException(status_code=404, detail="Scan job not found") from exc
    if isinstance(exc, JobAccessError):
        raise HTTPException(status_code=403, detail="Scan job belongs to another account") from exc
    if isinstance(exc, IllegalTransitionError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    raise exc


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze(data: AnalyzeRequest, owner: Owner, store: Store) -> AnalyzeResponse:
    try:
        proposal = parse_llm_proposal(data.fixture_response, data.root_name, data.parent_entity_id)
    except ProposalParseError as exc:
        raise HTTPException(status_code=422, detail={"violations": [str(exc)]}) from exc
    violations = validate_proposal(proposal)
    if violations:
        raise HTTPException(status_code=422, detail={"violations": violations})
    job = store.create_job(owner, proposal)
    return AnalyzeResponse(job_id=job.job_id, proposal=proposal, warnings=proposal.review_reasons)


@router.post("/analyze-photos", response_model=AnalyzeResponse)
async def analyze_photos(
    files: Annotated[list[UploadFile], File()],
    root_name: Annotated[str, Form(min_length=1)],
    owner: Owner,
    store: Store,
    parent_entity_id: Annotated[str | None, Form()] = None,
) -> AnalyzeResponse:
    """Analyze an ordered batch of overlapping storage-wall photos."""
    if not 1 <= len(files) <= 10:
        raise HTTPException(status_code=422, detail="Submit between 1 and 10 photos")
    if not root_name.strip():
        raise HTTPException(status_code=422, detail="root_name must not be empty")

    raw_images: list[tuple[str, bytes]] = []
    for upload in files:
        contents = await upload.read()
        if not contents:
            raise HTTPException(status_code=422, detail=f"File {upload.filename!r} is empty")
        raw_images.append((upload.filename or "", contents))

    try:
        proposal, warnings = await scan_vision.analyze_photos(raw_images, root_name, parent_entity_id)
    except ScanAnalysisError as exc:
        raise HTTPException(status_code=502, detail={"violations": exc.violations}) from exc
    except ProposalParseError as exc:
        # analyze_photos owns both parse attempts; keep its parser exception
        # from ever leaking if that implementation boundary regresses.
        raise HTTPException(status_code=502, detail={"violations": [str(exc)]}) from exc

    job = store.create_job(owner, proposal)
    return AnalyzeResponse(job_id=job.job_id, proposal=proposal, warnings=warnings)


@router.get("/jobs/{job_id}", response_model=JobResponse)
async def get_job(job_id: str, owner: Owner, store: Store) -> JobResponse:
    try:
        return _job_response(store.get_job(job_id, owner))
    except (JobNotFoundError, JobAccessError, IllegalTransitionError) as exc:
        _raise_store_error(exc)


@router.put("/jobs/{job_id}/proposal", response_model=JobResponse)
async def update_proposal(
    job_id: str, data: ScanProposal, owner: Owner, store: Store
) -> JobResponse:
    violations = validate_proposal(data)
    if violations:
        raise HTTPException(status_code=422, detail={"violations": violations})
    try:
        return _job_response(store.update_proposal(job_id, owner, data))
    except (JobNotFoundError, JobAccessError, IllegalTransitionError) as exc:
        _raise_store_error(exc)


@router.post("/jobs/{job_id}/dry-run", response_model=DryRunResponse)
async def dry_run(job_id: str, token: Token, owner: Owner, store: Store, engine: Engine) -> DryRunResponse:
    try:
        job = store.get_job(job_id, owner)
        plan = await engine.dry_run(token, job_id, owner, job.proposal, datetime.now(UTC).date().isoformat())
    except ConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={"conflicts": [conflict.model_dump(mode="json") for conflict in exc.conflicts]},
        ) from exc
    except (JobNotFoundError, JobAccessError, IllegalTransitionError) as exc:
        _raise_store_error(exc)
    units = len(job.proposal.units)
    shelves = sum(len(unit.shelves) for unit in job.proposal.units)
    summary = f"will create 1 root + {units} units + {shelves} shelves"
    return DryRunResponse(**plan.model_dump(), summary=summary)


@router.post("/jobs/{job_id}/commit", response_model=CommitOutcome)
async def commit(job_id: str, data: CommitRequest, token: Token, owner: Owner, engine: Engine) -> CommitOutcome:
    try:
        return await engine.commit(token, job_id, owner, data.revision, data.idempotency_key)
    except StaleRevisionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (JobNotFoundError, JobAccessError, IllegalTransitionError) as exc:
        _raise_store_error(exc)


@router.post("/jobs/{job_id}/resume", response_model=CommitOutcome)
async def resume(job_id: str, data: ResumeRequest, token: Token, owner: Owner, engine: Engine) -> CommitOutcome:
    try:
        return await engine.resume(token, job_id, owner, data.resolutions)
    except (JobNotFoundError, JobAccessError, IllegalTransitionError) as exc:
        _raise_store_error(exc)
