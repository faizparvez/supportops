"""Upload a document for indexing, and list the tenant's documents (R7-R11).

Every check happens before the one transaction that writes, so a refused upload leaves no row.
The tenant and uploader come from the session only: the route declares no form field for them,
so a forged `tenant_id` field is simply ignored.
"""

from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.dependencies import (
    Principal,
    get_app_settings,
    require_role,
    require_upload_admin,
)
from supportops.auth.tokens import Role
from supportops.config import Settings
from supportops.db.engine import require_engine
from supportops.db.repositories.documents import create_document, list_documents
from supportops.db.repositories.jobs import enqueue_job
from supportops.db.session import tenant_session
from supportops.ingestion.filetypes import UnsupportedFileType, detect_source_type

router = APIRouter(tags=["documents"])

# Room for the multipart boundaries and headers around the file, for the router's body limit.
MULTIPART_OVERHEAD_BYTES = 64 * 1024
MAX_TITLE_CHARS = 200
MAX_FILENAME_CHARS = 255


class UploadOut(BaseModel):
    id: UUID
    title: str
    status: str


class DocumentOut(BaseModel):
    """What an admin sees. No bytes, hash, chunk text or job error, by construction (R11)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    source_type: str
    size_bytes: int
    status: str
    error: str | None
    chunk_count: int
    created_at: datetime
    updated_at: datetime


def base_name(filename: str) -> str:
    """The file's own name: browsers may send a full path, with either kind of slash."""
    return PurePosixPath(filename.replace("\\", "/")).name


@router.post("/documents", status_code=202)
async def upload_document(
    request: Request,
    file: Annotated[UploadFile, File()],
    principal: Annotated[Principal, Depends(require_upload_admin)],
    engine: Annotated[AsyncEngine, Depends(require_engine)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> UploadOut:
    """Store the file as `queued` with one queued job; the worker indexes it later (R7-R10)."""
    # One byte past the cap is enough to know the file is too large (R9).
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="File too large")
    if not data:
        raise HTTPException(status_code=422, detail="File is empty")
    name = base_name(file.filename or "")
    try:
        source_type = detect_source_type(name, data)
    except UnsupportedFileType:
        raise HTTPException(
            status_code=415, detail="Only Markdown and PDF files are supported"
        ) from None

    async with tenant_session(engine, principal.tenant_id) as session:
        document = await create_document(
            session,
            principal.tenant_id,
            title=name[:MAX_TITLE_CHARS],
            filename=name[:MAX_FILENAME_CHARS],
            source_type=source_type,
            content=data,
            uploaded_by=principal.user_id,
        )
        await enqueue_job(
            session, principal.tenant_id, document.id, max_attempts=settings.job_max_attempts
        )
    # After the commit, so the woken worker can see the job (R23).
    worker = getattr(request.app.state, "worker", None)
    if worker is not None:
        worker.wake()
    return UploadOut(id=document.id, title=document.title, status=document.status)


@router.get("/documents")
async def documents(
    principal: Annotated[Principal, Depends(require_role(Role.ADMIN))],
    engine: Annotated[AsyncEngine, Depends(require_engine)],
) -> list[DocumentOut]:
    """Every admin of the tenant may look, the demo admin included (R11)."""
    async with tenant_session(engine, principal.tenant_id) as session:
        summaries = await list_documents(session, principal.tenant_id)
    return [DocumentOut.model_validate(summary) for summary in summaries]
