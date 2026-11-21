"""Pydantic request/response schemas with validation."""
from typing import List, Optional

from pydantic import BaseModel, Field


# ---------------- Conversations ----------------

class ConversationCreate(BaseModel):
    mode: str = Field(default="general", pattern="^(general|tutor)$")
    title: Optional[str] = Field(default=None, max_length=200)


class ConversationUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    mode: Optional[str] = Field(default=None, pattern="^(general|tutor)$")


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    created_at: Optional[str] = None

    class Config:
        from_attributes = True


class ConversationOut(BaseModel):
    id: int
    title: str
    mode: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    class Config:
        from_attributes = True


class ConversationDetail(ConversationOut):
    messages: List[MessageOut] = []


# ---------------- Chat ----------------

class ChatRequest(BaseModel):
    conversation_id: Optional[int] = None
    message: str = Field(..., min_length=1, max_length=20000)
    mode: str = Field(default="general", pattern="^(general|tutor)$")
    # Optional document ids to restrict retrieval scope.
    document_ids: Optional[List[int]] = None


class ChatResponse(BaseModel):
    conversation_id: int
    message_id: int
    answer: str
    sources: List["SourceRef"] = []


class SourceRef(BaseModel):
    document_id: int
    filename: str
    page: int
    score: float


# ---------------- Documents ----------------

class DocumentOut(BaseModel):
    id: int
    subject: str
    filename: str
    pages: int
    char_count: int
    chunk_count: int
    is_scanned: bool
    created_at: Optional[str] = None

    class Config:
        from_attributes = True


class UploadResult(BaseModel):
    document: DocumentOut
    message: str
    duplicate: bool = False


# ---------------- Preferences ----------------

class PreferenceUpdate(BaseModel):
    key: str = Field(..., max_length=100)
    value: str = Field(default="", max_length=2000)


ChatResponse.model_rebuild()


# ---------------- Study Plans ----------------

class PlanTaskBase(BaseModel):
    task_title: str = Field(..., max_length=300)
    task_type: str = Field(default="study", pattern="^(study|quiz|revision)$")
    due_date: Optional[str] = Field(default="", max_length=20)


class PlanTaskOut(PlanTaskBase):
    id: int
    subject_id: int
    is_completed: bool
    completed_at: Optional[str] = None
    minutes_spent: int
    planned_minutes: int = 0

    class Config:
        from_attributes = True


class PlanTaskUpdate(BaseModel):
    is_completed: Optional[bool] = None
    minutes_spent: Optional[int] = Field(default=None, ge=0)


class PlanSubjectBase(BaseModel):
    subject_name: str = Field(..., max_length=200)
    exam_date: Optional[str] = Field(default="", max_length=20)
    allocated_minutes: int = Field(default=0, ge=0)
    pages_analyzed: int = Field(default=0, ge=0)
    document_ids: List[int] = []
    order_index: int = Field(default=0)
    priority: str = Field(default="medium", pattern="^(low|medium|high)$")
    difficulty: str = Field(default="medium", pattern="^(easy|medium|hard)$")


class PlanSubjectOut(PlanSubjectBase):
    id: int
    plan_id: int
    tasks: List[PlanTaskOut] = []

    class Config:
        from_attributes = True


class StudyPlanCreate(BaseModel):
    title: Optional[str] = Field(default="My Study Plan", max_length=200)
    daily_availability_minutes: int = Field(default=0, ge=0)
    subjects: List[PlanSubjectBase] = []


class StudyPlanGenerateSubject(BaseModel):
    subject_name: str = Field(..., min_length=1, max_length=200)
    exam_date: str = Field(..., min_length=1, max_length=20)
    document_ids: List[int] = []
    pages_analyzed: int = Field(default=0, ge=0)
    priority: str = Field(default="medium", pattern="^(low|medium|high)$")
    difficulty: str = Field(default="medium", pattern="^(easy|medium|hard)$")


class StudyPlanGenerate(BaseModel):
    title: Optional[str] = Field(default="My Study Plan", max_length=200)
    daily_availability_minutes: int = Field(..., ge=15, le=1440)
    session_minutes: int = Field(default=45, ge=15, le=180)
    break_minutes: int = Field(default=10, ge=0, le=60)
    subjects: List[StudyPlanGenerateSubject] = []


class StudyPlanOut(BaseModel):
    id: int
    title: str
    daily_availability_minutes: int
    total_subjects: int
    is_active: bool
    session_minutes: int = 45
    break_minutes: int = 10
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    subjects: List[PlanSubjectOut] = []

    class Config:
        from_attributes = True


class StudyPlanUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    daily_availability_minutes: Optional[int] = Field(default=None, ge=0)
    is_active: Optional[bool] = None


# ---------------- Quizzes ----------------

class QuizQuestionBase(BaseModel):
    question_text: str
    options: List[str] = []
    correct_answer: str = ""
    user_answer: Optional[str] = None
    is_correct: Optional[bool] = None
    explanation: Optional[str] = ""


class QuizQuestionOut(QuizQuestionBase):
    id: int
    attempt_id: int

    class Config:
        from_attributes = True


class QuizAttemptCreate(BaseModel):
    subject: str = Field(default="", max_length=200)
    topic: str = Field(default="", max_length=300)


class QuizAttemptOut(BaseModel):
    id: int
    subject: str
    topic: str
    score: int
    total_questions: int
    created_at: Optional[str] = None
    questions: List[QuizQuestionOut] = []

    class Config:
        from_attributes = True


class QuizSubmitAnswer(BaseModel):
    question_id: int
    user_answer: str


class QuizSubmitBody(BaseModel):
    answers: List[QuizSubmitAnswer] = []


# ---------------- Simplified Learning ----------------

class SimplifyRequest(BaseModel):
    document_id: Optional[int] = None
    subject: Optional[str] = None
    topic: Optional[str] = ""
    style: str = Field(
        default="explain",
        pattern="^(explain|example|keypoints|summarize)$",
    )


# ---------------- Performance ----------------

class PerformanceStats(BaseModel):
    total_quizzes: int
    average_score: float
    average_percentage: float = 0.0
    total_tasks: int
    completed_tasks: int
    pending_tasks: int
    subject_progress: List[dict] = []
    weak_topics: List[dict] = []
    recent_activity: List[dict] = []


# ---------------- Reschedule ----------------

class RescheduleRequest(BaseModel):
    plan_id: int
    missed_task_ids: List[int] = []
    apply: bool = False


class RescheduleResult(BaseModel):
    plan: Optional[StudyPlanOut] = None
    rescheduled_task_ids: List[int] = []
    protected_revision_days: int = 0
    changes: List[dict] = []
    revision_additions: List[dict] = []
    preview: bool = False