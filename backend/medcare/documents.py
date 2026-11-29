import asyncio
import unicodedata
from datetime import datetime
from typing import Annotated
from urllib.parse import quote, unquote
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, insert, select, text
from starlette.requests import ClientDisconnect

from medcare.access import audit
from medcare.api import CurrentUser, Database
from medcare.care import owned_patient, required
from medcare.models import DocumentChunk, MedicalDocument, Patient
from medcare.schemas import PageSize, View

UPLOAD_PATH = "/api/documents"
FILE_LIMIT = 5 * 1024 * 1024
STORE_LIMIT = 128 * 1024 * 1024
FILE_COUNT_LIMIT = 50
CHUNK_SIZE = 64 * 1024
DOCUMENT_LOCK = 64460265013653782
SIGNATURES = {
    "application/pdf": b"%PDF-",
    "image/jpeg": b"\xff\xd8\xff",
    "image/png": b"\x89PNG\r\n\x1a\n",
}

documents = APIRouter(tags=["medical documents"])


class DocumentView(View):
    id: UUID
    name: str
    size: int
    created_at: datetime


def document_name(raw: str) -> str:
    name = unicodedata.normalize("NFC", unquote(raw, errors="replace")).strip()
    if not 1 <= len(name) <= 150 or any(
        ch in "/\\" or unicodedata.category(ch).startswith("C") for ch in name
    ):
        raise HTTPException(422, "Invalid document name")
    return name


async def locked_quota(db: Database, patient_id: UUID) -> int:
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": DOCUMENT_LOCK})
    stored = await db.scalar(select(func.coalesce(func.sum(MedicalDocument.size), 0)))
    count = await db.scalar(
        select(func.count())
        .select_from(MedicalDocument)
        .where(MedicalDocument.patient_id == patient_id)
    )
    if count >= FILE_COUNT_LIMIT or stored >= STORE_LIMIT:
        raise HTTPException(409, "Document quota reached")
    return min(FILE_LIMIT, STORE_LIMIT - stored)


@documents.post("/documents", status_code=201)
async def upload(
    patient_id: UUID,
    request: Request,
    user: CurrentUser,
    db: Database,
    name: Annotated[str, Header(alias="X-Document-Name", max_length=1800)],
) -> DocumentView:
    await owned_patient(db, patient_id, user)
    content_type = request.headers.get("content-type", "").lower()
    signature = SIGNATURES.get(content_type)
    if signature is None:
        raise HTTPException(415, "Unsupported document type")
    name = document_name(name)
    if request.app.state.upload_slot.locked():
        raise HTTPException(429, "Another upload is in progress")
    async with request.app.state.upload_slot:
        maximum = await locked_quota(db, patient_id)
        document = MedicalDocument(
            patient_id=patient_id, name=name, content_type=content_type, size=0
        )
        db.add(document)
        await db.flush()
        buffer = bytearray()
        size = 0
        part = 0
        try:
            async with asyncio.timeout(18):
                async for fragment in request.stream():
                    size += len(fragment)
                    if size > maximum:
                        raise HTTPException(413, "Document is too large")
                    buffer.extend(fragment)
                    if (
                        part == 0
                        and len(buffer) >= len(signature)
                        and not buffer.startswith(signature)
                    ):
                        raise HTTPException(415, "Document signature does not match")
                    while len(buffer) >= CHUNK_SIZE:
                        await db.execute(
                            insert(DocumentChunk).values(
                                document_id=document.id,
                                part=part,
                                payload=bytes(buffer[:CHUNK_SIZE]),
                            )
                        )
                        del buffer[:CHUNK_SIZE]
                        part += 1
        except TimeoutError as exc:
            raise HTTPException(408, "Upload timed out") from exc
        except ClientDisconnect as exc:
            raise HTTPException(400, "Upload interrupted") from exc
        if size < len(signature):
            raise HTTPException(415, "Incomplete document")
        if buffer:
            db.add(DocumentChunk(document_id=document.id, part=part, payload=bytes(buffer)))
        document.size = size
        audit(db, user.id, document.id, "document.uploaded")
        return DocumentView.model_validate(document)


@documents.get("/patients/{patient_id}/documents")
async def document_list(
    patient_id: UUID,
    user: CurrentUser,
    db: Database,
    limit: PageSize = 30,
    after: UUID | None = None,
) -> list[DocumentView]:
    await owned_patient(db, patient_id, user)
    query = (
        select(MedicalDocument)
        .where(MedicalDocument.patient_id == patient_id)
        .order_by(MedicalDocument.id)
        .limit(limit)
    )
    if after:
        query = query.where(MedicalDocument.id > after)
    return [DocumentView.model_validate(row) for row in await db.scalars(query)]


def owned_document(document_id: UUID, user_id: UUID):
    return (
        select(MedicalDocument)
        .join(Patient, Patient.id == MedicalDocument.patient_id)
        .where(MedicalDocument.id == document_id, Patient.owner_id == user_id)
    )


@documents.get("/documents/{document_id}")
async def download(document_id: UUID, request: Request, user: CurrentUser, db: Database):
    document = required(await db.scalar(owned_document(document_id, user.id)))
    audit(db, user.id, document.id, "document.downloaded")
    sessions = request.app.state.sessions

    async def chunks():
        part = 0
        while part * CHUNK_SIZE < document.size:
            async with sessions() as reader:
                batch = (
                    await reader.scalars(
                        select(DocumentChunk.payload)
                        .where(DocumentChunk.document_id == document_id, DocumentChunk.part >= part)
                        .order_by(DocumentChunk.part)
                        .limit(4)
                    )
                ).all()
            if not batch:
                return
            for payload in batch:
                yield payload
            part += len(batch)

    return StreamingResponse(
        chunks(),
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(document.size),
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(document.name)}",
        },
    )


@documents.delete("/documents/{document_id}", status_code=204)
async def remove(document_id: UUID, user: CurrentUser, db: Database) -> None:
    document = required(
        await db.scalar(owned_document(document_id, user.id).with_for_update(of=MedicalDocument))
    )
    await db.delete(document)
    audit(db, user.id, document.id, "document.removed")
