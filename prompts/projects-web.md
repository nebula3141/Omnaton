# Build my projects web in Obsidian

Run this from your projects folder in Claude Code. Replace `<projects folder>` and `<vault folder>`
below (and in the prompt) with your own paths:

```
cd /d <projects folder>
claude --add-dir "<vault folder>"
```

Then paste everything below the line.

---

I keep all my work in `<projects folder>`: client websites and apps, my own products and startups, hardware experiments,
learning material, and personal paperwork. I want a map of my **projects** inside my Obsidian vault at
`<vault folder>`, so my second brain (Omnaton, a Telegram bot that files what I save into that vault)
can link saved reels, ideas and notes to the right project.

## What to produce

1. **One note per real project**: `vault/Projects/<Project Name>.md`.
2. **A map**: `vault/Projects/Projects.md`, grouping all projects by kind, one line each, linking to every note.
3. **A canvas**: `vault/Projects/Projects.canvas` (JSON Canvas), one group per kind, a file node per project
   note, and edges between related projects, laid out so nothing overlaps.

## How to find the projects

- Look at every folder in `<projects folder>` (and one level down). A project is something I built, am building or did for
  a client: code, a website, an app, hardware, a product with a pitch deck, a client job with deliverables.
- Not a project: personal paperwork (pensions, bank statements, ID cards, forms, resumes), photo dumps,
  installers and loose zips, and course material. Skip those. If unsure, skip it and list it at the end.
- Merge folders that are the same project (e.g. `shop` and `shop2`, `site` and `site-v2`,
  `CRM` and `CRM 2.0`, an app folder and its docs folder).
- Loose files in `<projects folder>` (Google Docs links, PDFs) belong to the project they're named after; use their names
  as hints, don't open .gdoc/.gsheet files (they're just links).

## How to read each one, cheaply

Per project, read at most ~6 files, in this order of preference: `README.md`, `CLAUDE.md`, `PRODUCT.md`,
`BUILD-PLAN.md`, `TODO.md`, `DESIGN.md`, `package.json` / `requirements.txt` / `pyproject.toml`, a brief or proposal
(.md/.txt/.docx/.pdf), then a quick look at the folder tree and the main source files' names. Never open
`node_modules`, `dist`, `build`, `.next`, `.git`, `venv`, `__pycache__`, or media files. Use file modification
dates to judge when I last worked on it.

## Privacy: hard rules

- **Never open** files that hold credentials: anything named like `pass*`, `Pass*`, `*password*`, `*.env*`,
  `cookies*`, `*.key`, `*.pem`, `secrets*`, `*.bak` next to a pass file, `.admin-key`, and any folder where you keep passwords.
- Never write a password, username, API key, token, account number, phone number or payment detail into a note,
  even if you happen to see one. Don't include client contact details either; the client's business name is fine.
- Don't modify anything in `<projects folder>` except the vault's `Projects/` folder. Don't touch other vault files
  (Omnaton regenerates `Home.md` itself and will list the projects there).

## Each project note

File name = the project's human name, short and stable (Omnaton links to it by this exact name): "Corner Cafe",
"Acme Shop", "Habit Tracker", "Dental Clinic Site". No dates or versions in the name. If a note with that name
already exists anywhere in the vault, add the kind in brackets, e.g. "Notes (tool)".

```markdown
---
type: project
kind: client | own-product | hardware | tool | learning
client: "<business name, or empty for my own things>"
status: active | paused | done | idea        # from dates and TODOs: touched in the last ~2 months = active
last_touched: YYYY-MM-DD
stack: ["Next.js", "Supabase", …]
folder: "<projects folder>\\<folder>"
tags: [project, <kind>]
---
# <Project Name>

> One sentence: what it is and who it's for.

## Concept
2–4 sentences: the idea, the problem it solves, what makes it different.

## What it can do
- Each real capability, as it exists in the code/docs today (not plans). Concrete: "customers order from a QR menu",
  "syncs notes between phone and laptop".

## Built with
Languages, frameworks, services, hardware parts.

## Where I left off
What the TODO / build plan / latest files say is next. Mark plans as plans.

## Related
- [[Other Project]]: how they relate (same client, reused code, same idea, same hardware…)

## My notes
(leave this section empty; it's mine)
```

If a project note already exists (you're re-running this), update everything except `## My notes`, keep that
section exactly as it is.

## Finish

Print a short table: project, kind, status, folder. Then list the folders you skipped and why, and any project
you weren't sure about, so I can tell you what to fix.
