# Omnaton

Your second brain's inbox. Send something to your own Telegram bot, say or type what you think about it, and it becomes **one** linked note in your Obsidian vault, filed by **your words + the content**.
It runs on your PC with any local model or online AI you choose.

**Website:** https://nebula3141.github.io/Omnaton/

**How a message becomes a note**

- Share a link or file, then type your thoughts or record a voice note about it (or put them in the caption).
  Everything you send within 30 seconds of your last message is saved together. `/done` saves right away.
- Your words lead: they sit at the top of the note (with the recording) and shape the title and summary.
- It's filed **by topic** in your category tree and **linked to the project** you mention: a palette "for the Corner
  Cafe menu" goes to *Design › Colour*, linked to [[Corner Cafe]].
- Text or voice **on its own** becomes one note of your thoughts: cleaned up and organized, to-dos as a checklist,
  and your exact words kept at the bottom. Nothing is split up or thrown away.
- Sending something you already saved, or **replying to the bot's result**, adds your new thoughts to that note.
- `#colour` (any category name) anywhere picks the category yourself. `/cats` shows them.
- A save lives in one main category and can **also be listed in others** when it's about those too: a lemon-yellow
  palette from a food photo is in *Design › Colour › Palettes* and also in *Life › Food*. The bot adds these itself
  when they clearly apply; `#colour #food` picks both yourself; ✏️ Edit takes "also put it in food" or "take it out
  of food".
- If nothing fits it uses the closest category and tells you; if it can't decide between two it asks with two
  buttons. Every result has **✏️ Edit**: tap it, then say what to change ("move it to AI tools", "it's for Acme").
- 🔒 Passwords, usernames, API keys, tokens and payment details are removed from your own messages, files and
  recordings before anything is saved, unless your message says **yolo**.
- A **daily digest** of what you saved arrives at 21:00.

**Your categories and your profile are notes in the vault: edit them in Obsidian.**

- `Categories.md`: the category tree (8 areas, sub-categories, and deeper levels wherever you indent further). The
  bot goes down the tree as far as it goes, and only files into these. After
  changing it, `uv run omnaton refile` moves notes that no longer have a sub-category (`--all` re-files everything).
- `About me.md`: who you are, what you save and how notes should read. It goes into every prompt.
- `Projects/`: one note per project. Make them with the Claude Code prompt in `prompts/projects-web.md`; the bot
  then links what you save to them.

**What it reads from the content**

| You send | What it does |
|---|---|
| Instagram reel, YouTube Short, TikTok, any short video link | downloads the video, transcribes speech, reads on-screen text from keyframes |
| YouTube video (longer than 3 min) | downloads **audio only**; uses the uploader's subtitles if there are any, otherwise transcribes |
| Web page link: articles, Notion pages, docs, landing pages, web apps | opens it in a headless browser (no window, no logins), so pages that need JavaScript work too; keeps its text and screenshots. A page that's mostly images is read from the screenshots |
| Link to a PDF, document or image | downloads it and reads it like a file you sent |
| Video, audio or voice-note file | same as the links above |
| Photo(s) — an album becomes one note | reads all text in the image + describes it |
| PDF, Word, PowerPoint, Excel, text/code files | extracts the text; scanned PDFs are read page by page |
| Voice messages and round video messages | these are **you** talking: transcribed and used as your words |

AI: by default **Whisper large-v3-turbo** (speech) and **Gemma 4** (`gemma4` in Ollama) run on your PC. You can
use any other local model or online API instead (see *Models*); your own files, photos, voice notes and thoughts
stay on local models unless you choose otherwise.

## What you get per item

```
vault/Design/Motion/2026-09-27 Motion Animation Library/
    Motion Animation Library.md                    your note, summary, key points, concepts, to-dos
    Motion Animation Library.mp4                   what you saved: video / audio / image(s) / PDF / document
    Motion Animation Library - transcript.md       timestamped speech (uploader subtitles or whisper)
    Motion Animation Library - on-screen text.md   text read from each keyframe, with the frame images
    Motion Animation Library - text.md             full text of a document or web page
    … - full page.jpg                              web pages: a screenshot of the whole page (the note shows the top)
vault/Design/Motion/Design › Motion.md             everything in Design › Motion
vault/Concepts/Motion.md                           every item that mentions Motion links here
vault/Home.md, Categories.md, About me.md
```

Open `vault` as a vault in [Obsidian](https://obsidian.md). **Graph view** is coloured by area.

## Seeing it all

Both pages open in your browser, link to each other, and are rebuilt after every save (reload the tab to see new
things). Clicking a save there opens its note in Obsidian.

- **Map** (`uv run omnaton map`, or open `vault/.omnaton/map.html`): every save as a small picture inside its
  area and sub-category, joined to the tools and ideas it shares with other saves. Hover a save to light up what it
  connects to; click it to read it (video, your note, colours, to-dos) and see which saves it shares ideas with;
  click a pill like *Color Palette 7* to compare what each save says about it. Search zooms to what matches; the
  bar at the top jumps to an area or sub-category.
- **Brainstorm** (the second tab of the map): two saves from different areas side by side (*Shuffle* or Space;
  *Keep* holds one), the ideas you keep saving, every colour you've saved (click to copy the hex code), every open
  to-do, and everything you've said about your saves.
- **Picture wall** (`uv run omnaton view`, or open `vault/.omnaton/view.html`): every save as a picture (move the
  mouse across a reel to flip through it; palettes show as swatches). The colour bar splits what you saved by area;
  click it to narrow down to an area, then a topic. *Topics* lists each topic's saves in columns. Tap **+** on 2–4
  saves and **Compare** puts them side by side, row by row, with what they have in common on top.
- **In Obsidian:**
  - `Wall.base`, also at the bottom of Home: picture cards (*Wall*, *By topic*, *My words*) and a *Compare* table.
    Omnaton keeps it up to date until you change a view in Obsidian; then it's yours and stays as you left it.
  - `Boards/Design board.canvas` (one per area): each save is a card in its topic's box. Drag cards around, draw
    arrows, add your own sticky notes. New saves get added to their box, and Omnaton never moves, re-adds or
    deletes the cards you've arranged. A save only leaves a board when you move it to another area.
  - Every note gets `cover`, `summary` and `my_note` properties, filled in from the note itself, for the cards.

## Setup (once)

1. Install [Ollama](https://ollama.com) and pull a model: `ollama pull gemma4`
2. `uv sync`, then `uv run playwright install chromium --only-shell` (the headless browser that reads web pages, ~120 MB)
3. Create a bot: message **@BotFather** on Telegram → `/newbot` → copy the token.
4. `copy .env.example .env`, then paste the token into `TELEGRAM_BOT_TOKEN`.
5. Run `run_bot.bat`, send `/start` to your bot, put the id it replies with into `ALLOWED_USER_IDS`, restart it.
6. Optional Instagram login: public reels download without it. For private accounts / rate limits, log into
   instagram.com in Firefox, then run `uv run omnaton cookies`. It copies only the Instagram cookies into
   `cookies.txt` (no browser window opens) and sets `IG_COOKIES_FILE`. They're only used after an anonymous
   download fails. Re-run it if Instagram logs that session out.

## Use

- **Phone:** share anything to the bot (Instagram/YouTube **Share → Telegram**), then type or say what you think.
  - `#colour` anywhere picks the category; a category name on its own next to a link or file (`ai tools`) too.
  - To change it: tap ✏️ Edit, or reply to the result with `#category`. `/edit`, `/move <category>`, `/cats`.
  - Reply to a result with more text or a voice note to add those thoughts to it.
- **Terminal:** `uv run omnaton add <link | file> "your thoughts" [--voice recording.ogg]`, or
  `uv run omnaton add "your thoughts"` / `uv run omnaton add --voice recording.ogg`
- **Old saved reels:** Instagram → Settings → Your activity → *Download your information* → choose *Saved* (JSON).
  Then `uv run omnaton import path\to\saved_posts.json --limit 20`. It skips what's already in the vault,
  waits 15 s between downloads, and writes failures to `vault/.omnaton/import_failed.txt`.

**When the bot is off:** keep sending. Telegram holds your messages, and when the bot starts it says "📬 I'm back"
and saves everything in the order you sent it, grouped by when you sent it (a thought from the morning won't get
glued to a reel from the evening). Anything it had received but not saved yet is kept on disk
(`vault/.omnaton/pending.json`), so a crash or restart mid-way loses nothing either. `run_bot.bat` restarts the bot
by itself if it ever stops.

**Limits:** Telegram keeps undelivered messages for **24 hours**; anything older is gone before the bot can see it,
so don't leave the PC off for days. Telegram lets bots download files up to **20 MB**. For bigger videos send a
link, or use `omnaton add <file>` on the PC.

## Running it

- **Only one bot runs at a time.** Double-click `run_bot.bat`: if no bot is running it becomes the bot; if one is
  already running (e.g. started by a hidden startup task), the window shows **its live log** instead. Closing
  a log window doesn't stop the bot, and if the bot ever stops, an open log window takes over as the bot.
- Every message received, each step, what was saved where, and any error is logged to the window and to
  `logs/bot.log` (kept even when no window is open). `uv run omnaton log` shows the live log from any terminal.
- Start with Windows: a Task Scheduler task that runs `run_bot.bat` at startup. In its Settings, untick "Stop the task if it runs longer than…", or Windows stops the bot after that time.

## Models

Use any local model or online API, and as many as you like. In `.env`, list models as `provider:model`. Each
list is tried in order: if one is offline, rate-limited or fails, the next one takes over.

```
PUBLIC_MODELS=gemini:gemini-flash-latest, groq:meta-llama/llama-4-scout-17b-16e-instruct, ollama:gemma4:latest
PRIVATE_MODELS=ollama:gemma4:latest
```

- `PUBLIC_MODELS` handles **public links** (reels, YouTube, articles, GitHub). `PRIVATE_MODELS` handles **your own**
  files, photos, voice notes and typed thoughts. Keep that one local to keep them private. An online model there
  works, but the bot warns you at startup.
- `PUBLIC_VISION_MODELS` / `PRIVATE_VISION_MODELS` (optional): different models for reading images.
- **On your PC or network:** `ollama`, `lmstudio`, `llamacpp`, `vllm`, `jan`, `localai`.
- **Online:** `anthropic` (Claude), `openai`, `gemini`, `groq`, `openrouter`, `mistral`, `deepseek`, `together`, `xai`,
  `fireworks`, `cerebras`. Put each key in `.env` as `<PROVIDER>_API_KEY` (e.g. `GEMINI_API_KEY`). For Claude, sign in
  once with `ant auth login` or set `ANTHROPIC_API_KEY`.
- **Anything else OpenAI-compatible:** pick a name and set its address, e.g. `PUBLIC_MODELS=mybox:qwen3` plus
  `MYBOX_BASE_URL=http://192.168.1.10:8000/v1`. `<PROVIDER>_BASE_URL` also moves any preset (Ollama on another PC, a proxy).
- `uv run omnaton models` lists your models and sends each a tiny test request, so you know they work.

The words you type next to a public link go to the public model with it (secrets are removed first). Free tiers
(Gemini, Groq, OpenRouter) have rate limits and may use what you send for training. The bot waits and retries,
then moves on to the next model in the list.

Speech-to-text for linked videos: `TRANSCRIBE_PROVIDER=local` (default), or any provider with an
`/audio/transcriptions` API (`groq`, `openai`, your own whisper server) plus `TRANSCRIBE_MODEL`. Your voice notes are
always transcribed on your PC.

## Tuning (`.env`)

- `VOICE_LANGUAGE` (en): what you speak in voice notes
- `DIGEST_TIME` (21:00): daily digest time, empty to turn it off
- `WHISPER_MODEL`: `large-v3-turbo`, `medium`, `small`
- `NOTE_WAIT_SECONDS` (30): how long the bot waits after your last message for more of your thoughts
- `SHORT_MAX_SECONDS` (180): videos up to this length get keyframes read; longer ones are treated as audio
- `MAX_FRAMES` (8): keyframes read per short video
- `PDF_OCR_MAX_PAGES` (15): pages read from a scanned PDF
