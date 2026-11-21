"""User preference persistence (simple key/value store)."""
from typing import Dict

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import UserPreference

# Preferences surfaced to the model prompt.
KNOWN_PREFERENCES = [
    "explanation_style",
    "detail_level",
    "language",
    "learning_style",
]


def get_preferences(db: Session) -> Dict[str, str]:
    rows = db.execute(select(UserPreference)).scalars().all()
    return {r.key: r.value for r in rows if r.value}


def set_preference(db: Session, key: str, value: str) -> None:
    row = db.execute(
        select(UserPreference).where(UserPreference.key == key)
    ).scalar_one_or_none()
    if row is None:
        db.add(UserPreference(key=key, value=value))
    else:
        row.value = value
    db.commit()


def prompt_preferences(db: Session) -> Dict[str, str]:
    """Return only known, prompt-relevant preferences."""
    prefs = get_preferences(db)
    return {k: v for k, v in prefs.items() if k in KNOWN_PREFERENCES}