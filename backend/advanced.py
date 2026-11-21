"""Advanced Prepwise features: dashboard, flashcards, mock exams, analytics,
exam calendar and PDF export.

All data is read from and written to the existing SQLite database. AI is used
only to *generate* content (cards/questions); scores and analytics always come
from real saved records. No fake statistics are produced.
"""
import json
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

import preferences as prefs
import rag
from config import settings
from db import get_db
from models import (
    CalendarEvent,
    Conversation,
    Document,
    DocumentChunk,
    Flashcard,
    FlashcardDeck,
    FlashcardReview,
    MockExam,
    MockExamAttempt,
    MockExamQuestion,
    PlanSubject,
    PlanTask,
    QuizAttempt,
    StudyPlan,
    Subject,
    _utcnow,
)
from providers.base import LLMError
from providers.gemini import get_provider

router = APIRouter()

CHOICE_LETTERS = "ABCDEFGH"


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _doc_text(db: Session, document_ids=None, subject=None, limit=6000) -> str:
    stmt = select(DocumentChunk).join(
        Document, DocumentChunk.document_id == Document.id
    )
    if document_ids:
        stmt = stmt.where(DocumentChunk.document_id.in_(document_ids))
    if subject:
        stmt = stmt.where(Document.subject == subject)
    stmt = stmt.order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
    rows = db.execute(stmt).scalars().all()
    parts, total = [], 0
    for row in rows:
        if not row.text:
            continue
        parts.append(row.text)
        total += len(row.text)
        if total >= limit:
            break
    return "\n\n".join(parts)[:limit]


def _parse_json(text: str):
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t[:4].lower() == "json":
            t = t[4:]
    first_sq, first_br = t.find("["), t.find("{")
    starts = [x for x in (first_sq, first_br) if x != -1]
    if not starts:
        return None
    start = min(starts)
    end = max(t.rfind("]"), t.rfind("}"))
    if end <= start:
        return None
    try:
        return json.loads(t[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None


def _ai_json(system: str, contents: str):
    provider = get_provider()
    if not provider.available:
        raise HTTPException(
            status_code=503,
            detail="AI provider is not configured. Set GEMINI_API_KEY in backend/.env.",
        )
    try:
        answer = provider.generate(system=system, contents=contents)
    except LLMError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return _parse_json(answer)


def _active_plan(db: Session) -> Optional[StudyPlan]:
    return (
        db.execute(
            select(StudyPlan).order_by(
                StudyPlan.is_active.desc(), StudyPlan.updated_at.desc()
            )
        )
        .scalars()
        .first()
    )


def _pct(score: float, total: float) -> float:
    return round((score / total * 100) if total else 0.0, 1)


def _classify(total: int, percent: float) -> str:
    if total < 2:
        return "not_enough_data"
    if percent >= 80:
        return "strong"
    if percent >= 60:
        return "improving"
    return "needs_revision"


# ------------------------------------------------------------------
# Dashboard
# ------------------------------------------------------------------

@router.get("/dashboard/summary")
def dashboard_summary(db: Session = Depends(get_db)):
    student_name = prefs.get_preferences(db).get("student_name") or "Student"
    plan = _active_plan(db)
    today = date.today().isoformat()

    tasks = []
    if plan:
        for subj in plan.subjects:
            for t in subj.tasks:
                tasks.append((subj, t))

    total = len(tasks)
    completed = sum(1 for _, t in tasks if t.is_completed)
    progress = round((completed / total * 100)) if total else 0

    # Study minutes actually completed today (planned duration of done tasks).
    today_minutes = 0
    for _, t in tasks:
        if t.is_completed and t.completed_at and t.completed_at.date().isoformat() == today:
            today_minutes += (getattr(t, "planned_minutes", 0) or t.minutes_spent or 0)

    upcoming = []
    if plan:
        for subj in plan.subjects:
            if not subj.exam_date:
                continue
            try:
                exam = datetime.strptime(subj.exam_date, "%Y-%m-%d").date()
            except ValueError:
                continue
            dl = (exam - date.today()).days
            if dl < 0:
                continue
            subj_tasks = subj.tasks
            done = sum(1 for t in subj_tasks if t.is_completed)
            upcoming.append(
                {
                    "subject": subj.subject_name,
                    "exam_date": subj.exam_date,
                    "days_left": dl,
                    "completed": done,
                    "total": len(subj_tasks),
                    "progress": round(done / len(subj_tasks) * 100) if subj_tasks else 0,
                }
            )
    upcoming.sort(key=lambda x: x["exam_date"])

    daily = plan.daily_availability_minutes if plan else 0
    return {
        "student_name": student_name,
        "active_plan_id": plan.id if plan else None,
        "plan_title": plan.title if plan else None,
        "daily_availability_minutes": daily,
        "session_minutes": getattr(plan, "session_minutes", 45) if plan else 0,
        "today_study_minutes": today_minutes,
        "tasks_total": total,
        "tasks_completed": completed,
        "learning_progress": progress,
        "upcoming_exams": upcoming,
        "upcoming_exam_count": len(upcoming),
        "weekly_target_minutes": daily * 7,
    }


@router.get("/dashboard/weekly-progress")
def dashboard_weekly_progress(db: Session = Depends(get_db)):
    plan = _active_plan(db)
    today = date.today()
    monday = today - timedelta(days=today.weekday())

    daily_target = plan.daily_availability_minutes if plan else 0
    # Completed minutes per day, from tasks completed that day.
    per_day = {}
    if plan:
        for subj in plan.subjects:
            for t in subj.tasks:
                if t.is_completed and t.completed_at:
                    key = t.completed_at.date().isoformat()
                    mins = getattr(t, "planned_minutes", 0) or t.minutes_spent or 0
                    per_day[key] = per_day.get(key, 0) + mins

    days = []
    for i in range(7):
        d = monday + timedelta(days=i)
        key = d.isoformat()
        days.append(
            {
                "date": key,
                "day": d.strftime("%a"),
                "study_minutes": per_day.get(key, 0),
                "target_minutes": daily_target,
            }
        )

    return {
        "week_start": monday.isoformat(),
        "days": days,
        "completed_minutes": sum(x["study_minutes"] for x in days),
        "target_minutes": daily_target * 7,
    }


@router.get("/dashboard/recent-activity")
def dashboard_recent_activity(db: Session = Depends(get_db)):
    convs = (
        db.execute(select(Conversation).order_by(Conversation.updated_at.desc()).limit(5))
        .scalars()
        .all()
    )
    docs = (
        db.execute(select(Document).order_by(Document.created_at.desc()).limit(5))
        .scalars()
        .all()
    )
    quizzes = (
        db.execute(select(QuizAttempt).order_by(QuizAttempt.created_at.desc()).limit(5))
        .scalars()
        .all()
    )
    plan = _active_plan(db)
    pending = []
    if plan:
        for subj in plan.subjects:
            for t in subj.tasks:
                if not t.is_completed:
                    pending.append((subj, t))
    pending.sort(key=lambda x: (x[1].due_date or "9999"))
    pending = pending[:5]

    return {
        "conversations": [
            {"id": c.id, "title": c.title, "mode": c.mode,
             "updated_at": c.updated_at.isoformat() if c.updated_at else None}
            for c in convs
        ],
        "documents": [
            {"id": d.id, "filename": d.filename, "subject": d.subject,
             "pages": d.pages}
            for d in docs
        ],
        "quizzes": [
            {"id": q.id, "subject": q.subject, "topic": q.topic,
             "score": q.score, "total": q.total_questions,
             "created_at": q.created_at.isoformat() if q.created_at else None}
            for q in quizzes
        ],
        "tasks": [
            {
                "id": t.id,
                "title": t.task_title,
                "subject": subj.subject_name,
                "due_date": t.due_date,
                "task_type": t.task_type,
                "planned_minutes": getattr(t, "planned_minutes", 0) or 0,
            }
            for subj, t in pending
        ],
    }


# ------------------------------------------------------------------
# Flashcards
# ------------------------------------------------------------------

class FlashcardGenerate(BaseModel):
    subject: str = Field(default="", max_length=200)
    topic: str = Field(default="", max_length=300)
    document_id: Optional[int] = None
    count: int = Field(default=10, ge=3, le=30)


class ManualCard(BaseModel):
    front: str = Field(..., min_length=1)
    back: str = Field(..., min_length=1)


class ManualDeck(BaseModel):
    title: str = Field(default="My Flashcards", max_length=300)
    subject: str = Field(default="", max_length=200)
    topic: str = Field(default="", max_length=300)
    cards: List[ManualCard] = []


class ReviewIn(BaseModel):
    rating: str = Field(default="good", pattern="^(again|hard|good|easy)$")


def _card_out(c: Flashcard) -> dict:
    return {
        "id": c.id,
        "deck_id": c.deck_id,
        "front": c.front,
        "back": c.back,
        "subject": c.subject,
        "topic": c.topic,
        "source_document_id": c.source_document_id,
        "source_page": c.source_page,
        "difficulty": c.difficulty,
        "review_count": c.review_count,
        "correct_count": c.correct_count,
        "next_review_at": c.next_review_at.isoformat() if c.next_review_at else None,
    }


def _deck_out(d: FlashcardDeck, with_cards=True) -> dict:
    now = _utcnow_naive()
    due = sum(1 for c in d.cards if c.next_review_at is None or c.next_review_at <= now)
    out = {
        "id": d.id,
        "title": d.title,
        "subject": d.subject,
        "topic": d.topic,
        "card_count": len(d.cards),
        "due_count": due,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }
    if with_cards:
        out["cards"] = [_card_out(c) for c in d.cards]
    return out


@router.post("/flashcards/generate", status_code=201)
def generate_flashcards(payload: FlashcardGenerate, db: Session = Depends(get_db)):
    context = ""
    if payload.document_id:
        context = _doc_text(db, document_ids=[payload.document_id], limit=4500)
    elif payload.subject:
        context = _doc_text(db, subject=payload.subject, limit=4500)
    else:
        try:
            context = rag.format_context(
                rag.retrieve(db, payload.topic or "study material", top_k=5)
            )
        except LLMError:
            context = ""

    if not context.strip() and payload.document_id:
        raise HTTPException(
            status_code=400,
            detail="The selected document has no extractable text to build cards from.",
        )

    system = (
        "You are an expert tutor creating flashcards. Produce a JSON array of "
        "objects with exactly the keys 'front' (question/prompt) and 'back' "
        "(clear answer). Base the cards on the provided material and topic. "
        "Do not invent page numbers. Output ONLY the JSON array."
    )
    material = (
        f'Material:\n"""\n{context[:4000]}\n"""\n\n' if context.strip() else ""
    )
    target = payload.topic or payload.subject or "the selected study material"
    contents = (
        f"{material}Topic: {target}\nCreate {payload.count} distinct flashcards now."
    )

    data = _ai_json(system, contents)
    if not isinstance(data, list) or not data:
        raise HTTPException(
            status_code=502,
            detail="Flashcard generation failed: the AI did not return usable cards. Please try again.",
        )

    deck = FlashcardDeck(
        title=f"{target} — Flashcards"[:300],
        subject=payload.subject or "",
        topic=payload.topic or "",
        source_document_id=payload.document_id,
    )
    db.add(deck)
    db.commit()
    db.refresh(deck)

    created = 0
    for item in data[: payload.count]:
        if not isinstance(item, dict):
            continue
        front = str(item.get("front") or item.get("question") or "").strip()
        back = str(item.get("back") or item.get("answer") or "").strip()
        if not front or not back:
            continue
        db.add(
            Flashcard(
                deck_id=deck.id,
                front=front,
                back=back,
                subject=payload.subject or "",
                topic=payload.topic or "",
                source_document_id=payload.document_id,
                difficulty="new",
                next_review_at=None,
            )
        )
        created += 1
    db.commit()
    db.refresh(deck)

    if created == 0:
        db.delete(deck)
        db.commit()
        raise HTTPException(status_code=502, detail="No usable flashcards were produced.")

    return _deck_out(deck)


@router.post("/flashcards", status_code=201)
def create_manual_deck(payload: ManualDeck, db: Session = Depends(get_db)):
    if not payload.cards:
        raise HTTPException(status_code=400, detail="Add at least one card.")
    deck = FlashcardDeck(
        title=payload.title or "My Flashcards",
        subject=payload.subject,
        topic=payload.topic,
    )
    db.add(deck)
    db.commit()
    db.refresh(deck)
    for card in payload.cards:
        db.add(
            Flashcard(
                deck_id=deck.id,
                front=card.front.strip(),
                back=card.back.strip(),
                subject=payload.subject,
                topic=payload.topic,
                difficulty="new",
            )
        )
    db.commit()
    db.refresh(deck)
    return _deck_out(deck)


@router.get("/flashcards/decks")
def list_decks(db: Session = Depends(get_db)):
    rows = (
        db.execute(select(FlashcardDeck).order_by(FlashcardDeck.updated_at.desc()))
        .scalars()
        .all()
    )
    return [_deck_out(d, with_cards=False) for d in rows]


@router.get("/flashcards/decks/{deck_id}")
def get_deck(deck_id: int, db: Session = Depends(get_db)):
    deck = db.get(FlashcardDeck, deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="Flashcard deck not found.")
    return _deck_out(deck)


@router.delete("/flashcards/decks/{deck_id}", status_code=204)
def delete_deck(deck_id: int, db: Session = Depends(get_db)):
    deck = db.get(FlashcardDeck, deck_id)
    if not deck:
        raise HTTPException(status_code=404, detail="Flashcard deck not found.")
    db.delete(deck)
    db.commit()
    return None


@router.post("/flashcards/{card_id}/review")
def review_card(card_id: int, payload: ReviewIn, db: Session = Depends(get_db)):
    card = db.get(Flashcard, card_id)
    if not card:
        raise HTTPException(status_code=404, detail="Flashcard not found.")

    intervals = {
        "again": timedelta(minutes=10),
        "hard": timedelta(days=1),
        "good": timedelta(days=3),
        "easy": timedelta(days=7),
    }
    base = intervals[payload.rating]
    # Grow the interval for consistently correct cards.
    if payload.rating in ("good", "easy") and card.correct_count > 0:
        factor = min(3.0, 1.0 + 0.5 * card.correct_count)
        base = base * factor
    next_at = _utcnow_naive() + base

    card.review_count += 1
    if payload.rating in ("good", "easy"):
        card.correct_count += 1
    card.difficulty = payload.rating
    card.next_review_at = next_at

    db.add(
        FlashcardReview(
            card_id=card.id,
            rating=payload.rating,
            next_review_at=next_at,
        )
    )
    db.commit()
    db.refresh(card)
    return _card_out(card)


# ------------------------------------------------------------------
# Mock Exams
# ------------------------------------------------------------------

class MockExamGenerate(BaseModel):
    subject: str = Field(default="", max_length=200)
    topics: str = Field(default="", max_length=500)
    document_ids: List[int] = []
    difficulty: str = Field(default="medium", pattern="^(easy|medium|hard)$")
    num_questions: int = Field(default=10, ge=3, le=30)
    duration_minutes: int = Field(default=30, ge=5, le=180)


class MockStartIn(BaseModel):
    pass


class MockAnswerIn(BaseModel):
    question_id: int
    user_answer: str = ""


class MockSubmitIn(BaseModel):
    attempt_id: int
    answers: List[MockAnswerIn] = []


def _normalize_mock_question(item: dict, idx: int) -> Optional[dict]:
    if not isinstance(item, dict):
        return None
    qtext = str(item.get("question") or item.get("question_text") or "").strip()
    if not qtext:
        return None
    qtype = str(item.get("type") or item.get("question_type") or "single").strip().lower()
    if qtype not in ("single", "multiple", "truefalse"):
        qtype = "single"
    options = item.get("options")
    if qtype == "truefalse":
        options = ["True", "False"]
    if not isinstance(options, list):
        return None
    options = [str(o).strip() for o in options if str(o).strip()]
    if len(options) < 2:
        return None
    correct = item.get("correct_answer", item.get("correct", item.get("answer")))
    if correct is None:
        return None
    if qtype == "multiple":
        if isinstance(correct, str):
            correct_list = [c.strip().upper() for c in correct.replace(",", " ").split() if c.strip()]
        elif isinstance(correct, list):
            correct_list = [str(c).strip().upper() for c in correct]
        else:
            correct_list = []
        correct_answer = json.dumps(correct_list)
    else:
        correct_answer = str(correct).strip()
    return {
        "question_text": qtext,
        "question_type": qtype,
        "options": json.dumps(options),
        "correct_answer": correct_answer,
        "explanation": str(item.get("explanation") or "").strip(),
        "topic": str(item.get("topic") or "").strip(),
        "order_index": idx,
        "marks": int(item.get("marks") or 1),
    }


@router.post("/mock-exams/generate", status_code=201)
def generate_mock_exam(payload: MockExamGenerate, db: Session = Depends(get_db)):
    context = ""
    if payload.document_ids:
        context = _doc_text(db, document_ids=payload.document_ids, limit=6000)
    elif payload.subject:
        context = _doc_text(db, subject=payload.subject, limit=6000)
    if not context.strip():
        try:
            context = rag.format_context(
                rag.retrieve(
                    db, f"{payload.subject} {payload.topics}".strip() or "study material",
                    top_k=6,
                )
            )
        except LLMError:
            context = ""

    system = (
        "You are an exam setter. Create a JSON array of exam questions. Each object "
        "must have: question, type ('single'|'multiple'|'truefalse'), options (array "
        "of strings), correct (a single letter for single/truefalse, or an array of "
        "letters for multiple), explanation, topic, marks (1). Use 4 options for "
        "MCQs. Base questions on the provided material. Output ONLY the JSON array."
    )
    material = f'Material:\n"""\n{context[:5000]}\n"""\n\n' if context.strip() else ""
    contents = (
        f"{material}Subject: {payload.subject or 'General'}\n"
        f"Topics: {payload.topics or 'as covered by the material'}\n"
        f"Difficulty: {payload.difficulty}\n"
        f"Number of questions: {payload.num_questions}\n"
        "Generate the exam now."
    )

    data = _ai_json(system, contents)
    if not isinstance(data, list) or not data:
        raise HTTPException(
            status_code=502,
            detail="Mock exam generation failed: the AI did not return usable questions. Please try again.",
        )

    exam = MockExam(
        subject=payload.subject or "General",
        topics=payload.topics or "",
        difficulty=payload.difficulty,
        total_questions=0,
        duration_minutes=payload.duration_minutes,
        document_ids=json.dumps(payload.document_ids),
    )
    db.add(exam)
    db.commit()
    db.refresh(exam)

    created = 0
    for idx, item in enumerate(data[: payload.num_questions]):
        norm = _normalize_mock_question(item, idx)
        if not norm:
            continue
        db.add(MockExamQuestion(exam_id=exam.id, **norm))
        created += 1
    exam.total_questions = created
    db.commit()
    db.refresh(exam)

    if created == 0:
        db.delete(exam)
        db.commit()
        raise HTTPException(status_code=502, detail="No usable exam questions were produced.")

    return _mock_exam_out(exam, include_answers=False)


def _mock_question_out(q: MockExamQuestion, include_answers=False) -> dict:
    out = {
        "id": q.id,
        "question_text": q.question_text,
        "question_type": q.question_type,
        "options": json.loads(q.options or "[]"),
        "topic": q.topic,
        "marks": q.marks,
        "order_index": q.order_index,
    }
    if include_answers:
        out["correct_answer"] = q.correct_answer
        out["explanation"] = q.explanation
    return out


def _mock_exam_out(exam: MockExam, include_answers=False) -> dict:
    return {
        "id": exam.id,
        "subject": exam.subject,
        "topics": exam.topics,
        "difficulty": exam.difficulty,
        "total_questions": exam.total_questions,
        "duration_minutes": exam.duration_minutes,
        "created_at": exam.created_at.isoformat() if exam.created_at else None,
        "questions": [_mock_question_out(q, include_answers) for q in exam.questions],
    }


@router.get("/mock-exams")
def list_mock_exams(db: Session = Depends(get_db)):
    rows = (
        db.execute(select(MockExam).order_by(MockExam.created_at.desc()))
        .scalars()
        .all()
    )
    out = []
    for e in rows:
        submitted = [a for a in e.attempts if a.status == "submitted"]
        out.append(
            {
                "id": e.id,
                "subject": e.subject,
                "topics": e.topics,
                "difficulty": e.difficulty,
                "total_questions": e.total_questions,
                "duration_minutes": e.duration_minutes,
                "created_at": e.created_at.isoformat() if e.created_at else None,
                "attempt_count": len(e.attempts),
                "best_percentage": max((a.percentage for a in submitted), default=None),
            }
        )
    return out


@router.get("/mock-exams/attempts")
def list_mock_attempts(db: Session = Depends(get_db)):
    rows = (
        db.execute(
            select(MockExamAttempt)
            .where(MockExamAttempt.status == "submitted")
            .order_by(MockExamAttempt.submitted_at.desc())
        )
        .scalars()
        .all()
    )
    out = []
    for a in rows:
        exam = a.exam
        out.append(
            {
                "id": a.id,
                "exam_id": a.exam_id,
                "subject": exam.subject if exam else "",
                "difficulty": exam.difficulty if exam else "",
                "score": a.score,
                "total_marks": a.total_marks,
                "percentage": a.percentage,
                "submitted_at": a.submitted_at.isoformat() if a.submitted_at else None,
            }
        )
    return out


@router.get("/mock-exams/attempts/{attempt_id}")
def get_mock_attempt(attempt_id: int, db: Session = Depends(get_db)):
    attempt = db.get(MockExamAttempt, attempt_id)
    if not attempt:
        raise HTTPException(status_code=404, detail="Attempt not found.")
    exam = attempt.exam
    answers = {}
    try:
        answers = json.loads(attempt.answers or "{}")
    except (json.JSONDecodeError, ValueError):
        answers = {}
    questions = []
    for q in exam.questions:
        ua = answers.get(str(q.id), "")
        questions.append(
            {
                **_mock_question_out(q, include_answers=True),
                "user_answer": ua,
                "is_correct": _grade_mock(q, ua),
            }
        )
    return {
        "id": attempt.id,
        "exam_id": attempt.exam_id,
        "subject": exam.subject,
        "status": attempt.status,
        "score": attempt.score,
        "total_marks": attempt.total_marks,
        "percentage": attempt.percentage,
        "started_at": attempt.started_at.isoformat() if attempt.started_at else None,
        "submitted_at": attempt.submitted_at.isoformat() if attempt.submitted_at else None,
        "topic_breakdown": json.loads(attempt.topic_breakdown or "[]"),
        "questions": questions,
    }


@router.get("/mock-exams/{exam_id}")
def get_mock_exam(exam_id: int, db: Session = Depends(get_db)):
    exam = db.get(MockExam, exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Mock exam not found.")
    return _mock_exam_out(exam, include_answers=False)


@router.post("/mock-exams/{exam_id}/start")
def start_mock_exam(exam_id: int, db: Session = Depends(get_db)):
    exam = db.get(MockExam, exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Mock exam not found.")
    now = _utcnow_naive()
    # Reuse an in-progress attempt so a refresh does not reset the timer.
    existing = (
        db.execute(
            select(MockExamAttempt)
            .where(
                MockExamAttempt.exam_id == exam_id,
                MockExamAttempt.status == "in_progress",
            )
            .order_by(MockExamAttempt.started_at.desc())
        )
        .scalars()
        .first()
    )
    if existing and existing.ends_at and existing.ends_at > now:
        attempt = existing
    else:
        attempt = MockExamAttempt(
            exam_id=exam_id,
            status="in_progress",
            started_at=now,
            ends_at=now + timedelta(minutes=exam.duration_minutes),
            answers="{}",
        )
        db.add(attempt)
        db.commit()
        db.refresh(attempt)

    return {
        "attempt_id": attempt.id,
        "exam_id": exam.id,
        "subject": exam.subject,
        "duration_minutes": exam.duration_minutes,
        "started_at": attempt.started_at.isoformat(),
        "ends_at": attempt.ends_at.isoformat() if attempt.ends_at else None,
        "server_time": now.isoformat(),
        "questions": [_mock_question_out(q, include_answers=False) for q in exam.questions],
    }


def _grade_mock(q: MockExamQuestion, user_answer: str) -> bool:
    if not user_answer:
        return False
    options = json.loads(q.options or "[]")
    correct_raw = q.correct_answer
    if q.question_type == "multiple":
        try:
            correct_set = set(x.upper() for x in json.loads(correct_raw))
        except (json.JSONDecodeError, ValueError):
            correct_set = set()
        try:
            user_set = set(x.upper() for x in json.loads(user_answer))
        except (json.JSONDecodeError, ValueError):
            user_set = set(
                c.strip().upper()
                for c in str(user_answer).replace(",", " ").split()
                if c.strip()
            )
        return bool(correct_set) and correct_set == user_set

    # single / truefalse
    ci = _choice_index(correct_raw, options)
    ui = _choice_index(user_answer, options)
    if ci != -1 and ui != -1:
        return ci == ui
    return str(correct_raw).strip().lower() == str(user_answer).strip().lower()


def _choice_index(value: str, options: List[str]) -> int:
    v = str(value or "").strip()
    if not v:
        return -1
    if len(v) == 1 and v.upper() in CHOICE_LETTERS:
        idx = ord(v.upper()) - 65
        return idx if idx < len(options) else -1
    if len(v) >= 2 and v[0].upper() in CHOICE_LETTERS and v[1] in ".):- ":
        idx = ord(v[0].upper()) - 65
        if idx < len(options):
            return idx
    for i, o in enumerate(options):
        if str(o).strip().lower() == v.lower():
            return i
    return -1


@router.post("/mock-exams/{exam_id}/submit")
def submit_mock_exam(exam_id: int, payload: MockSubmitIn, db: Session = Depends(get_db)):
    exam = db.get(MockExam, exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Mock exam not found.")
    attempt = db.get(MockExamAttempt, payload.attempt_id)
    if not attempt or attempt.exam_id != exam_id:
        raise HTTPException(status_code=404, detail="Attempt not found for this exam.")
    if attempt.status == "submitted":
        raise HTTPException(status_code=409, detail="This attempt was already submitted.")

    answers = {str(a.question_id): a.user_answer for a in payload.answers}
    score = 0
    total_marks = 0
    topic_stats = {}

    for q in exam.questions:
        total_marks += q.marks
        ua = answers.get(str(q.id), "")
        correct = _grade_mock(q, ua)
        if correct:
            score += q.marks
        topic = q.topic or "General"
        bucket = topic_stats.setdefault(topic, {"topic": topic, "correct": 0, "total": 0})
        bucket["total"] += 1
        if correct:
            bucket["correct"] += 1

    breakdown = list(topic_stats.values())
    for b in breakdown:
        b["percentage"] = _pct(b["correct"], b["total"])

    attempt.status = "submitted"
    attempt.submitted_at = _utcnow_naive()
    attempt.answers = json.dumps(answers)
    attempt.score = score
    attempt.total_marks = total_marks
    attempt.percentage = round(_pct(score, total_marks))
    attempt.topic_breakdown = json.dumps(breakdown)
    db.commit()
    db.refresh(attempt)

    recommended = [
        b["topic"] for b in breakdown if b["percentage"] < 60
    ]

    questions = []
    for q in exam.questions:
        ua = answers.get(str(q.id), "")
        questions.append(
            {
                **_mock_question_out(q, include_answers=True),
                "user_answer": ua,
                "is_correct": _grade_mock(q, ua),
            }
        )

    return {
        "attempt_id": attempt.id,
        "exam_id": exam.id,
        "subject": exam.subject,
        "score": score,
        "total_marks": total_marks,
        "percentage": attempt.percentage,
        "topic_breakdown": breakdown,
        "recommended_revision": recommended,
        "questions": questions,
    }


# ------------------------------------------------------------------
# Analytics & Weak Topics
# ------------------------------------------------------------------

def _range_cutoff(range_key: str):
    if range_key in ("7", "30", "90"):
        return _utcnow_naive() - timedelta(days=int(range_key))
    return None


def _all_quiz_rows(db: Session):
    return db.execute(select(QuizAttempt)).scalars().all()


def _all_mock_attempts(db: Session):
    return (
        db.execute(select(MockExamAttempt).where(MockExamAttempt.status == "submitted"))
        .scalars()
        .all()
    )


def _compute_topics(db: Session):
    """Aggregate per-topic accuracy from real quiz + mock exam answers."""
    stats = {}

    def add(subject, topic, correct, total):
        topic = topic or "General"
        subject = subject or "General"
        key = (subject, topic)
        b = stats.setdefault(key, {"subject": subject, "topic": topic, "correct": 0, "total": 0})
        b["correct"] += correct
        b["total"] += total

    for q in _all_quiz_rows(db):
        for qq in q.questions:
            if not qq.user_answer:
                continue
            add(q.subject, q.topic, 1 if qq.is_correct else 0, 1)

    for a in _all_mock_attempts(db):
        try:
            breakdown = json.loads(a.topic_breakdown or "[]")
        except (json.JSONDecodeError, ValueError):
            breakdown = []
        subject = a.exam.subject if a.exam else "General"
        for b in breakdown:
            add(subject, b.get("topic", "General"), b.get("correct", 0), b.get("total", 0))

    out = []
    for (subject, topic), b in stats.items():
        percent = _pct(b["correct"], b["total"])
        out.append(
            {
                "subject": subject,
                "topic": topic,
                "correct": b["correct"],
                "total": b["total"],
                "attempts": b["total"],
                "percent": percent,
                "classification": _classify(b["total"], percent),
            }
        )
    out.sort(key=lambda x: x["percent"])
    return out


@router.get("/analytics/overview")
def analytics_overview(range: str = "all", db: Session = Depends(get_db)):
    cutoff = _range_cutoff(range)
    quizzes = [
        q for q in _all_quiz_rows(db)
        if cutoff is None or (q.created_at and q.created_at >= cutoff)
    ]
    mocks = [
        a for a in _all_mock_attempts(db)
        if cutoff is None or (a.submitted_at and a.submitted_at >= cutoff)
    ]

    quiz_pcts = [_pct(q.score, q.total_questions) for q in quizzes if q.total_questions]
    mock_pcts = [float(a.percentage) for a in mocks]
    all_pcts = quiz_pcts + mock_pcts

    plan = _active_plan(db)
    tasks_total = 0
    tasks_completed = 0
    study_minutes = 0
    if plan:
        for subj in plan.subjects:
            for t in subj.tasks:
                tasks_total += 1
                if t.is_completed:
                    tasks_completed += 1
                    if cutoff is None or (t.completed_at and t.completed_at >= cutoff):
                        study_minutes += getattr(t, "planned_minutes", 0) or t.minutes_spent or 0

    return {
        "range": range,
        "total_quizzes": len(quizzes),
        "total_mock_exams": len(mocks),
        "average_score": round(sum(all_pcts) / len(all_pcts), 1) if all_pcts else 0.0,
        "highest_score": round(max(all_pcts), 1) if all_pcts else 0.0,
        "total_study_minutes": study_minutes,
        "tasks_completed": tasks_completed,
        "tasks_total": tasks_total,
    }


@router.get("/analytics/subjects")
def analytics_subjects(db: Session = Depends(get_db)):
    plan = _active_plan(db)
    subject_map = {}
    if plan:
        for subj in plan.subjects:
            done = sum(1 for t in subj.tasks if t.is_completed)
            study_minutes = sum(
                (getattr(t, "planned_minutes", 0) or t.minutes_spent or 0)
                for t in subj.tasks if t.is_completed
            )
            subject_map[subj.subject_name] = {
                "subject": subj.subject_name,
                "quiz_scores": [],
                "mock_scores": [],
                "study_minutes": study_minutes,
                "tasks_completed": done,
                "tasks_total": len(subj.tasks),
            }

    def bucket(name):
        return subject_map.setdefault(
            name,
            {"subject": name, "quiz_scores": [], "mock_scores": [],
             "study_minutes": 0, "tasks_completed": 0, "tasks_total": 0},
        )

    for q in _all_quiz_rows(db):
        if q.total_questions:
            bucket(q.subject or "General")["quiz_scores"].append(
                _pct(q.score, q.total_questions)
            )
    for a in _all_mock_attempts(db):
        subject = a.exam.subject if a.exam else "General"
        bucket(subject or "General")["mock_scores"].append(float(a.percentage))

    out = []
    for s in subject_map.values():
        qavg = round(sum(s["quiz_scores"]) / len(s["quiz_scores"]), 1) if s["quiz_scores"] else None
        mavg = round(sum(s["mock_scores"]) / len(s["mock_scores"]), 1) if s["mock_scores"] else None
        out.append(
            {
                "subject": s["subject"],
                "average_quiz_score": qavg,
                "average_mock_score": mavg,
                "study_minutes": s["study_minutes"],
                "tasks_completed": s["tasks_completed"],
                "tasks_total": s["tasks_total"],
                "quiz_attempts": len(s["quiz_scores"]),
                "mock_attempts": len(s["mock_scores"]),
            }
        )
    out.sort(key=lambda x: x["subject"])
    return out


@router.get("/analytics/topics")
def analytics_topics(db: Session = Depends(get_db)):
    return _compute_topics(db)


@router.get("/analytics/weak-topics")
def analytics_weak_topics(db: Session = Depends(get_db)):
    topics = _compute_topics(db)
    out = []
    for t in topics:
        if t["classification"] in ("needs_revision", "improving"):
            reason = (
                f"Scored {t['percent']}% across {t['total']} question(s)."
                if t["classification"] == "needs_revision"
                else f"Improving at {t['percent']}% across {t['total']} question(s)."
            )
            out.append(
                {
                    **t,
                    "reason": reason,
                    "recommended_action": (
                        "Review the material and practise this topic, then retake a quiz."
                        if t["classification"] == "needs_revision"
                        else "Keep practising to push this topic into strong."
                    ),
                }
            )
    return out


@router.get("/analytics/trends")
def analytics_trends(db: Session = Depends(get_db)):
    # Weekly study minutes from completed tasks.
    plan = _active_plan(db)
    today = date.today()
    start = today - timedelta(days=6)
    per_day = {}
    if plan:
        for subj in plan.subjects:
            for t in subj.tasks:
                if t.is_completed and t.completed_at:
                    key = t.completed_at.date().isoformat()
                    if key >= start.isoformat():
                        per_day[key] = per_day.get(key, 0) + (
                            getattr(t, "planned_minutes", 0) or t.minutes_spent or 0
                        )

    weekly = []
    for i in range(7):
        d = start + timedelta(days=i)
        weekly.append({"date": d.isoformat(), "day": d.strftime("%a"),
                       "study_minutes": per_day.get(d.isoformat(), 0)})

    series = []
    for q in _all_quiz_rows(db):
        if q.total_questions and q.created_at:
            series.append({"date": q.created_at.date().isoformat(),
                           "score": _pct(q.score, q.total_questions), "source": "quiz",
                           "subject": q.subject})
    for a in _all_mock_attempts(db):
        if a.submitted_at:
            series.append({"date": a.submitted_at.date().isoformat(),
                           "score": float(a.percentage), "source": "mock",
                           "subject": a.exam.subject if a.exam else ""})
    series.sort(key=lambda x: x["date"])

    return {"weekly_study": weekly, "score_series": series}


# ------------------------------------------------------------------
# Exam Calendar
# ------------------------------------------------------------------

class CalendarEventIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    event_type: str = Field(default="study", pattern="^(exam|study|assignment|quiz|revision)$")
    date: str = Field(..., min_length=8, max_length=20)
    start_time: str = Field(default="", max_length=10)
    end_time: str = Field(default="", max_length=10)
    subject: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=2000)


class CalendarEventUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=300)
    event_type: Optional[str] = Field(default=None, pattern="^(exam|study|assignment|quiz|revision)$")
    date: Optional[str] = Field(default=None, max_length=20)
    start_time: Optional[str] = Field(default=None, max_length=10)
    end_time: Optional[str] = Field(default=None, max_length=10)
    subject: Optional[str] = Field(default=None, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=2000)


@router.get("/calendar/events")
def list_calendar_events(db: Session = Depends(get_db)):
    events = []

    # Exams derived from the plan (never duplicated in calendar_events).
    plan = _active_plan(db)
    if plan:
        for subj in plan.subjects:
            if not subj.exam_date:
                continue
            events.append(
                {
                    "id": f"exam-{subj.id}",
                    "source": "exam",
                    "title": f"{subj.subject_name} exam",
                    "event_type": "exam",
                    "date": subj.exam_date,
                    "start_time": "",
                    "end_time": "",
                    "subject": subj.subject_name,
                    "notes": "",
                }
            )

    rows = db.execute(select(CalendarEvent).order_by(CalendarEvent.date.asc())).scalars().all()
    for r in rows:
        events.append(
            {
                "id": r.id,
                "source": "event",
                "title": r.title,
                "event_type": r.event_type,
                "date": r.date,
                "start_time": r.start_time,
                "end_time": r.end_time,
                "subject": r.subject,
                "notes": r.notes,
            }
        )
    events.sort(key=lambda x: (x["date"] or "", x["start_time"] or ""))
    return events


@router.post("/calendar/events", status_code=201)
def create_calendar_event(payload: CalendarEventIn, db: Session = Depends(get_db)):
    ev = CalendarEvent(
        title=payload.title.strip(),
        event_type=payload.event_type,
        date=payload.date.strip(),
        start_time=payload.start_time,
        end_time=payload.end_time,
        subject=payload.subject,
        notes=payload.notes,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return {
        "id": ev.id, "source": "event", "title": ev.title, "event_type": ev.event_type,
        "date": ev.date, "start_time": ev.start_time, "end_time": ev.end_time,
        "subject": ev.subject, "notes": ev.notes,
    }


@router.patch("/calendar/events/{event_id}")
def update_calendar_event(event_id: int, payload: CalendarEventUpdate, db: Session = Depends(get_db)):
    ev = db.get(CalendarEvent, event_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Calendar event not found.")
    for field in ("title", "event_type", "date", "start_time", "end_time", "subject", "notes"):
        val = getattr(payload, field)
        if val is not None:
            setattr(ev, field, val)
    db.commit()
    db.refresh(ev)
    return {
        "id": ev.id, "source": "event", "title": ev.title, "event_type": ev.event_type,
        "date": ev.date, "start_time": ev.start_time, "end_time": ev.end_time,
        "subject": ev.subject, "notes": ev.notes,
    }


@router.delete("/calendar/events/{event_id}", status_code=204)
def delete_calendar_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.get(CalendarEvent, event_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Calendar event not found.")
    db.delete(ev)
    db.commit()
    return None


# ------------------------------------------------------------------
# PDF Export
# ------------------------------------------------------------------

class ExportIn(BaseModel):
    type: str = Field(..., pattern="^(summary|flashcards|quiz|mock|performance|timetable)$")
    id: Optional[int] = None
    range: str = "all"


def _pdf_bytes(title: str, blocks: List[tuple]) -> bytes:
    """Build a paginated PDF from (text, size, bold, space_after) blocks."""
    import fitz

    width, height, margin = 595, 842, 48
    doc = fitz.open()
    page = doc.new_page(width=width, height=height)
    y = margin

    def new_page():
        nonlocal page, y
        page = doc.new_page(width=width, height=height)
        y = margin

    # Branding header + title
    page.insert_text((margin, y + 6), "prepwise.", fontname="hebo", fontsize=16,
                     color=(0.22, 0.42, 0.98))
    y += 30
    page.insert_text((margin, y), title, fontname="hebo", fontsize=20,
                     color=(0.06, 0.09, 0.16))
    y += 14
    page.insert_text((margin, y), f"Generated {date.today().isoformat()}",
                     fontname="helv", fontsize=9, color=(0.45, 0.5, 0.6))
    y += 24

    maxw = width - 2 * margin
    for text, size, bold, space in blocks:
        font = "hebo" if bold else "helv"
        text = "" if text is None else str(text)
        words = text.split(" ")
        line = ""
        for w in words:
            trial = (line + " " + w).strip()
            if fitz.get_text_length(trial, fontname=font, fontsize=size) <= maxw:
                line = trial
            else:
                if line:
                    if y > height - margin - size:
                        new_page()
                    page.insert_text((margin, y), line, fontname=font, fontsize=size,
                                     color=(0.08, 0.11, 0.18))
                    y += size + 3
                line = w
        if line:
            if y > height - margin - size:
                new_page()
            page.insert_text((margin, y), line, fontname=font, fontsize=size,
                             color=(0.08, 0.11, 0.18))
            y += size + 3
        y += space

    for i, p in enumerate(doc):
        p.insert_text((width - margin - 40, height - 22), f"Page {i + 1}",
                      fontname="helv", fontsize=8, color=(0.55, 0.6, 0.7))

    data = doc.tobytes()
    doc.close()
    return data


def _blocks_from_timetable(db: Session) -> tuple:
    plan = _active_plan(db)
    if not plan:
        raise HTTPException(status_code=400, detail="No active study plan to export.")
    blocks = [
        ("Study Timetable", 16, True, 6),
        (plan.title, 12, True, 4),
        (f"Daily availability: {plan.daily_availability_minutes} minutes · "
         f"Session: {getattr(plan,'session_minutes',45)} min · "
         f"Break: {getattr(plan,'break_minutes',10)} min", 10, False, 14),
    ]
    for subj in plan.subjects:
        blocks.append((f"{subj.subject_name} — exam {subj.exam_date}", 12, True, 4))
        for t in subj.tasks:
            status = "done" if t.is_completed else "pending"
            blocks.append(
                (f"  • {t.due_date} · {t.task_title} [{t.task_type}] "
                 f"({getattr(t,'planned_minutes',0) or 0} min) — {status}", 10, False, 2)
            )
        blocks.append(("", 8, False, 8))
    return ("Study Timetable", blocks)


def _blocks_flashcards(db: Session, deck_id: Optional[int]) -> tuple:
    deck = db.get(FlashcardDeck, deck_id) if deck_id else (
        db.execute(select(FlashcardDeck).order_by(FlashcardDeck.updated_at.desc()))
        .scalars().first()
    )
    if not deck:
        raise HTTPException(status_code=404, detail="Flashcard deck not found.")
    blocks = [
        (deck.title, 16, True, 4),
        (f"Subject: {deck.subject or '—'} · Topic: {deck.topic or '—'} · "
         f"{len(deck.cards)} cards", 10, False, 14),
    ]
    for i, c in enumerate(deck.cards, 1):
        blocks.append((f"{i}. {c.front}", 11, True, 3))
        blocks.append((f"Answer: {c.back}", 10, False, 10))
    return (deck.title, blocks)


def _blocks_quiz(db: Session, attempt_id: Optional[int]) -> tuple:
    attempt = db.get(QuizAttempt, attempt_id) if attempt_id else (
        db.execute(select(QuizAttempt).order_by(QuizAttempt.created_at.desc()))
        .scalars().first()
    )
    if not attempt:
        raise HTTPException(status_code=404, detail="Quiz attempt not found.")
    pct = _pct(attempt.score, attempt.total_questions)
    blocks = [
        ("Practice Quiz Results", 16, True, 4),
        (f"{attempt.subject} · {attempt.topic} · Score {attempt.score}/"
         f"{attempt.total_questions} ({pct}%)", 11, False, 14),
    ]
    for i, q in enumerate(attempt.questions, 1):
        blocks.append((f"Q{i}. {q.question_text}", 11, True, 3))
        opts = json.loads(q.options or "[]")
        for j, o in enumerate(opts):
            blocks.append((f"   {CHOICE_LETTERS[j]}. {o}", 10, False, 1))
        blocks.append(
            (f"Your answer: {q.user_answer or '—'} · Correct: {q.correct_answer} · "
             f"{'Correct' if q.is_correct else 'Incorrect'}", 10, False, 2)
        )
        if q.explanation:
            blocks.append((f"Explanation: {q.explanation}", 10, False, 8))
    return ("Practice Quiz Results", blocks)


def _blocks_mock(db: Session, attempt_id: Optional[int]) -> tuple:
    attempt = db.get(MockExamAttempt, attempt_id) if attempt_id else (
        db.execute(
            select(MockExamAttempt).where(MockExamAttempt.status == "submitted")
            .order_by(MockExamAttempt.submitted_at.desc())
        ).scalars().first()
    )
    if not attempt:
        raise HTTPException(status_code=404, detail="Mock exam attempt not found.")
    exam = attempt.exam
    blocks = [
        ("Mock Exam Results", 16, True, 4),
        (f"{exam.subject} · {attempt.score}/{attempt.total_marks} "
         f"({attempt.percentage}%)", 11, False, 12),
    ]
    try:
        answers = json.loads(attempt.answers or "{}")
    except (json.JSONDecodeError, ValueError):
        answers = {}
    for i, q in enumerate(exam.questions, 1):
        blocks.append((f"Q{i}. {q.question_text}", 11, True, 3))
        opts = json.loads(q.options or "[]")
        for j, o in enumerate(opts):
            blocks.append((f"   {CHOICE_LETTERS[j]}. {o}", 10, False, 1))
        ua = answers.get(str(q.id), "")
        blocks.append((f"Your answer: {ua or '—'} · Correct: {q.correct_answer}", 10, False, 2))
        if q.explanation:
            blocks.append((f"Explanation: {q.explanation}", 10, False, 8))
    return ("Mock Exam Results", blocks)


def _blocks_performance(db: Session, range_key: str) -> tuple:
    overview = analytics_overview(range=range_key, db=db)
    subjects = analytics_subjects(db=db)
    weak = analytics_weak_topics(db=db)
    blocks = [
        ("Performance Report", 16, True, 4),
        (f"Range: {range_key} · Quizzes: {overview['total_quizzes']} · "
         f"Mock exams: {overview['total_mock_exams']} · Average: "
         f"{overview['average_score']}% · Highest: {overview['highest_score']}%", 11, False, 4),
        (f"Tasks completed: {overview['tasks_completed']}/{overview['tasks_total']} · "
         f"Study time: {overview['total_study_minutes']} minutes", 11, False, 14),
        ("Subject performance", 13, True, 4),
    ]
    for s in subjects:
        blocks.append(
            (f"  • {s['subject']}: quiz {s['average_quiz_score'] if s['average_quiz_score'] is not None else '—'}%, "
             f"mock {s['average_mock_score'] if s['average_mock_score'] is not None else '—'}%, "
             f"study {s['study_minutes']} min", 10, False, 2)
        )
    blocks.append(("", 8, False, 10))
    blocks.append(("Weak topics", 13, True, 4))
    if weak:
        for w in weak:
            blocks.append(
                (f"  • {w['topic']} ({w['subject']}): {w['percent']}% — {w['reason']}", 10, False, 2)
            )
    else:
        blocks.append(("  No weak topics recorded yet.", 10, False, 2))
    return ("Performance Report", blocks)


def _blocks_summary(db: Session, document_id: Optional[int]) -> tuple:
    doc = db.get(Document, document_id) if document_id else (
        db.execute(select(Document).order_by(Document.created_at.desc())).scalars().first()
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    text = _doc_text(db, document_ids=[doc.id], limit=6000)
    blocks = [
        ("Study Notes", 16, True, 4),
        (f"{doc.filename} · {doc.pages} pages · subject {doc.subject}", 11, False, 14),
    ]
    for para in text.split("\n"):
        if para.strip():
            blocks.append((para.strip(), 10, False, 4))
    return ("Study Notes", blocks)


@router.post("/export/pdf")
def export_pdf(payload: ExportIn, db: Session = Depends(get_db)):
    if payload.type == "timetable":
        title, blocks = _blocks_from_timetable(db)
    elif payload.type == "flashcards":
        title, blocks = _blocks_flashcards(db, payload.id)
    elif payload.type == "quiz":
        title, blocks = _blocks_quiz(db, payload.id)
    elif payload.type == "mock":
        title, blocks = _blocks_mock(db, payload.id)
    elif payload.type == "performance":
        title, blocks = _blocks_performance(db, payload.range)
    else:
        title, blocks = _blocks_summary(db, payload.id)

    data = _pdf_bytes(title, blocks)
    filename = f"prepwise-{payload.type}.pdf"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
