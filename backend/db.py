"""SQLAlchemy engine, session factory and declarative base.

SQLite is used for zero-config local development. The DATABASE_URL is read
from configuration so the stack can migrate to PostgreSQL later without code
changes.
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from config import settings

# check_same_thread is only needed for SQLite + FastAPI's threadpool.
connect_args = {}
if settings.DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

Base = declarative_base()


def get_db():
    """FastAPI dependency that yields a scoped DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create all tables. Import models first so metadata is populated."""
    from models import (  # noqa: F401  (import for side effects)
        CalendarEvent,
        Conversation,
        Document,
        DocumentChunk,
        Flashcard,
        FlashcardDeck,
        FlashcardReview,
        Message,
        MockExam,
        MockExamAttempt,
        MockExamQuestion,
        PlanSubject,
        PlanTask,
        QuizAttempt,
        QuizQuestion,
        StudyPlan,
        Subject,
        UserPreference,
    )

    Base.metadata.create_all(bind=engine)
    _ensure_sqlite_columns()


def _ensure_sqlite_columns() -> None:
    """Backward-compatible additive migrations for SQLite.

    SQLite lacks ALTER COLUMN, but ADD COLUMN is safe and keeps existing rows.
    """
    if not settings.DATABASE_URL.startswith("sqlite"):
        return
    additions = {
        "study_plans": {
            "session_minutes": "INTEGER DEFAULT 45",
            "break_minutes": "INTEGER DEFAULT 10",
        },
        "plan_subjects": {
            "priority": "VARCHAR(20) DEFAULT 'medium'",
            "difficulty": "VARCHAR(20) DEFAULT 'medium'",
        },
        "plan_tasks": {"planned_minutes": "INTEGER DEFAULT 0"},
    }
    with engine.begin() as conn:
        for table, cols in additions.items():
            existing = {
                row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")
            }
            for name, ddl in cols.items():
                if name not in existing:
                    conn.exec_driver_sql(
                        f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"
                    )