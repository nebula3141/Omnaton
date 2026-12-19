"""Your own thoughts, typed or spoken, with no link or file -> one organized note in your second brain.

Nothing is split up or thrown away: the note holds your thoughts cleaned up and grouped, any to-dos you mentioned as a
checklist, and your exact words at the bottom.
"""
import re
from typing import Callable

from pydantic import BaseModel, Field

from . import llm
from .extract import Concept, Filing, Knowledge, _apply, condense, file_it


class Thought(BaseModel):
    title: str = Field(description="What these thoughts are about, max 8 words")
    summary: str = Field(description="One or two sentences")
    body: str = Field(description="The user's thoughts cleaned up and organized as Markdown: if they cover several "
                                  "points, group related ones under ### headings; use bullets for lists. Keep every "
                                  "detail, their voice and their language. Add nothing: no advice, facts or conclusions.")
    tasks: list[str] = Field(description="Things the user said they need to do: one sentence per action, with any timing "
                                         "they gave. Ideas, plans and features are not tasks. [] if none.")
    concepts: list[Concept] = Field(description="Specific named things the user mentioned")
    tags: list[str] = Field(description="1-5 lowercase kebab-case tags")


SYSTEM = """The user is thinking out loud into their second brain: typed fast or spoken (then transcribed), possibly
messy, with filler, repetitions, self-corrections and half-sentences. Turn it into ONE clean note.
- Use only what they said. Never invent points, tasks, dates or feelings.
- Don't drop anything either: every point they made goes in the body, including how they feel or how their day went,
  and including the to-dos.
- Clean up the language but keep their meaning, details and voice. Casual, like their own notes. English.
- Respond with JSON matching the schema."""


def organize(words: str, projects: list[str], category: str | None,
             progress: Callable[[str], None], also: list[str] | None = None) -> tuple[Knowledge, Filing]:
    progress("🧠 Organizing your thoughts…")
    # Only the user's words go in here. Any other list (concept names, examples) gets woven into their "thoughts"
    # by small models; matching concept spellings is done in code instead (vault._concept_name).
    prompt = f"WHAT THE USER SAID:\n{condense(words, 'voice note', progress)}"
    t = llm.structured(SYSTEM, prompt, Thought)
    said = _words(words)
    k = Knowledge(
        title=t.title, summary=t.summary, key_points=[], details=t.body, links=[], tags=t.tags,
        # small models sometimes invent things; keep the to-dos and concepts that come from what was actually said
        action_items=[task for task in t.tasks if _grounded(task, said)],
        concepts=[c for c in t.concepts if _grounded(c.name, said)],
    )
    f = file_it(k, words, projects, category, also)
    _apply(k, f)
    return k, f


STOPWORDS = {"with", "that", "this", "from", "have", "about", "your", "into", "then", "they", "them", "will", "what",
             "when", "where", "which", "there", "their", "just", "like", "more", "some", "also", "been", "were", "does",
             "make", "want", "need", "should", "would", "could", "maybe", "today", "thing", "things"}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"\w+", s.lower()) if len(w) >= 4 and w not in STOPWORDS}


def _grounded(task: str, said: set[str]) -> bool:
    """At least a third of the task's meaningful words must come from what the user said."""
    w = _words(task)
    return not w or len(w & said) / len(w) >= 1 / 3
