"""Your categories and your profile: two notes in the vault you can edit in Obsidian, read fresh for every item.

vault/Categories.md   the category tree. The bot files into these and never invents new ones.
vault/About me.md     who you are and how you like your notes; it goes into every prompt.
"""
import re
from dataclasses import dataclass

from . import config

INBOX = "Inbox"
SEP = "/"  # paths look like "Design/Colour"

DEFAULT_CATEGORIES = """# Categories

Omnaton files everything into this tree and never invents new categories. Edit it here: indent with two spaces
to nest (as deep as you like), and the text after " — " tells the bot what belongs there. Each saved item lives in
one main category and can also be listed in others ("also in"), e.g. a lemon-yellow palette in Design › Colour and
Life › Food. Changes apply to the next thing you save; to re-file what's already saved, run `uv run omnaton refile`.

- Design — how things look and feel
  - UI & Layout — interfaces, landing pages, dashboards, web and app inspiration
  - Colour — palettes, colour theory, gradients
  - Typography — fonts, pairings, type tricks
  - Motion — animation, transitions, scroll effects, micro-interactions
  - Assets — icons, illustrations, shapes, mockups, stock and 3D resources
- Code — building software
  - Frontend — HTML, CSS, JavaScript, React, Next.js, UI libraries
  - Backend — servers, APIs, databases, auth, hosting
  - Python & Automation — scripts, bots, scraping, workflows
  - Android — Kotlin, mobile apps
  - Dev Tools — editors, terminals, Git, CLIs, productivity for developers
- AI — artificial intelligence
  - Tools — AI apps and services worth remembering
  - Prompts — prompts, prompt techniques, prompt libraries
  - Image & Video Generation — AI images, AI video, styles and keywords
  - Agents & Models — LLMs, agents, machine learning, running models locally
- Security — cyber security and networks
  - Cybersecurity — attacks, defence, tools, privacy
  - CTF — challenges, write-ups, practice platforms
  - Networking — routing, switching, CCNA, protocols
- Hardware — electronics
  - Microcontrollers — ESP32, PIC, Arduino, Raspberry Pi, firmware
  - PCB & Circuits — PCB design, schematics, components
  - Lighting — LEDs, drivers, light design
- Business — making money from what I build
  - Ideas — my own product and startup ideas
  - SaaS & Startups — launching, pricing, growth, founders' lessons
  - Marketing & Content — social media, ads, SEO, content ideas
  - Clients & Sales — finding clients, proposals, pricing work, freelancing
- Money — personal money
  - Investing & Stocks — stocks, markets, trading, investing
  - Personal Finance — saving, budgeting, taxes
- Life — everything personal
  - Fitness — workouts, exercises, training tips
  - Food — recipes, nutrition
  - Home & Family — home, family, admin, paperwork
  - Mindset — motivation, self-improvement, habits
  - Studies — courses, degrees, certifications
  - Fun — funny or nice things, kept as one line
"""

DEFAULT_PROFILE = """# About me

Omnaton reads this before it files or writes anything. Edit it whenever your life or taste changes.

## Who I am
- What I do: (e.g. "I build websites for small businesses", "I'm a student", "I run a bakery")
- Goals right now: (e.g. "launch my side project", "get fit", "learn Python")
- Into: (the topics you care about, e.g. design, coding, AI, fitness, cooking)
- No longer into: (topics to give less weight to)

## What I save, and why
- Mostly: (e.g. design inspiration, code tips and libraries, AI tools, recipes, workouts)
- From: (e.g. Instagram reels, YouTube, articles, GitHub, screenshots, PDFs)
- I use it for: (e.g. ideas for my work, remembering tools for later, my own project ideas)
- When I come back I'm looking for: (e.g. that tool I saw once, everything about one project, everything on one topic)

## How my notes should read
- Casual, like my own notes. The gist plus the key points.
- A "Try this" list only when there's something concrete to do.
- Funny or random stuff: one line, no write-up.
- English.
"""


@dataclass
class Category:
    path: str  # "Design/Colour"
    desc: str

    @property
    def name(self) -> str:
        return self.path.rsplit(SEP, 1)[-1]

    @property
    def label(self) -> str:  # for people: "Design › Colour"
        return self.path.replace(SEP, " › ")


def _file(name: str, default: str):
    p = config.VAULT / name
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(default, "utf-8")
    return p


def profile() -> str:
    return _file("About me.md", DEFAULT_PROFILE).read_text("utf-8").strip()


def load() -> list[Category]:
    """Parse the nested bullet list in Categories.md."""
    cats, stack = [], []
    for line in _file("Categories.md", DEFAULT_CATEGORIES).read_text("utf-8").splitlines():
        m = re.match(r"^(\s*)[-*]\s+(.+?)\s*$", line.replace("\t", "  "))
        if not m:
            continue
        depth = len(m.group(1)) // 2
        name, _, desc = m.group(2).partition(" — ")
        name = re.sub(r'[\\/:*?"<>|#^\[\]]', "", name).strip()
        if not name:
            continue
        stack = stack[:depth] + [name]
        cats.append(Category(SEP.join(stack), desc.strip()))
    return cats + [Category(INBOX, "things that still need sorting")]


def paths() -> list[str]:
    return [c.path for c in load()]


def areas() -> list[Category]:
    """Top-level categories (Inbox excluded: the bot always files somewhere real)."""
    return [c for c in load() if SEP not in c.path and c.path != INBOX]


def children(path: str) -> list[Category]:
    return [c for c in load() if c.path.rsplit(SEP, 1)[0] == path and c.path != path]


def descendants(path: str) -> list[Category]:
    """Everything under a category, at any depth, in Categories.md order."""
    return [c for c in load() if c.path.startswith(path + SEP)]


def related(a: str, b: str) -> bool:
    """Same category, or one inside the other ('Design/Colour' and 'Design/Colour/Palettes')."""
    return a == b or a.startswith(b + SEP) or b.startswith(a + SEP)


def clean_also(main: str, also: list[str]) -> list[str]:
    """The extra categories worth keeping: real ones from the tree, not the main one or inside/around it, no repeats."""
    valid, out = set(paths()) - {INBOX}, []
    for p in also:
        p = p if p in valid else match(p) or ""
        if p in valid and not related(p, main) and not any(related(p, o) for o in out):
            out.append(p)
    return out


def for_prompt() -> str:
    """The tree as the model sees it. Inbox is left out: the user asked for the closest category, never Inbox."""
    return "\n".join(f"- {c.path}" + (f" — {c.desc}" if c.desc else "") for c in load() if c.path != INBOX)


def label(path: str) -> str:
    return path.replace(SEP, " › ")


def match(wanted: str) -> str | None:
    """'#colour', 'design', 'Design/Colour', 'design › colour' or 'ai tools' -> a path from the tree."""
    w = re.sub(r"\s*(›|>|/)\s*", SEP, wanted.strip().lstrip("#")).lower()
    norm = lambda s: re.sub(r"[^a-z0-9/]+", "", s.lower())
    cats = load()
    for test in (
        lambda c: c.path.lower() == w,
        lambda c: c.name.lower() == w,
        lambda c: norm(c.path) == norm(w),
        lambda c: norm(c.name) == norm(w),
        lambda c: norm(c.path).replace(SEP, "") == norm(w).replace(SEP, ""),  # "ai tools" -> AI/Tools
        lambda c: len(norm(w)) >= 3 and norm(c.name).startswith(norm(w)),
    ):
        hits = [c.path for c in cats if test(c)]
        if hits:
            return hits[0]
    return None
