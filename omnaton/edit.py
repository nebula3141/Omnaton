"""✏️ Edit: after tapping Edit, the user says (text or voice) what to change about a saved item:
"move it to AI tools", "also put it in food", "take it out of colour", "this is for the Acme project",
"actually it's about pricing, not design". Runs locally.
"""
from dataclasses import dataclass

from pydantic import BaseModel, Field

from . import llm, taxonomy, vault


class _Edit(BaseModel):
    move_to: str = Field(description="Exact path from the tree if they want its main category changed, else ''")
    also_add: list[str] = Field(description="Exact paths from the tree it should ALSO be listed in, else []")
    also_remove: list[str] = Field(description="Exact paths it should no longer be listed in (besides its main one), else []")
    projects: list[str] = Field(description="Names from their project list they say it's for, else []")
    add_note: str = Field(description="Anything else they said about the item (context, corrections, why they saved "
                                      "it), cleaned up in their own voice; '' if they only asked to move it")


@dataclass
class EditResult:
    moved_to: str | None
    projects: list[str]
    also: list[str] | None  # its other categories, when they changed
    added: bool


def apply(item_id: str, instruction: str) -> EditResult:
    e = vault.load_index()[item_id]
    projects = vault.projects()
    system = f"""The user wants to change a note in their second brain. Work out what they're asking for.

Their category tree (path — what belongs there):
{taxonomy.for_prompt()}

Their projects: {", ".join(projects) or "(none yet)"}

A note lives in one main category and can also be listed in others. "Move it to X" / "it's about X, not Y" changes
the main one (move_to). "Also put it in X" / "it's X too" adds another (also_add); "take it out of X" removes one
(also_remove, or move_to if X is its main category and they say where it should go). Only change categories when they
ask. Copy paths exactly from the tree. Never invent categories or projects. Respond with JSON matching the schema."""
    others = f"; also in {', '.join(e.get('also', []))}" if e.get("also") else ""
    prompt = f"""The note: "{e['title']}" (main category {e['category']}{others})

What they said: {instruction}"""
    with llm.local_only():
        r = llm.structured(system, prompt, _Edit, last_call=True)

    moved = None
    target = r.move_to if r.move_to in taxonomy.paths() else taxonomy.match(r.move_to) if r.move_to else None
    if target and target != e["category"]:
        moved = vault.move(item_id, target)
    before = vault.load_index()[item_id].get("also", [])
    drop = {taxonomy.match(p) or p for p in r.also_remove}
    also = vault.set_also(item_id, [a for a in before if a not in drop] + r.also_add)
    also_changed = also if also != before else None
    known = {p.lower(): p for p in projects}
    linked = [known[p.lower()] for p in r.projects if p.lower() in known]
    note = " ".join(filter(None, [" · ".join(f"For [[{p}]]" for p in linked), r.add_note.strip()]))
    if note:
        vault.add_note(item_id, note, [])
    return EditResult(moved, linked, also_changed, bool(note))


def describe(r: EditResult) -> str:
    parts = []
    if r.moved_to:
        parts.append(f"📁 Moved to {taxonomy.label(r.moved_to)}")
    if r.also is not None:
        parts.append("🗂 Also in " + ", ".join(map(taxonomy.label, r.also)) if r.also else "🗂 Only in its main category now")
    if r.projects:
        parts.append("🔗 Linked to " + ", ".join(r.projects))
    if r.added:
        parts.append("➕ Added your words to the note")
    return "\n".join(parts) or "🤷 I couldn't tell what to change. Try e.g. \"move it to AI tools\" or \"also put it in food\"."
