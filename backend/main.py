"""Prepwise FastAPI application.

Run with:
    uvicorn main:app --reload --port 8000
from the backend directory (using the backend/.venv interpreter).
"""
from __future__ import annotations

import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

import chat_service
import preferences as prefs
import rag
import advanced
from config import settings
from db import get_db, init_db, SessionLocal
from models import (
    Conversation,
    Document,
    DocumentChunk,
    Message,
    PlanSubject,
    PlanTask,
    QuizAttempt,
    QuizQuestion,
    StudyPlan,
    Subject,
    _utcnow,
)
from pdf_utils import PDFExtractionError, extract_pages
from providers.base import LLMError
from providers.gemini import get_provider
from schemas import (
    ChatRequest,
    ChatResponse,
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    ConversationUpdate,
    DocumentOut,
    MessageOut,
    PlanSubjectBase,
    PlanSubjectOut,
    PlanTaskOut,
    PlanTaskUpdate,
    PreferenceUpdate,
    PerformanceStats,
    QuizAttemptCreate,
    QuizAttemptOut,
    QuizQuestionOut,
    QuizSubmitBody,
    RescheduleRequest,
    RescheduleResult,
    SimplifyRequest,
    SourceRef,
    StudyPlanCreate,
    StudyPlanGenerate,
    StudyPlanOut,
    StudyPlanUpdate,
    UploadResult,
)

logger = logging.getLogger("prepwise")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    logger.info("Prepwise API started. DB + storage ready.")
    yield
    logger.info("Prepwise API shutting down.")


app = FastAPI(
    title="Prepwise API",
    description="Backend API for the Prepwise AI study platform.",
    version="2.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def remove_api_prefix(request, call_next):
    """Allow the frontend to call /api/... while routes are defined without it."""
    path = request.scope["path"]
    if path.startswith("/api/"):
        request.scope["path"] = path[4:]
    elif path == "/api":
        request.scope["path"] = "/"

    response = await call_next(request)
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(advanced.router)


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt is not None else None


def _conversation_out(conv: Conversation) -> ConversationOut:
    return ConversationOut(
        id=conv.id,
        title=conv.title,
        mode=conv.mode,
        created_at=_iso(conv.created_at),
        updated_at=_iso(conv.updated_at),
    )


def _document_out(doc: Document) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        subject=doc.subject,
        filename=doc.filename,
        pages=doc.pages,
        char_count=doc.char_count,
        chunk_count=doc.chunk_count,
        is_scanned=doc.is_scanned,
        created_at=_iso(doc.created_at),
    )


def _get_conversation(db: Session, conversation_id: int) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return conv


def _gather_context(
    db: Session, query: str, document_ids: Optional[List[int]]
) -> tuple[str, List[dict]]:
    """Retrieve relevant document chunks for the query (empty if none)."""
    doc_count = db.query(Document).count()
    if doc_count == 0:
        return "", []
    try:
        results = rag.retrieve(db, query, document_ids=document_ids)
    except LLMError as exc:
        logger.warning("RAG retrieval failed: %s", exc.message)
        return "", []
    return rag.format_context(results), results


def _source_refs(results: List[dict]) -> List[SourceRef]:
    refs: List[SourceRef] = []
    for r in results:
        refs.append(
            SourceRef(
                document_id=r["document_id"],
                filename=r["filename"],
                page=r["page"],
                score=r["score"],
            )
        )
    return refs


def _documents_text(
    db: Session,
    document_ids: Optional[List[int]] = None,
    subject: Optional[str] = None,
    limit: int = 6000,
) -> str:
    """Concatenate stored chunk text for the given documents/subject.

    The extracted text is already persisted in document_chunks, so this reuses
    it for plan generation and simplified learning without re-reading PDFs.
    """
    stmt = select(DocumentChunk).join(
        Document, DocumentChunk.document_id == Document.id
    )
    if document_ids:
        stmt = stmt.where(DocumentChunk.document_id.in_(document_ids))
    if subject:
        stmt = stmt.where(Document.subject == subject)
    stmt = stmt.order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
    rows = db.execute(stmt).scalars().all()
    parts: List[str] = []
    total = 0
    for row in rows:
        if not row.text:
            continue
        parts.append(row.text)
        total += len(row.text)
        if total >= limit:
            break
    return "\n\n".join(parts)[:limit]


def _parse_quiz_json(text: str) -> List[dict]:
    """Best-effort parse of an LLM quiz response into normalized questions."""
    if not text:
        return []
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t[:4].lower() == "json":
            t = t[4:]
    start = t.find("[")
    end = t.rfind("]")
    if start == -1 or end == -1:
        return []
    try:
        data = json.loads(t[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out: List[dict] = []
    for q in data:
        if not isinstance(q, dict):
            continue
        qtext = str(q.get("question") or q.get("question_text") or "").strip()
        options = q.get("options") or []
        if not isinstance(options, list):
            options = [str(options)]
        options = [str(o).strip() for o in options if str(o).strip()]
        if not qtext or len(options) < 2:
            continue
        out.append(
            {
                "question": qtext,
                "options": options[:6],
                "correct_answer": str(
                    q.get("correct_answer") or q.get("answer") or "A"
                ).strip(),
                "explanation": str(q.get("explanation") or "").strip(),
            }
        )
        if len(out) >= 5:
            break
    return out


def _choice_index(value: str, options: List[str]) -> int:
    """Map an answer (letter or option text) to an option index, else -1."""
    v = (value or "").strip()
    if not v:
        return -1
    upper = v.upper()
    if len(v) == 1 and upper in "ABCDEFGH":
        idx = ord(upper) - 65
        return idx if idx < len(options) else -1
    if len(v) >= 2 and upper[0] in "ABCDEFGH" and v[1] in ".):- ":
        idx = ord(upper[0]) - 65
        if idx < len(options):
            return idx
    for i, o in enumerate(options):
        if o.strip().lower() == v.lower():
            return i
    for i, o in enumerate(options):
        if o.strip().lower() and o.strip().lower() in v.lower():
            return i
    return -1


def _grade_question(options: List[str], correct: str, user: str) -> bool:
    if not user or not user.strip():
        return False
    ci = _choice_index(correct, options)
    ui = _choice_index(user, options)
    if ci != -1 and ui != -1:
        return ci == ui
    return correct.strip().lower() == user.strip().lower()


def _store_raw_pdf(digest: str, safe_name: str, content: bytes) -> str:
    """Best-effort save of the original PDF; returns the path or "".

    Serverless platforms such as Vercel have a read-only / ephemeral
    filesystem, so raw files are NOT stored there. This is safe because the
    extracted text and embeddings are persisted in the database
    (document_chunks) and nothing else depends on the stored file.
    """
    if os.environ.get("VERCEL") or not getattr(settings, "STORE_RAW_PDFS", True):
        return ""
    try:
        upload_dir = Path(settings.UPLOAD_DIR)
        upload_dir.mkdir(parents=True, exist_ok=True)
        path = upload_dir / f"{digest[:12]}_{safe_name}"
        path.write_bytes(content)
        return str(path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not store raw PDF (continuing without it): %s", exc)
        return ""


# ------------------------------------------------------------------
# Health
# ------------------------------------------------------------------

@app.get("/health")
def health():
    provider = get_provider()
    return {
        "status": "ok",
        "service": "prepwise-api",
        "version": "2.0.0",
        "ai_provider": provider.name if provider.available else "unconfigured",
        "ai_available": provider.available,
        "model": settings.GEMINI_CHAT_MODEL,
        "model_chain": (
            provider._model_chain(settings.GEMINI_CHAT_MODEL)
            if provider.available
            else []
        ),
        "fast_model": settings.GEMINI_FAST_MODEL,
        "embedding_model": settings.GEMINI_EMBEDDING_MODEL,
        "request_timeout_ms": settings.REQUEST_TIMEOUT_MS,
        "documents": True,
    }


@app.get("/health/provider")
def health_provider():
    """Live probe of the configured chat model chain (small token cost).

    Returns per-model status so configuration (404/401) errors are clearly
    distinguishable from temporary provider outages (429/503).
    """
    provider = get_provider()
    if not provider.available:
        raise HTTPException(
            status_code=503,
            detail="AI provider is not configured. Set GEMINI_API_KEY in backend/.env.",
        )
    try:
        return provider.probe()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:200]) from exc


@app.get("/")
def home():
    return {"message": "Prepwise backend is running!", "docs": "/docs"}


# ------------------------------------------------------------------
# Conversations CRUD
# ------------------------------------------------------------------

@app.post("/conversations", response_model=ConversationOut, status_code=201)
def create_conversation(payload: ConversationCreate, db: Session = Depends(get_db)):
    conv = Conversation(title=payload.title or "New chat", mode=payload.mode)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return _conversation_out(conv)


@app.get("/conversations", response_model=List[ConversationOut])
def list_conversations(db: Session = Depends(get_db)):
    rows = db.execute(
        select(Conversation).order_by(Conversation.updated_at.desc())
    ).scalars().all()
    return [_conversation_out(c) for c in rows]


@app.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: int, db: Session = Depends(get_db)):
    conv = _get_conversation(db, conversation_id)
    detail = ConversationDetail(
        id=conv.id,
        title=conv.title,
        mode=conv.mode,
        created_at=_iso(conv.created_at),
        updated_at=_iso(conv.updated_at),
        messages=[
            MessageOut(
                id=m.id,
                role=m.role,
                content=m.content,
                created_at=_iso(m.created_at),
            )
            for m in conv.messages
        ],
    )
    return detail


@app.patch("/conversations/{conversation_id}", response_model=ConversationOut)
def update_conversation(
    conversation_id: int, payload: ConversationUpdate, db: Session = Depends(get_db)
):
    conv = _get_conversation(db, conversation_id)
    if payload.title is not None:
        conv.title = payload.title.strip()[:200] or conv.title
    if payload.mode is not None:
        conv.mode = payload.mode
    db.commit()
    db.refresh(conv)
    return _conversation_out(conv)


@app.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: int, db: Session = Depends(get_db)):
    conv = _get_conversation(db, conversation_id)
    db.delete(conv)
    db.commit()
    return None


# ------------------------------------------------------------------
# Chat (non-streaming)
# ------------------------------------------------------------------

@app.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, db: Session = Depends(get_db)):
    provider = get_provider()
    if not provider.available:
        raise HTTPException(
            status_code=503,
            detail="AI provider is not configured. Set GEMINI_API_KEY in backend/.env.",
        )

    # Resolve conversation
    if payload.conversation_id:
        conv = _get_conversation(db, payload.conversation_id)
        mode = conv.mode
    else:
        conv = Conversation(title=chat_service.derive_title(payload.message), mode=payload.mode)
        db.add(conv)
        db.commit()
        db.refresh(conv)
        mode = conv.mode

    user_msg = Message(conversation_id=conv.id, role="user", content=payload.message)
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)

    context, results = _gather_context(db, payload.message, payload.document_ids)
    history = list(conv.messages)  # includes the just-saved user message

    inputs = chat_service.prepare_turn(
        provider,
        conv,
        history,
        mode=mode,
        preferences=prefs.prompt_preferences(db),
        rag_context=context,
        sources=results,
    )

    try:
        answer = provider.generate(
            system=inputs["system"], contents=inputs["contents"]
        )
    except LLMError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    assistant = Message(
        conversation_id=conv.id, role="assistant", content=answer
    )
    db.add(assistant)
    conv.updated_at = _utcnow()
    db.commit()
    db.refresh(assistant)

    return ChatResponse(
        conversation_id=conv.id,
        message_id=assistant.id,
        answer=answer,
        sources=_source_refs(results),
    )


# ------------------------------------------------------------------
# Chat (streaming via SSE)
# ------------------------------------------------------------------

def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@app.post("/chat/stream")
def chat_stream(payload: ChatRequest, db: Session = Depends(get_db)):
    provider = get_provider()
    if not provider.available:
        raise HTTPException(
            status_code=503,
            detail="AI provider is not configured. Set GEMINI_API_KEY in backend/.env.",
        )

    # Resolve conversation (own session; generator manages its lifecycle)
    if payload.conversation_id:
        conv = db.get(Conversation, payload.conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        mode = conv.mode
    else:
        conv = Conversation(
            title=chat_service.derive_title(payload.message), mode=payload.mode
        )
        db.add(conv)
        db.commit()
        db.refresh(conv)
        mode = conv.mode

    user_msg = Message(conversation_id=conv.id, role="user", content=payload.message)
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)

    conv_id = conv.id
    user_msg_id = user_msg.id

    context, results = _gather_context(db, payload.message, payload.document_ids)
    history = list(conv.messages)
    inputs = chat_service.prepare_turn(
        provider,
        conv,
        history,
        mode=mode,
        preferences=prefs.prompt_preferences(db),
        rag_context=context,
        sources=results,
    )
    source_refs = [r for r in results]

    def event_stream():
        accumulated = []
        # Use an isolated session so DB writes survive client disconnects.
        gen_db = SessionLocal()
        try:
            yield _sse(
                {
                    "type": "meta",
                    "conversation_id": conv_id,
                    "user_message_id": user_msg_id,
                    "sources": [
                        {
                            "document_id": s["document_id"],
                            "filename": s["filename"],
                            "page": s["page"],
                            "score": s["score"],
                        }
                        for s in source_refs
                    ],
                }
            )
            try:
                for chunk in provider.stream(
                    system=inputs["system"], contents=inputs["contents"]
                ):
                    accumulated.append(chunk)
                    yield _sse({"type": "chunk", "text": chunk})
            except LLMError as exc:
                yield _sse({"type": "error", "message": exc.message, "status": exc.status_code})
                gen_db.rollback()
                return

            full = "".join(accumulated).strip()
            if not full:
                yield _sse(
                    {"type": "error", "message": "The AI returned an empty response.", "status": 502}
                )
                gen_db.rollback()
                return

            assistant = Message(
                conversation_id=conv_id, role="assistant", content=full
            )
            gen_db.add(assistant)
            gen_db.commit()
            gen_db.refresh(assistant)

            # Touch conversation updated_at so it re-orders to the top of history.
            gen_conv = gen_db.get(Conversation, conv_id)
            if gen_conv is not None:
                gen_conv.updated_at = _utcnow()
                gen_db.commit()

            yield _sse(
                {
                    "type": "done",
                    "message_id": assistant.id,
                    "conversation_id": conv_id,
                }
            )
        finally:
            gen_db.close()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ------------------------------------------------------------------
# Documents (RAG)
# ------------------------------------------------------------------

@app.post("/documents/upload", response_model=UploadResult)
async def upload_document(
    file: UploadFile = File(...),
    subject: str = Form("General"),
    db: Session = Depends(get_db),
):
    filename = file.filename or "unknown.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed.")

    content = await file.read()
    await file.close()

    if not content:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")
    if len(content) > settings.MAX_FILE_SIZE_BYTES:
        mb = settings.MAX_FILE_SIZE_BYTES // (1024 * 1024)
        raise HTTPException(
            status_code=400, detail=f"PDF exceeds the {mb} MB limit."
        )

    try:
        pages, is_scanned = extract_pages(content)
    except PDFExtractionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    digest = rag.content_hash(pages)

    # Duplicate detection
    existing = db.execute(
        select(Document).where(Document.content_hash == digest)
    ).scalar_one_or_none()
    if existing is not None:
        return UploadResult(
            document=_document_out(existing),
            message=f"'{filename}' is already uploaded (duplicate skipped).",
            duplicate=True,
        )

    # Optionally persist the raw file (skipped on serverless hosts like Vercel;
    # the extracted text lives in the database either way).
    safe_name = filename.replace("/", "_").replace("\\", "_")
    stored_path = _store_raw_pdf(digest, safe_name, content)

    doc = Document(
        subject=subject.strip() or "General",
        filename=filename,
        stored_path=stored_path,
        pages=len(pages),
        char_count=sum(len(t) for _, t in pages),
        content_hash=digest,
        is_scanned=is_scanned,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    if is_scanned:
        return UploadResult(
            document=_document_out(doc),
            message="No selectable text found. This looks like a scanned/image PDF; OCR is required to index it.",
        )

    chunks = rag.chunk_pages(pages)
    if not chunks:
        return UploadResult(
            document=_document_out(doc),
            message="The PDF contained no indexable text.",
        )

    try:
        rag.store_document_chunks(db, doc, chunks)
        db.commit()
        db.refresh(doc)
    except LLMError as exc:
        db.rollback()
        logger.error("Embedding failed during upload: %s", exc.message)
        return UploadResult(
            document=_document_out(doc),
            message=f"Document stored but could not be indexed (embeddings failed): {exc.message}",
        )

    return UploadResult(
        document=_document_out(doc),
        message=f"Indexed '{filename}': {doc.pages} pages, {doc.chunk_count} chunks.",
    )


@app.get("/documents", response_model=List[DocumentOut])
def list_documents(db: Session = Depends(get_db)):
    rows = db.execute(select(Document).order_by(Document.created_at.desc())).scalars().all()
    return [_document_out(d) for d in rows]


@app.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: int, db: Session = Depends(get_db)):
    ok = rag.delete_document(db, document_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Document not found.")
    return None


# ------------------------------------------------------------------
# Subjects
# ------------------------------------------------------------------

@app.get("/subjects", response_model=List[dict])
def list_subjects(db: Session = Depends(get_db)):
    rows = db.execute(select(Subject).order_by(Subject.created_at.asc())).scalars().all()
    return [
        {
            "id": r.id,
            "name": r.name,
            "exam_date": r.exam_date,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@app.post("/subjects", status_code=201)
def create_subject(name: str = Form(...), exam_date: str = Form(""), db: Session = Depends(get_db)):
    subject = Subject(name=name.strip(), exam_date=exam_date.strip())
    db.add(subject)
    db.commit()
    db.refresh(subject)
    return {
        "id": subject.id,
        "name": subject.name,
        "exam_date": subject.exam_date,
        "created_at": subject.created_at.isoformat() if subject.created_at else None,
    }


# ------------------------------------------------------------------
# Study Plans
# ------------------------------------------------------------------

def _plan_out(plan: StudyPlan) -> StudyPlanOut:
    return StudyPlanOut(
        id=plan.id,
        title=plan.title,
        daily_availability_minutes=plan.daily_availability_minutes,
        total_subjects=plan.total_subjects,
        is_active=plan.is_active,
        session_minutes=getattr(plan, "session_minutes", 45) or 45,
        break_minutes=getattr(plan, "break_minutes", 10) or 0,
        created_at=plan.created_at.isoformat() if plan.created_at else None,
        updated_at=plan.updated_at.isoformat() if plan.updated_at else None,
        subjects=[
            PlanSubjectOut(
                id=s.id,
                plan_id=s.plan_id,
                subject_name=s.subject_name,
                exam_date=s.exam_date,
                allocated_minutes=s.allocated_minutes,
                pages_analyzed=s.pages_analyzed,
                document_ids=json.loads(s.document_ids or "[]"),
                order_index=s.order_index,
                priority=getattr(s, "priority", "medium") or "medium",
                difficulty=getattr(s, "difficulty", "medium") or "medium",
                tasks=[
                    PlanTaskOut(
                        id=t.id,
                        subject_id=t.subject_id,
                        task_title=t.task_title,
                        task_type=t.task_type,
                        due_date=t.due_date,
                        is_completed=t.is_completed,
                        completed_at=t.completed_at.isoformat() if t.completed_at else None,
                        minutes_spent=t.minutes_spent,
                        planned_minutes=getattr(t, "planned_minutes", 0) or 0,
                    )
                    for t in s.tasks
                ],
            )
            for s in plan.subjects
        ],
    )


@app.post("/study-plans", response_model=StudyPlanOut, status_code=201)
def create_study_plan(payload: StudyPlanCreate, db: Session = Depends(get_db)):
    plan = StudyPlan(
        title=payload.title or "My Study Plan",
        daily_availability_minutes=payload.daily_availability_minutes,
        total_subjects=len(payload.subjects),
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)

    for idx, subj in enumerate(payload.subjects):
        ps = PlanSubject(
            plan_id=plan.id,
            subject_name=subj.subject_name,
            exam_date=subj.exam_date or "",
            allocated_minutes=subj.allocated_minutes,
            pages_analyzed=subj.pages_analyzed,
            document_ids=json.dumps(subj.document_ids),
            order_index=idx,
        )
        db.add(ps)
        db.commit()
        db.refresh(ps)

        # Generate default study tasks for this subject
        task_count = max(1, subj.allocated_minutes // 60)
        for t in range(task_count):
            task = PlanTask(
                subject_id=ps.id,
                task_title=f"Study {subj.subject_name} - Session {t + 1}",
                task_type="study",
                due_date=subj.exam_date or "",
            )
            db.add(task)
        db.commit()

    return _plan_out(plan)


MAX_PLAN_HORIZON_DAYS = 45

_TOPIC_PHASES = [
    "Foundations & overview",
    "Core concepts",
    "Key definitions",
    "Worked examples",
    "Practice problems",
    "Deep dive: tricky topics",
    "Applied questions",
    "Consolidation & notes",
]


def _heuristic_topics(subject_name: str, days: int) -> List[str]:
    days = max(1, days)
    return [
        f"{subject_name}: {_TOPIC_PHASES[i % len(_TOPIC_PHASES)]}"
        for i in range(days)
    ]


def _subject_topics(provider, subject_name: str, context: str, days: int) -> List[str]:
    """Build an ordered list of study topics from the subject's material.

    Tries the AI once for a realistic sequence and falls back to a deterministic
    phase-based plan if the provider is unavailable or returns unusable output.
    """
    default = _heuristic_topics(subject_name, days)
    if not provider.available or days <= 0 or not context.strip():
        return default
    try:
        system = (
            "You are an expert academic study planner. Given a subject and a "
            "sample of its study material, produce a sensible ordered sequence "
            "of short study-topic titles that build from fundamentals toward "
            "revision. Return ONLY a JSON array of strings. No markdown, no prose."
        )
        contents = (
            f"Subject: {subject_name}\nNumber of entries: {days}\n"
            f'Material excerpt:\n"""\n{context[:3500]}\n"""\n'
            "Return the JSON array now."
        )
        raw = provider.generate(system=system, contents=contents)
        t = raw.strip().strip("`")
        if t[:4].lower() == "json":
            t = t[4:]
        start = t.find("[")
        end = t.rfind("]")
        if start == -1 or end == -1:
            return default
        arr = json.loads(t[start : end + 1])
        cleaned = [str(x).strip()[:120] for x in arr if str(x).strip()]
        if not cleaned:
            return default
        return [cleaned[i % len(cleaned)] for i in range(days)]
    except Exception:  # noqa: BLE001 - AI enhancement is best-effort
        return default


@app.post("/study-plans/generate", response_model=StudyPlanOut, status_code=201)
def generate_study_plan(payload: StudyPlanGenerate, db: Session = Depends(get_db)):
    """Generate a realistic, day-by-day study plan and persist it.

    Validates subjects/exam dates/availability, distributes the daily minutes
    across subjects weighted by urgency and material size, protects the final
    days before each exam for revision, and adds a mid-way practice quiz.
    """
    if not payload.subjects:
        raise HTTPException(
            status_code=400, detail="Add at least one subject with an exam date."
        )
    if payload.daily_availability_minutes < 15:
        raise HTTPException(
            status_code=400, detail="Daily availability must be at least 15 minutes."
        )

    provider = get_provider()
    today = date.today()

    prepared = []
    for s in payload.subjects:
        name = s.subject_name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Every subject needs a name.")
        try:
            exam = datetime.strptime(s.exam_date.strip(), "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Exam date for '{name}' must be a valid date (YYYY-MM-DD).",
            ) from None
        days_left = max(1, (exam - today).days)
        context = ""
        if s.document_ids:
            context = _documents_text(db, document_ids=s.document_ids, limit=3500)
        prepared.append(
            {
                "name": name,
                "exam": exam,
                "days_left": days_left,
                "document_ids": s.document_ids or [],
                "pages": s.pages_analyzed,
                "context": context,
                "priority": s.priority,
                "difficulty": s.difficulty,
            }
        )

    max_days = min(MAX_PLAN_HORIZON_DAYS, max(p["days_left"] for p in prepared))

    for p in prepared:
        p["topics"] = _subject_topics(
            provider, p["name"], p["context"], min(max_days, p["days_left"]) or 1
        )

    plan = StudyPlan(
        title=payload.title or "My Study Plan",
        daily_availability_minutes=payload.daily_availability_minutes,
        total_subjects=len(prepared),
        session_minutes=payload.session_minutes,
        break_minutes=payload.break_minutes,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)

    ps_map = {}
    allocated = {}
    for idx, p in enumerate(prepared):
        ps = PlanSubject(
            plan_id=plan.id,
            subject_name=p["name"],
            exam_date=p["exam"].isoformat(),
            allocated_minutes=0,
            pages_analyzed=p["pages"],
            document_ids=json.dumps(p["document_ids"]),
            order_index=idx,
            priority=p["priority"],
            difficulty=p["difficulty"],
        )
        db.add(ps)
        db.commit()
        db.refresh(ps)
        ps_map[p["name"]] = ps
        allocated[p["name"]] = 0

        existing = (
            db.execute(select(Subject).where(Subject.name == p["name"]))
            .scalars()
            .first()
        )
        if existing:
            existing.exam_date = p["exam"].isoformat()
        else:
            db.add(Subject(name=p["name"], exam_date=p["exam"].isoformat()))
    db.commit()

    priority_factor = {"low": 0.7, "medium": 1.0, "high": 1.4}
    difficulty_factor = {"easy": 0.9, "medium": 1.0, "hard": 1.15}

    for d in range(max_days):
        day = today + timedelta(days=d)
        study_active = [p for p in prepared if (p["exam"] - day).days >= 1]
        if not study_active:
            continue
        weights = []
        for p in study_active:
            remaining = (p["exam"] - day).days
            weights.append(
                1.0
                / max(1, remaining)
                * (1.0 + p["pages"] / 200.0)
                * priority_factor.get(p["priority"], 1.0)
                * difficulty_factor.get(p["difficulty"], 1.0)
            )
        total_w = sum(weights) or 1.0
        for p, w in zip(study_active, weights):
            raw_minutes = payload.daily_availability_minutes * (w / total_w)
            minutes = max(20, int(round(raw_minutes / 5.0) * 5))
            remaining = (p["exam"] - day).days
            if remaining <= 2:
                task_type = "revision"
                title = f"Revision – {p['name']}"
            else:
                title = p["topics"][d % len(p["topics"])]
                task_type = "study"
            db.add(
                PlanTask(
                    subject_id=ps_map[p["name"]].id,
                    task_title=title,
                    task_type=task_type,
                    due_date=day.isoformat(),
                    planned_minutes=minutes,
                )
            )
            allocated[p["name"]] += minutes

    # A mid-way practice quiz per subject.
    for p in prepared:
        mid = today + timedelta(days=max(1, p["days_left"] // 2))
        if mid <= p["exam"]:
            db.add(
                PlanTask(
                    subject_id=ps_map[p["name"]].id,
                    task_title=f"Practice quiz – {p['name']}",
                    task_type="quiz",
                    due_date=mid.isoformat(),
                    planned_minutes=15,
                )
            )
    db.commit()

    for p in prepared:
        ps_map[p["name"]].allocated_minutes = allocated[p["name"]]
    plan.total_subjects = len(prepared)
    db.commit()
    db.refresh(plan)
    return _plan_out(plan)


@app.get("/study-plans", response_model=List[StudyPlanOut])
def list_study_plans(db: Session = Depends(get_db)):
    rows = (
        db.execute(select(StudyPlan).order_by(StudyPlan.updated_at.desc()))
        .scalars()
        .all()
    )
    return [_plan_out(p) for p in rows]


@app.get("/study-plans/{plan_id}", response_model=StudyPlanOut)
def get_study_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = db.get(StudyPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Study plan not found.")
    return _plan_out(plan)


@app.patch("/study-plans/{plan_id}", response_model=StudyPlanOut)
def update_study_plan(plan_id: int, payload: StudyPlanUpdate, db: Session = Depends(get_db)):
    plan = db.get(StudyPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Study plan not found.")
    if payload.title is not None:
        plan.title = payload.title.strip() or plan.title
    if payload.daily_availability_minutes is not None:
        plan.daily_availability_minutes = payload.daily_availability_minutes
    if payload.is_active is not None:
        plan.is_active = payload.is_active
    db.commit()
    db.refresh(plan)
    return _plan_out(plan)


@app.patch(
    "/study-plans/{plan_id}/tasks/{task_id}", response_model=PlanTaskOut
)
def update_plan_task(
    plan_id: int, task_id: int, payload: PlanTaskUpdate, db: Session = Depends(get_db)
):
    task = db.get(PlanTask, task_id)
    if not task or task.subject.plan_id != plan_id:
        raise HTTPException(status_code=404, detail="Task not found.")
    if payload.is_completed is not None:
        task.is_completed = payload.is_completed
        if payload.is_completed:
            task.completed_at = datetime.now(timezone.utc)
            if payload.minutes_spent is None and not task.minutes_spent:
                task.minutes_spent = getattr(task, "planned_minutes", 0) or 25
        else:
            task.completed_at = None
    if payload.minutes_spent is not None:
        task.minutes_spent = payload.minutes_spent
    db.commit()
    db.refresh(task)
    return PlanTaskOut(
        id=task.id,
        subject_id=task.subject_id,
        task_title=task.task_title,
        task_type=task.task_type,
        due_date=task.due_date,
        is_completed=task.is_completed,
        completed_at=task.completed_at.isoformat() if task.completed_at else None,
        minutes_spent=task.minutes_spent,
        planned_minutes=getattr(task, "planned_minutes", 0) or 0,
    )


# ------------------------------------------------------------------
# Quizzes
# ------------------------------------------------------------------

@app.post("/quizzes", response_model=QuizAttemptOut, status_code=201)
def generate_quiz(payload: QuizAttemptCreate, db: Session = Depends(get_db)):
    provider = get_provider()
    if not provider.available:
        raise HTTPException(
            status_code=503,
            detail="AI provider is not configured. Set GEMINI_API_KEY in backend/.env.",
        )

    # Gather relevant context from the uploaded study materials.
    context = ""
    try:
        if db.query(Document).count() > 0:
            results = rag.retrieve(
                db,
                f"{payload.topic} {payload.subject}".strip() or "study material",
                top_k=6,
            )
            context = rag.format_context(results)
    except LLMError:
        context = ""

    system = (
        "You are an expert exam generator. Create exactly 5 multiple-choice quiz "
        "questions based on the provided study context and subject. For each "
        "question provide: the question text, 4 options, the correct answer as a "
        "single letter (A, B, C or D) that matches the option's position, and a "
        "brief explanation. Output strictly as a JSON array of objects with keys: "
        "question, options (array of exactly 4 strings), correct_answer (a single "
        "letter), explanation. No markdown fences, no extra text."
    )
    contents = (
        f"Subject: {payload.subject or 'General'}\n"
        f"Topic: {payload.topic or 'Study material'}\n"
        f"Study Context:\n{context[:6000]}\n\n"
        "Generate 5 distinct MCQs now."
    )

    questions_data: List[dict] = []
    try:
        answer = provider.generate(system=system, contents=contents)
        questions_data = _parse_quiz_json(answer)
        if not questions_data:
            retry = provider.generate(
                system=system + " IMPORTANT: Output valid JSON only.",
                contents=contents,
            )
            questions_data = _parse_quiz_json(retry)
    except LLMError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    if not questions_data:
        raise HTTPException(
            status_code=502,
            detail=(
                "Quiz generation failed: the AI did not return a usable question "
                "set. Please try again in a moment."
            ),
        )

    attempt = QuizAttempt(
        subject=payload.subject or "General",
        topic=payload.topic or "Study material",
        score=0,
        total_questions=len(questions_data),
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)

    for q in questions_data:
        db.add(
            QuizQuestion(
                attempt_id=attempt.id,
                question_text=q["question"],
                options=json.dumps(q["options"]),
                correct_answer=q["correct_answer"],
                user_answer="",
                is_correct=False,
                explanation=q["explanation"],
            )
        )
    db.commit()
    db.refresh(attempt)

    return QuizAttemptOut(
        id=attempt.id,
        subject=attempt.subject,
        topic=attempt.topic,
        score=attempt.score,
        total_questions=attempt.total_questions,
        created_at=attempt.created_at.isoformat() if attempt.created_at else None,
        questions=[
            QuizQuestionOut(
                id=qq.id,
                attempt_id=qq.attempt_id,
                question_text=qq.question_text,
                options=json.loads(qq.options or "[]"),
                correct_answer="",
                user_answer=qq.user_answer,
                is_correct=qq.is_correct,
                explanation=qq.explanation,
            )
            for qq in attempt.questions
        ],
    )


@app.get("/quizzes", response_model=List[QuizAttemptOut])
def list_quizzes(db: Session = Depends(get_db)):
    rows = (
        db.execute(select(QuizAttempt).order_by(QuizAttempt.created_at.desc()))
        .scalars()
        .all()
    )
    out = []
    for attempt in rows:
        out.append(
            QuizAttemptOut(
                id=attempt.id,
                subject=attempt.subject,
                topic=attempt.topic,
                score=attempt.score,
                total_questions=attempt.total_questions,
                created_at=attempt.created_at.isoformat() if attempt.created_at else None,
                questions=[
                    QuizQuestionOut(
                        id=qq.id,
                        attempt_id=qq.attempt_id,
                        question_text=qq.question_text,
                        options=json.loads(qq.options or "[]"),
                        correct_answer="",
                        user_answer=qq.user_answer,
                        is_correct=qq.is_correct,
                        explanation=qq.explanation,
                    )
                    for qq in attempt.questions
                ],
            )
        )
    return out


@app.post("/quizzes/{attempt_id}/submit")
def submit_quiz(
    attempt_id: int,
    payload: Optional[QuizSubmitBody] = None,
    db: Session = Depends(get_db),
):
    attempt = db.get(QuizAttempt, attempt_id)
    if not attempt:
        raise HTTPException(status_code=404, detail="Quiz attempt not found.")

    # Persist the student's selected answers (question_id -> answer).
    if payload and payload.answers:
        by_id = {a.question_id: a.user_answer for a in payload.answers}
        for qq in attempt.questions:
            if qq.id in by_id:
                qq.user_answer = by_id[qq.id]

    score = 0
    results = []
    for qq in attempt.questions:
        options = json.loads(qq.options or "[]")
        correct = _grade_question(options, qq.correct_answer, qq.user_answer)
        qq.is_correct = correct
        if correct:
            score += 1
        results.append(
            {
                "id": qq.id,
                "question_text": qq.question_text,
                "options": options,
                "correct_answer": qq.correct_answer,
                "user_answer": qq.user_answer,
                "is_correct": correct,
                "explanation": qq.explanation,
            }
        )

    attempt.score = score
    db.commit()
    db.refresh(attempt)

    return {
        "attempt_id": attempt.id,
        "score": score,
        "total_questions": attempt.total_questions,
        "percentage": round(
            (score / attempt.total_questions * 100) if attempt.total_questions else 0, 1
        ),
        "questions": results,
    }


# ------------------------------------------------------------------
# Performance
# ------------------------------------------------------------------

@app.get("/performance", response_model=PerformanceStats)
def get_performance(db: Session = Depends(get_db)):
    quiz_rows = (
        db.execute(select(QuizAttempt).order_by(QuizAttempt.created_at.desc()))
        .scalars()
        .all()
    )
    total_quizzes = len(quiz_rows)

    percentages = [
        (q.score / q.total_questions * 100) for q in quiz_rows if q.total_questions
    ]
    avg_pct = round(sum(percentages) / len(percentages), 1) if percentages else 0.0

    plan_rows = db.execute(select(StudyPlan)).scalars().all()
    total_tasks = 0
    completed_tasks = 0
    subject_progress = []
    for plan in plan_rows:
        for subj in plan.subjects:
            subj_tasks = subj.tasks
            total_tasks += len(subj_tasks)
            done = sum(1 for t in subj_tasks if t.is_completed)
            completed_tasks += done
            if subj_tasks:
                subject_progress.append(
                    {
                        "subject": subj.subject_name,
                        "exam_date": subj.exam_date,
                        "completed": done,
                        "total": len(subj_tasks),
                        "percent": round(done / len(subj_tasks) * 100, 1),
                    }
                )

    # Topics requiring improvement: group missed quiz questions by topic.
    weak: dict = {}
    for q in quiz_rows:
        for qq in q.questions:
            if qq.user_answer and not qq.is_correct:
                key = (q.subject or "General", q.topic or "Study material")
                weak[key] = weak.get(key, 0) + 1
    weak_topics = sorted(
        (
            {"subject": k[0], "topic": k[1], "missed": v}
            for k, v in weak.items()
        ),
        key=lambda x: x["missed"],
        reverse=True,
    )[:8]

    # Recent activity: mix of quizzes and completed tasks, newest first.
    activity = []
    for q in quiz_rows[:10]:
        activity.append(
            {
                "type": "quiz",
                "subject": q.subject,
                "topic": q.topic,
                "score": q.score,
                "total": q.total_questions,
                "created_at": q.created_at.isoformat() if q.created_at else None,
            }
        )
    for plan in plan_rows:
        for subj in plan.subjects:
            for task in subj.tasks:
                if task.is_completed and task.completed_at:
                    activity.append(
                        {
                            "type": "task",
                            "subject": subj.subject_name,
                            "topic": task.task_title,
                            "created_at": task.completed_at.isoformat(),
                        }
                    )
    activity.sort(key=lambda x: x.get("created_at") or "", reverse=True)

    return PerformanceStats(
        total_quizzes=total_quizzes,
        average_score=avg_pct,
        average_percentage=avg_pct,
        total_tasks=total_tasks,
        completed_tasks=completed_tasks,
        pending_tasks=total_tasks - completed_tasks,
        subject_progress=subject_progress,
        weak_topics=weak_topics,
        recent_activity=activity[:10],
    )


# ------------------------------------------------------------------
# Simplified Learning
# ------------------------------------------------------------------

_SIMPLIFY_STYLES = {
    "explain": (
        "Explain the requested topic in the simplest possible way for a student. "
        "Use short paragraphs, an everyday analogy, and bold key terms."
    ),
    "example": (
        "Explain the requested topic with 2-3 concrete, worked examples that a "
        "student could follow. Keep language simple and encouraging."
    ),
    "keypoints": (
        "List the most important key points for the requested topic as a concise "
        "bullet list, plus a short 'exam tips' note. Keep it high-yield."
    ),
    "summarize": (
        "Summarise the provided study material clearly, covering the main ideas "
        "and any definitions a student must remember."
    ),
}


@app.post("/simplify")
def simplify(payload: SimplifyRequest, db: Session = Depends(get_db)):
    provider = get_provider()
    if not provider.available:
        raise HTTPException(
            status_code=503,
            detail="AI provider is not configured. Set GEMINI_API_KEY in backend/.env.",
        )

    context = ""
    if payload.document_id:
        context = _documents_text(db, document_ids=[payload.document_id], limit=6000)
    elif payload.subject:
        context = _documents_text(db, subject=payload.subject, limit=6000)
    else:
        query = (payload.topic or "study material").strip()
        try:
            context = rag.format_context(rag.retrieve(db, query, top_k=5))
        except LLMError:
            context = ""

    style_prompt = _SIMPLIFY_STYLES[payload.style]
    system = (
        "You are Prepwise, a patient and expert tutor. Help the student understand "
        "their material. Format the answer in markdown."
    )
    material_block = (
        f'Material:\n"""\n{context}\n"""\n\n' if context.strip() else ""
    )
    target = payload.topic or payload.subject or "the selected study material"
    contents = f"{material_block}{style_prompt}\n\nTopic: {target}"

    try:
        answer = provider.generate(system=system, contents=contents)
    except LLMError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return {
        "answer": answer,
        "style": payload.style,
        "used_materials": bool(context.strip()),
    }


# ------------------------------------------------------------------
# Smart Reschedule
# ------------------------------------------------------------------

@app.post("/study-reschedule", response_model=RescheduleResult)
def reschedule_study_plan(payload: RescheduleRequest, db: Session = Depends(get_db)):
    plan = db.get(StudyPlan, payload.plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Study plan not found.")

    today = date.today()
    missed_ids = set(payload.missed_task_ids)

    # Reopen the tasks the student marked as missed/incomplete.
    for task_id in payload.missed_task_ids:
        task = db.get(PlanTask, task_id)
        if task and task.subject.plan_id == payload.plan_id:
            task.is_completed = False
            task.completed_at = None

    protected_revision_days = 0
    rescheduled_ids = []

    for subj in plan.subjects:
        try:
            exam = datetime.strptime(subj.exam_date, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            exam = today + timedelta(days=7)

        # All days from today up to (not including) the exam.
        all_days = []
        d = today
        while d < exam:
            all_days.append(d)
            d += timedelta(days=1)
        if not all_days:
            all_days = [today]

        # Protect the last up-to-2 days before the exam for revision.
        study_days = [dd for dd in all_days if (exam - dd).days > 2] or all_days
        revision_days = [dd for dd in all_days if 1 <= (exam - dd).days <= 2]
        protected_revision_days += len(revision_days)

        pending = [t for t in subj.tasks if not t.is_completed]
        pending.sort(key=lambda t: (t.due_date or "9999", t.id))

        # Re-spread pending study/quiz tasks across the available study days so
        # missed work is pulled into the remaining window before revision.
        for i, task in enumerate(pending):
            if task.task_type == "revision" and revision_days:
                task.due_date = revision_days[i % len(revision_days)].isoformat()
            else:
                task.due_date = study_days[i % len(study_days)].isoformat()
            if task.id in missed_ids:
                rescheduled_ids.append(task.id)

        # Keep at least one revision task inside the protected window.
        if revision_days:
            existing_rev = [t for t in subj.tasks if t.task_type == "revision"]
            for ridx, rday in enumerate(revision_days):
                if ridx < len(existing_rev):
                    existing_rev[ridx].due_date = rday.isoformat()
                else:
                    db.add(
                        PlanTask(
                            subject_id=subj.id,
                            task_title=f"Revision – {subj.subject_name}",
                            task_type="revision",
                            due_date=rday.isoformat(),
                        )
                    )

    plan.updated_at = _utcnow()
    db.commit()
    db.refresh(plan)

    return RescheduleResult(
        plan=_plan_out(plan),
        rescheduled_task_ids=rescheduled_ids,
        protected_revision_days=protected_revision_days,
    )


# ------------------------------------------------------------------
# Preferences
# ------------------------------------------------------------------

@app.get("/preferences")
def get_preferences(db: Session = Depends(get_db)):
    return prefs.get_preferences(db)


@app.post("/preferences")
def update_preference(payload: PreferenceUpdate, db: Session = Depends(get_db)):
    prefs.set_preference(db, payload.key, payload.value)
    return {"key": payload.key, "value": payload.value}


# ------------------------------------------------------------------
# Legacy endpoints (kept for backward compatibility with Study Planner)
# ------------------------------------------------------------------

class LegacyQuestion(BaseModel):
    message: str
    context: Optional[str] = None
    subject: Optional[str] = None
    action: Optional[str] = None


@app.post("/ask-ai")
def ask_ai(question: LegacyQuestion):
    provider = get_provider()
    if not provider.available:
        return {
            "error": "Gemini API key is missing or not configured. Add GEMINI_API_KEY to backend/.env."
        }

    context_instruction = ""
    if question.context and question.context.strip():
        trimmed = question.context[:12000]
        context_instruction = (
            f"Here is the student's study material for {question.subject or 'the subject'}:\n"
            f'"""\n{trimmed}\n"""\n\n'
            "Ground your answer in this material and format clearly in markdown.\n\n"
        )

    action = (question.action or "").lower()
    action_prompts = {
        "summarize": "Provide a comprehensive, high-yield summary of the uploaded study material.",
        "questions": "Generate 5-7 important exam questions with structured model answers.",
        "revision_notes": "Create quick revision notes with definitions, formulas and exam tips.",
        "explain": f"Explain this topic simply with real-world examples: {question.message}",
    }
    action_prompt = action_prompts.get(action, question.message)

    system = (
        "You are Prepwise, an encouraging and expert AI college study tutor. "
        "Help students understand their syllabus and prepare confidently. Use markdown."
    )
    contents = f"{context_instruction}Student Request:\n{action_prompt}"

    try:
        answer = provider.generate(system=system, contents=contents)
    except LLMError as exc:
        return {"error": f"{exc.message} (status {exc.status_code})"}
    return {"answer": answer}


@app.post("/extract-pdfs")
async def extract_pdfs(
    subject: str = Form(...),
    files: Optional[List[UploadFile]] = File(default=None),
    file: Optional[UploadFile] = File(default=None),
):
    all_files: List[UploadFile] = []
    if files:
        all_files.extend(files)
    if file:
        all_files.append(file)

    if not all_files:
        raise HTTPException(status_code=400, detail="No PDF files provided.")

    results = []
    combined_parts = []
    total_pages = 0

    for upload in all_files:
        filename = upload.filename or "unknown.pdf"
        if not filename.lower().endswith(".pdf"):
            raise HTTPException(
                status_code=400, detail=f"Invalid file '{filename}'. Only PDFs are allowed."
            )
        content = await upload.read()
        if len(content) > settings.MAX_FILE_SIZE_BYTES:
            mb = settings.MAX_FILE_SIZE_BYTES // (1024 * 1024)
            raise HTTPException(
                status_code=400, detail=f"'{filename}' exceeds the {mb} MB limit."
            )
        try:
            pages, is_scanned = extract_pages(content)
        except PDFExtractionError as exc:
            results.append(
                {
                    "filename": filename,
                    "pages": 0,
                    "has_text": False,
                    "char_count": 0,
                    "text": f"Error reading PDF: {exc}",
                }
            )
            await upload.close()
            continue

        await upload.close()
        total_pages += len(pages)
        text = "\n".join(
            f"\n--- Page {p} ---\n{t}" for p, t in pages if t.strip()
        )
        has_text = bool(text.strip())
        display = (
            text if has_text else "No selectable text found. Scanned PDFs require OCR."
        )
        if has_text:
            combined_parts.append(f"=== {filename} ===\n{display}")
        results.append(
            {
                "filename": filename,
                "pages": len(pages),
                "has_text": has_text,
                "char_count": len(display),
                "text": display,
            }
        )

    return {
        "subject": subject,
        "total_files": len(results),
        "total_pages": total_pages,
        "files": results,
        "combined_text": "\n\n".join(combined_parts),
        "message": f"Successfully processed {len(results)} PDF file(s) for {subject}.",
    }