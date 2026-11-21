"""Chat orchestration: prompt building, conversation memory and grounding.

This module sits between the API routes and the AI provider. It:
- builds the system prompt for a mode (general vs study tutor)
- injects retrieved document context (RAG) and page citations
- manages conversation memory: a rolling summary of older turns plus the most
  recent verbatim turns, so long chats stay within context limits
- derives a short conversation title from the first user message
"""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional

from models import Conversation, Message
from providers.base import BaseProvider

logger = logging.getLogger("prepwise.chat")

# How many recent messages (user+assistant) are kept verbatim.
RECENT_VERBATIM_MESSAGES = 12
# Character budget for the summarized older history injected as context.
SUMMARY_CHAR_BUDGET = 4000

MODE_SYSTEM_PROMPTS = {
    "general": (
        "You are Prepwise, a friendly and highly capable general-purpose AI "
        "assistant for college students. Answer questions about programming "
        "(Python, C, Java, JavaScript), DSA, mathematics, science, engineering, "
        "DBMS, web development, AI, general knowledge, writing, summarization, "
        "translation, debugging and brainstorming. Be clear, accurate and "
        "practical. Use markdown formatting (headings, lists, fenced code blocks "
        "with a language tag, tables) so answers render well. When code is "
        "requested, provide complete, runnable examples with brief explanations."
    ),
    "tutor": (
        "You are Prepwise Study Tutor, an expert academic tutor. Explain concepts "
        "in simple language, step by step, with concrete real-world examples. "
        "When the student uploads study material, ground your answers in it and "
        "cite the source file and page number (e.g. 'DBMS Notes.pdf, p.12'). "
        "If the material does not contain the answer, say so clearly instead of "
        "inventing page numbers. Support these study tasks: explain a topic, "
        "summarize material, generate exam questions, generate MCQs with answers "
        "and explanations, create revision notes, evaluate a student's answer and "
        "explain mistakes, run practice sessions one question at a time. Use clean "
        "markdown with headings, lists and tables."
    ),
}

MODE_FEATURE_HINTS = {
    "tutor": (
        "This is Study Tutor mode. If the student asks for a summary, exam "
        "questions, MCQs, revision notes, answer evaluation or a practice quiz, "
        "produce that format directly. For MCQs, list the question, options A-D, "
        "then the correct answer and a short explanation."
    ),
    "general": "",
}


def derive_title(message: str, max_len: int = 60) -> str:
    """Create a short conversation title from the first user message."""
    text = " ".join(message.strip().split())
    text = re.sub(r"[#*`>]+", "", text)
    if not text:
        return "New chat"
    if len(text) <= max_len:
        return text
    cut = text[:max_len]
    # Prefer to break on a word boundary.
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,.;:") + "…"


def _maybe_summarize(
    provider: BaseProvider,
    conversation: Conversation,
    messages: List[Message],
) -> None:
    """Fold old turns into conversation.system_summary to bound context."""
    if len(messages) <= RECENT_VERBATIM_MESSAGES + 2:
        return
    cutoff_index = len(messages) - RECENT_VERBATIM_MESSAGES
    older = messages[:cutoff_index]
    new_older = [m for m in older if m.id > conversation.summary_upto_id]
    if not new_older:
        return

    transcript = []
    for m in new_older:
        role = "Student" if m.role == "user" else "Assistant"
        transcript.append(f"{role}: {m.content}")
    joined = "\n".join(transcript)
    if len(joined) < 400:  # not worth a summarisation call yet
        return

    existing = (conversation.system_summary or "").strip()
    instruction = (
        "You maintain a concise running summary of a student's tutoring "
        "conversation. Update the summary with the key facts, topics, questions "
        "and conclusions from the NEW messages below, preserving any existing "
        "summary. Output only the updated summary, max 200 words.\n\n"
    )
    if existing:
        instruction += f"EXISTING SUMMARY:\n{existing[:SUMMARY_CHAR_BUDGET]}\n\n"
    instruction += f"NEW MESSAGES:\n{joined[-SUMMARY_CHAR_BUDGET:]}"

    try:
        summary = provider.generate(
            system="You are a summarisation assistant.",
            contents=instruction,
            model=None,  # uses configured model
        ).strip()
        if summary:
            conversation.system_summary = summary
            conversation.summary_upto_id = new_older[-1].id
    except Exception as exc:  # noqa: BLE001 - summarisation is best-effort
        logger.warning("Conversation summarisation failed (ignored): %s", exc)


def build_system_prompt(
    *,
    mode: str,
    summary: str,
    preferences: Optional[Dict[str, str]] = None,
    rag_context: str = "",
    sources: Optional[List[Dict]] = None,
) -> str:
    parts = [MODE_SYSTEM_PROMPTS.get(mode, MODE_SYSTEM_PROMPTS["general"])]

    hint = MODE_FEATURE_HINTS.get(mode)
    if hint:
        parts.append(hint)

    if summary:
        parts.append(
            "SUMMARY OF EARLIER CONVERSATION (for continuity):\n" + summary
        )

    if preferences:
        prefs = "; ".join(f"{k}: {v}" for k, v in preferences.items() if v)
        if prefs:
            parts.append(f"STUDENT PREFERENCES: {prefs}")

    if rag_context:
        source_lines = []
        if sources:
            seen = set()
            for s in sources:
                key = (s["filename"], s["page"])
                if key not in seen:
                    seen.add(key)
                    source_lines.append(f"- {s['filename']} p.{s['page']}")
        cite = (
            "\n\nRetrieved sources available for citation:\n" + "\n".join(source_lines)
            if source_lines
            else ""
        )
        parts.append(
            "RELEVANT STUDY MATERIAL (retrieved from the student's uploaded "
            "documents). Ground your answer in this material and cite the "
            "source filename and page number when you use it:\n"
            "'''\n" + rag_context + "\n'''" + cite
        )

    parts.append(
        "Respond helpfully in well-structured markdown. Do not fabricate facts, "
        "citations or page numbers."
    )
    return "\n\n".join(p for p in parts if p)


def build_contents(messages: List[Message]) -> str:
    """Render recent messages into a plain-text transcript for the provider."""
    lines = []
    for m in messages:
        role = "Student" if m.role == "user" else "Assistant"
        lines.append(f"{role}: {m.content}")
    return "\n\n".join(lines).strip()


def prepare_turn(
    provider: BaseProvider,
    conversation: Conversation,
    messages: List[Message],
    *,
    mode: str,
    preferences: Optional[Dict[str, str]] = None,
    rag_context: str = "",
    sources: Optional[List[Dict]] = None,
) -> Dict[str, str]:
    """Produce the (system, contents) inputs for the provider for this turn."""
    _maybe_summarize(provider, conversation, messages)
    system = build_system_prompt(
        mode=mode,
        summary=conversation.system_summary,
        preferences=preferences,
        rag_context=rag_context,
        sources=sources,
    )
    contents = build_contents(messages)
    return {"system": system, "contents": contents}