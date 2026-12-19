"""Omnaton Telegram bot: your second brain's inbox.

Send a link (reel, YouTube, web page…) or a file, then type or say what you think about it: everything you send within
NOTE_WAIT_SECONDS of your last message is saved together as one note, filed by your words + the content.
Text or voice on its own becomes a note of your thoughts. #category anywhere picks the category.

Commands:
  /start            show your Telegram user id
  /done             don't wait, save what I sent now
  /cats             your categories, with counts
  /edit             change the last item (or reply to a result with /edit)
  /move <category>  recategorize (reply to a result message, or applies to the last item)
Every result has an ✏️ Edit button: tap it, then say (text or voice) what to change.
Replying to a result with a category name moves it; replying with anything else adds it to that note.
"""
import asyncio
import html
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.error import BadRequest, Conflict, NetworkError, TimedOut
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from . import config, edit, llm, redact, runlog, taxonomy, vault
from .download import find_url
from .pipeline import Input, Result, process
from .transcribe import transcribe

log = logging.getLogger("omnaton")

TELEGRAM_MAX_BYTES = 20 * 1024 * 1024  # Bot API download limit
KIND_ICON = {"short": "🎬", "video": "📺", "audio": "🎧", "image": "🖼️", "document": "📄", "article": "🌐", "thought": "💭"}
HELP = ("Send me anything: a reel / YouTube / web page link, a file, photos, a voice note, or just text.\n\n"
        f"Then tell me what you think about it, typed or as a voice note. Everything you send within "
        f"{config.NOTE_WAIT_SECONDS}s is saved together as one note, filed by your words + the content "
        "(send /done to skip the wait).\n"
        "Text or voice on its own becomes a note of your thoughts. #category anywhere picks the category (/cats).\n"
        "Tap ✏️ Edit under a result to change it, or reply to the result with more thoughts.\n"
        "🔒 Passwords, keys and payment details are removed unless you say \"yolo\".")


@dataclass
class Job:
    msgs: list[Message]
    status: Message
    add_to: str | None = None  # item id: add these words to an existing note
    edit_of: str | None = None  # item id: these messages say what to change about it


@dataclass
class Turn:
    """Messages that arrived close together, waiting to be saved as one (or a few) notes."""
    msgs: list[Message] = field(default_factory=list)
    status: Message | None = None
    timer: asyncio.Task | None = None


queue: asyncio.Queue[Job] = asyncio.Queue()
turns: dict[int, Turn] = {}  # chat id -> the turn being collected


def allowed(update: Update) -> bool:
    return update.effective_user is not None and update.effective_user.id in config.ALLOWED_USER_IDS


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if allowed(update):
        await update.message.reply_text(HELP)
    else:
        await update.message.reply_text(f"Your user id is {update.effective_user.id}. "
                                        "Add it to ALLOWED_USER_IDS in .env and restart the bot.")


async def cats(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    idx = vault.load_index()
    lines = []
    for c in taxonomy.load():
        n = sum(any(x == c.path or x.startswith(c.path + taxonomy.SEP) for x in [e["category"], *e.get("also", [])])
                for e in idx.values())
        depth = c.path.count(taxonomy.SEP)
        lines.append(("    " * depth) + (f"<b>{html.escape(c.name)}</b>" if depth == 0 else html.escape(c.name)) + (f"  ({n})" if n else ""))
    await update.message.reply_text("\n".join(lines) + "\n\nUse #name to pick one, e.g. #colour. Edit the list in "
                                    "Categories.md in your vault. #colour #food files it in Colour and lists it in Food too.", parse_mode="HTML")


def attachment(msg: Message):
    """-> (telegram file object, file name) or None"""
    if msg.photo:
        return msg.photo[-1], f"photo_{msg.message_id}.jpg"
    if msg.document:
        return msg.document, msg.document.file_name or f"file_{msg.message_id}"
    if msg.video:
        return msg.video, msg.video.file_name or f"video_{msg.message_id}.mp4"
    if msg.audio:
        return msg.audio, msg.audio.file_name or f"audio_{msg.message_id}.mp3"
    if msg.voice:
        return msg.voice, f"voice_{msg.message_id}.ogg"
    if msg.video_note:
        return msg.video_note, f"video_note_{msg.message_id}.mp4"
    return None


def is_spoken(msg: Message) -> bool:
    """Voice and round video messages are the user talking: their own words, not content to save."""
    return bool(msg.voice or msg.video_note)


def is_content(msg: Message) -> bool:
    return bool(find_url(msg.text or msg.caption or "")) or (attachment(msg) is not None and not is_spoken(msg))


def split_turn(msgs: list[Message]) -> list[list[Message]]:
    """Each link/file starts an item; the user's words (text, voice) belong to the item before them, or to the first
    item if they came first. Photos sent back to back (or as an album) are one item. Only words -> one thought."""
    groups: list[list[Message]] = []
    lead: list[Message] = []
    for m in msgs:
        if not is_content(m):
            (groups[-1] if groups else lead).append(m)
            continue
        prev = groups[-1][-1] if groups else None
        same_album = prev is not None and m.media_group_id and any(x.media_group_id == m.media_group_id for x in groups[-1])
        photo_run = prev is not None and m.photo and prev.photo
        if same_album or photo_run:
            groups[-1].append(m)
        else:
            groups.append(lead + [m])
            lead = []
    return groups or [lead]


async def on_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if not allowed(update):
        await msg.reply_text("Not allowed. Send /start to get your id.")
        return
    if journal.has(msg):  # already picked up from the journal at startup; Telegram sent it again
        return
    log.info("Received %s", describe(msg))

    # After tapping ✏️ Edit, the next text or voice message says what to change.
    if (mid := ctx.bot_data.setdefault("editing", {}).pop(msg.chat_id, None)) and (msg.text or is_spoken(msg)):
        await queue.put(Job([msg], await msg.reply_text("✏️ Working on it…"), edit_of=mid))
        return

    # A reply to one of my results: a category name moves it; anything else is added to that note.
    reply = msg.reply_to_message
    if reply and (mid := ctx.bot_data.get("by_msg", {}).get(reply.message_id)):
        if msg.text and (path := _as_category(msg.text)):
            new = await _move(mid, path)
            await msg.reply_text(f"📁 Moved to {taxonomy.label(new)}")
            return
        if (msg.text or is_spoken(msg)) and not is_content(msg):
            await queue.put(Job([msg], await msg.reply_text("✍️ Adding that to the note…"), add_to=mid))
            return

    journal.add(msg)
    await _collect(msg)


async def _collect(msg: Message) -> None:
    """Add a message to the chat's current turn and (re)start the wait for more."""
    chat = msg.chat_id
    turn = turns.setdefault(chat, Turn())
    turn.msgs.append(msg)
    if turn.timer:
        turn.timer.cancel()
    wait = f"Add your thoughts (text or voice) within {config.NOTE_WAIT_SECONDS}s, or send /done."
    if turn.status is None:
        turn.status = await _reply(msg, f"📥 Got it. {wait}")
    else:
        await _edit(turn.status, f"📥 Got {len(turn.msgs)} messages. {wait}")
    turn.timer = asyncio.create_task(_close_turn_later(chat))


async def _reply(msg: Message, text: str) -> Message:
    try:
        return await msg.reply_text(text)
    except BadRequest:  # the message was deleted meanwhile (e.g. picked up after a restart)
        return await msg.get_bot().send_message(msg.chat_id, text)


class Journal:
    """Messages received but not saved to the vault yet, kept on disk so a restart or crash never loses them.
    (Telegram re-sends only what the bot hasn't fetched, and only for 24 hours; once fetched, it's ours to keep.)"""

    def __init__(self) -> None:
        self.path = config.VAULT / vault.META / "pending.json"

    def _read(self) -> list[dict]:
        try:
            return json.loads(self.path.read_text("utf-8"))
        except (FileNotFoundError, ValueError):
            return []

    def _write(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)  # atomic: never a half-written journal

    @staticmethod
    def _key(d: dict) -> tuple[int, int]:
        return d["chat"]["id"], d["message_id"]

    def has(self, msg: Message) -> bool:
        return (msg.chat_id, msg.message_id) in {self._key(d) for d in self._read()}

    def add(self, msg: Message) -> None:
        items = self._read()
        if (msg.chat_id, msg.message_id) not in {self._key(d) for d in items}:
            self._write(items + [msg.to_dict()])

    def remove(self, msgs: list[Message]) -> None:
        done = {(m.chat_id, m.message_id) for m in msgs}
        items = self._read()
        if any(self._key(d) in done for d in items):
            self._write([d for d in items if self._key(d) not in done])

    def restore(self, bot) -> list[Message]:
        return [Message.de_json(d, bot) for d in self._read()]


journal = Journal()


async def _move(item_id: str, target: str) -> str:
    new = await asyncio.to_thread(vault.move, item_id, target)
    log.info("Moved \"%s\" to %s", vault.load_index()[item_id]["title"], taxonomy.label(new))
    return new


def describe(msg: Message) -> str:
    """One line for the log. Text is shortened and scrubbed of secrets: the log is a file on disk too."""
    sent = msg.date.astimezone().strftime("%d %b %H:%M")
    if url := find_url(msg.text or msg.caption or ""):
        what = f"a link: {url[:70]}"
    elif msg.voice or msg.video_note:
        what = f"a voice note ({(msg.voice or msg.video_note).duration or 0}s)"
    elif a := attachment(msg):
        what = f"a file: {a[1]}"
    else:
        what = f"text: \"{redact.redact((msg.text or '')[:60])[0]}{'…' if len(msg.text or '') > 60 else ''}\""
    return f"{what}  (sent {sent})"


def _as_category(text: str) -> str | None:
    """'#colour', 'AI tools', 'design › motion' -> a category path. A remark like 'love this' is a thought, not a category."""
    t = text.strip()
    return taxonomy.match(t) if len(t.split()) <= 3 else None


async def done(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    turn = turns.get(update.message.chat_id)
    if not turn:
        await update.message.reply_text("Nothing waiting. Send me something first.")
        return
    turn.timer.cancel()
    await _close_turn(update.message.chat_id)


async def _close_turn_later(chat: int) -> None:
    await asyncio.sleep(config.NOTE_WAIT_SECONDS)
    await _close_turn(chat)


def split_by_time(msgs: list[Message]) -> list[list[Message]]:
    """Messages sent more than NOTE_WAIT_SECONDS apart are separate turns, by when they were *sent*. This matters when
    the bot catches up after being off: hours of messages arrive at once, but a thought typed at 10:00 doesn't belong
    to a reel shared at 14:00."""
    msgs = sorted(msgs, key=lambda m: (m.date, m.message_id))
    clusters = [[msgs[0]]] if msgs else []
    for prev, m in zip(msgs, msgs[1:]):
        if (m.date - prev.date).total_seconds() > config.NOTE_WAIT_SECONDS:
            clusters.append([m])
        else:
            clusters[-1].append(m)
    return clusters


async def _close_turn(chat: int) -> None:
    turn = turns.pop(chat, None)
    if not turn:
        return
    groups = [g for cluster in split_by_time(turn.msgs) for g in split_turn(cluster)]
    log.info("Saving %d message%s as %d note%s.", len(turn.msgs), "s" * (len(turn.msgs) != 1),
             len(groups), "s" * (len(groups) != 1))
    for i, group in enumerate(groups):
        status = turn.status if i == 0 else await _reply(group[0], "⏳ Queued")
        await _edit(status, f"⏳ Queued ({queue.qsize() + 1} in line)")
        await queue.put(Job(group, status))


async def _edit(msg: Message, text: str, **kw) -> None:
    try:
        await msg.edit_text(text, **kw)
    except Exception:  # e.g. "message is not modified"
        pass


def result_keyboard(r: Result, msg_id: int, bot_data: dict) -> InlineKeyboardMarkup:
    """✏️ Edit always; two category buttons when the bot couldn't decide. Callback data stays tiny (64-byte limit)."""
    rows = []
    if r.runner_up:
        bot_data.setdefault("choices", {})[msg_id] = [r.category, r.runner_up]
        rows.append([InlineKeyboardButton(f"✅ {taxonomy.label(r.category)}", callback_data=f"pick|{msg_id}|0"),
                     InlineKeyboardButton(f"→ {taxonomy.label(r.runner_up)}", callback_data=f"pick|{msg_id}|1")])
    rows.append([InlineKeyboardButton("✏️ Edit", callback_data=f"edit|{msg_id}")])
    return InlineKeyboardMarkup(rows)


def format_result(r: Result) -> str:
    e = html.escape
    title = e(r.note.stem)
    where = e(taxonomy.label(r.category)) + (" + " + ", ".join(e(taxonomy.label(a)) for a in r.also) if r.also else "")
    lock = (f"\n\n🔒 I removed {r.removed} thing{'s' if r.removed > 1 else ''} that looked like a password, key or payment "
            "detail. Send it again with \"yolo\" to keep them.") if r.removed else ""
    if r.added:
        return f"➕ Added your note to <b>{title}</b>  ·  📁 {where}{lock}"
    if r.duplicate:
        return f"♻️ Already saved: <b>{title}</b>  ·  📁 {where}"
    k = r.knowledge
    parts = [f"{KIND_ICON.get(r.kind, '✅')} <b>{e(k.title)}</b>  ·  📁 {where}"]
    if k.projects:
        parts[0] += "  ·  🔗 " + ", ".join(e(p) for p in k.projects)
    parts += ["", e(k.summary)]
    if k.key_points:
        parts += ["", *[f"• {e(p)}" for p in k.key_points[:6]]]
    if r.kind == "thought" and k.action_items:
        parts += ["", *[f"☐ {e(a)}" for a in k.action_items]]
    if r.runner_up:
        parts += ["", f"🤔 I wasn't sure: <b>{e(taxonomy.label(r.category))}</b> or <b>{e(taxonomy.label(r.runner_up))}</b>? Tap one."]
    elif not r.fits:
        parts += ["", f"📌 Nothing fit perfectly, so I used the closest: <b>{e(taxonomy.label(r.category))}</b>. Tap ✏️ Edit to change it."]
    return ("\n".join(parts) + lock)[:4000]


async def _download(msgs: list[Message], dest_root, missed: list[str]) -> list:
    """Fetch every attachment at once. Telegram's getFile can take a minute, or never answer, for one file
    (seen 2026-11-18: 19 s, 54 s and a 504 for three voice notes) — so a file it won't give us is skipped and named
    in `missed` instead of failing the whole save."""
    todo = []
    for m in msgs:
        if not (a := attachment(m)):
            continue
        att, name = a
        if att.file_size and att.file_size > TELEGRAM_MAX_BYTES:
            raise ValueError(f"{name} is {att.file_size / 1e6:.0f} MB — Telegram only lets bots download files up to 20 MB. "
                             "For bigger videos send a link instead, or use `uv run omnaton add <file>` on the PC.")
        dest = dest_root / att.file_unique_id / re.sub(r'[\\/:*?"<>|]', "_", name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        todo.append((att, name, dest))

    async def fetch(att, name, dest):
        for attempt in range(3):
            try:
                await (await att.get_file()).download_to_drive(dest)
                return dest, att.file_unique_id
            except (TimedOut, NetworkError) as ex:
                log.warning("Downloading %s from Telegram failed (%s)%s.", name, ex,
                            "; trying again" if attempt < 2 else "; skipping it")
                if attempt < 2:
                    await asyncio.sleep(3 * (attempt + 1))
        missed.append(name)
        return None

    return [f for f in await asyncio.gather(*(fetch(*t) for t in todo)) if f]


async def worker(app: Application) -> None:
    loop = asyncio.get_running_loop()
    while True:
        job = await queue.get()

        def progress(text: str) -> None:
            log.info("    %s", text)
            asyncio.run_coroutine_threadsafe(_edit(job.status, text), loop)

        incoming = config.VAULT / vault.META / "incoming" / str(job.status.message_id)
        started = datetime.now()
        try:
            text = "\n".join(t for m in job.msgs if (t := m.text or m.caption))
            if any(attachment(m) for m in job.msgs):
                progress("📥 Receiving…")
            missed: list[str] = []
            files, voice = await asyncio.gather(_download([m for m in job.msgs if not is_spoken(m)], incoming, missed),
                                                _download([m for m in job.msgs if is_spoken(m)], incoming, missed))
            if missed and not (text.strip() or files or voice):
                raise RuntimeError("Telegram's servers wouldn't hand over " + ", ".join(missed) +
                                   " (they timed out on their side). Send it again in a few minutes.")
            if job.edit_of:
                await _apply_edit(job, text, voice)
                continue
            r = await asyncio.to_thread(process, Input(text=text, files=files, voice=voice, add_to=job.add_to), progress)
            app.bot_data["last"] = r.id
            app.bot_data.setdefault("by_msg", {})[job.status.message_id] = r.id
            took = (datetime.now() - started).seconds
            what = ("Added your words to" if r.added else "Already saved:" if r.duplicate else "Saved")
            log.info("%s \"%s\" in %s (%ss)%s", what, r.note.stem, taxonomy.label(r.category), took,
                     f", removed {r.removed} secret(s)" if r.removed else "")
            skipped = (f"\n\n⚠️ Telegram wouldn't hand over {html.escape(', '.join(missed))}, so it's not in this note. "
                       "Reply to this message with it in a few minutes to add it.") if missed else ""
            await job.status.edit_text(format_result(r)[:4000 - len(skipped)] + skipped, parse_mode="HTML",
                                       reply_markup=result_keyboard(r, job.status.message_id, app.bot_data))
        except Exception as ex:
            log.exception("Failed: %s", ex)
            await _edit(job.status, f"❌ Failed: {html.escape(str(ex))[:3500]}", parse_mode="HTML")
        finally:
            # Saved, or failed with an error the user can see: either way it's off the to-do journal. (A failure
            # left in would be retried on every start.)
            journal.remove(job.msgs)
            shutil.rmtree(incoming, ignore_errors=True)
            queue.task_done()


async def _apply_edit(job: Job, text: str, voice: list) -> None:
    def run() -> str:
        words = text
        if voice:
            with llm.local_only():
                words = " ".join(filter(None, [text, *(transcribe(p, voice_note=True).text for p, _ in voice)]))
        result = edit.describe(edit.apply(job.edit_of, words)) if words.strip() else "🤷 I didn't get any words."
        log.info("Edit: %s", result.replace("\n", " · "))
        return result
    await job.status.edit_text(await asyncio.to_thread(run))


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not allowed(update):
        await q.answer("Not allowed")
        return
    action, msg_id, *rest = q.data.split("|")
    mid = ctx.bot_data.get("by_msg", {}).get(int(msg_id))
    if not mid:
        await q.answer("I've restarted since then; reply to the result instead.")
        return
    if action == "edit":
        ctx.bot_data.setdefault("editing", {})[q.message.chat_id] = mid
        await q.answer()
        await q.message.reply_text("✏️ What should change? Send text or a voice note, e.g. \"move it to AI tools\" or "
                                   "\"this is for the Acme project\".")
    elif action == "pick":
        path = ctx.bot_data.get("choices", {}).get(int(msg_id), [None, None])[int(rest[0])]
        if not path:
            await q.answer("I've restarted since then; reply with the category name instead.")
            return
        new = await _move(mid, path)
        await q.answer(f"Filed in {taxonomy.label(new)}")
        await q.edit_message_reply_markup(InlineKeyboardMarkup(
            [[InlineKeyboardButton("✏️ Edit", callback_data=f"edit|{msg_id}")]]))
        await q.message.reply_text(f"📁 Filed in {taxonomy.label(new)}")


async def edit_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    reply = update.message.reply_to_message
    mid = ctx.bot_data.get("by_msg", {}).get(reply.message_id) if reply else ctx.bot_data.get("last")
    if not mid:
        await update.message.reply_text("Reply to one of my results with /edit.")
        return
    ctx.bot_data.setdefault("editing", {})[update.message.chat_id] = mid
    await update.message.reply_text(f"✏️ Editing \"{vault.load_index()[mid]['title']}\". What should change? "
                                    "Send text or a voice note.")


async def move_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    if not ctx.args:
        await update.message.reply_text("Usage: /move <category>  (see /cats)")
        return
    reply = update.message.reply_to_message
    mid = ctx.bot_data.get("by_msg", {}).get(reply.message_id) if reply else ctx.bot_data.get("last")
    if not mid:
        await update.message.reply_text("Reply to one of my result messages with /move <category>.")
        return
    try:
        new = await _move(mid, " ".join(ctx.args))
        await update.message.reply_text(f"📁 Moved to {taxonomy.label(new)}")
    except ValueError as ex:
        await update.message.reply_text(str(ex))


def digest_text(day: str) -> str | None:
    items = [e for e in vault.load_index().values() if e.get("saved") == day]
    if not items:
        return None
    by_area: dict[str, list[dict]] = {}
    for e in items:
        by_area.setdefault(e["category"].split(taxonomy.SEP)[0], []).append(e)
    lines = [f"🗓️ <b>Today you saved {len(items)} thing{'s' if len(items) > 1 else ''}</b>"]
    for area, es in sorted(by_area.items()):
        lines += ["", f"<b>{html.escape(area)}</b>"]
        lines += [f"• {html.escape(e['title'])}" + (f"  <i>({html.escape(e['category'].split(taxonomy.SEP, 1)[1])})</i>"
                                                    if taxonomy.SEP in e["category"] else "") for e in es]
    return "\n".join(lines)[:4000]


async def digest_loop(app: Application) -> None:
    """Every day at DIGEST_TIME, send a summary of what was saved that day (nothing if nothing was)."""
    hh, mm = (int(x) for x in config.DIGEST_TIME.split(":"))
    while True:
        now = datetime.now()
        at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        await asyncio.sleep(((at if at > now else at + timedelta(days=1)) - now).total_seconds())
        if text := digest_text(date.today().isoformat()):
            for uid in config.ALLOWED_USER_IDS:
                try:
                    await app.bot.send_message(uid, text, parse_mode="HTML")
                    log.info("Sent the daily digest.")
                except Exception:
                    log.exception("digest to %s failed", uid)


async def catch_up(app: Application) -> None:
    """On start: pick up what was received but never saved (journal), and say how much is waiting on Telegram's side
    (sent while the bot was off; it arrives as soon as polling starts)."""
    restored = journal.restore(app.bot)
    waiting = (await app.bot.get_webhook_info()).pending_update_count
    if restored or waiting:
        n = len(restored) + waiting
        log.info("catching up: %d from the journal, %d waiting on Telegram", len(restored), waiting)
        for uid in config.ALLOWED_USER_IDS:
            try:
                await app.bot.send_message(uid, f"📬 I'm back. Catching up on {n} message{'s' if n != 1 else ''} you "
                                                "sent while I was off. They'll be saved in the order you sent them.")
            except Exception:
                log.exception("couldn't send the catch-up notice to %s", uid)
    for m in sorted(restored, key=lambda m: (m.date, m.message_id)):
        await _collect(m)


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram/network trouble as one readable line; anything unexpected with its full traceback."""
    err = ctx.error
    if isinstance(err, Conflict):
        log.warning("Telegram says another copy of this bot is collecting messages (on another PC, or started "
                    "outside run_bot.bat). Only one can run: stop the other one.")
    elif isinstance(err, (NetworkError, TimedOut)):
        log.warning("Can't reach Telegram right now (%s); retrying.", err)
    else:
        log.error("Unexpected error: %s", err, exc_info=err)


def main() -> None:
    runlog.setup_logging()
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env (get one from @BotFather).")
    lock = runlog.claim()  # held until this process ends
    if lock is None:
        print(f"Omnaton bot is already running ({runlog.running_info()}).")
        raise SystemExit(runlog.ALREADY_RUNNING)

    async def post_init(app: Application) -> None:
        # keep references so the tasks aren't garbage-collected
        app.bot_data["worker"] = asyncio.create_task(worker(app))
        if config.DIGEST_TIME:
            app.bot_data["digest"] = asyncio.create_task(digest_loop(app))
        await app.bot.set_my_commands([("done", "save what I sent now, don't wait"), ("edit", "change the last item"),
                                       ("cats", "your categories"), ("move", "change category of a saved item"),
                                       ("help", "what you can send me")])
        await catch_up(app)

    # The library's 5 s default fails whole saves when Telegram's file server is slow for a moment (voice notes,
    # 2026-11-17/18); downloads also retry, in _download.
    app = (Application.builder().token(config.TELEGRAM_BOT_TOKEN).post_init(post_init)
           .connect_timeout(20).read_timeout(60).write_timeout(60).pool_timeout(20)
           .media_write_timeout(120).build())
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", start))
    app.add_handler(CommandHandler("done", done))
    app.add_handler(CommandHandler("cats", cats))
    app.add_handler(CommandHandler("edit", edit_cmd))
    app.add_handler(CommandHandler("move", move_cmd))
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^(pick|edit)\|"))
    app.add_handler(MessageHandler(~filters.COMMAND & (
        filters.TEXT | filters.PHOTO | filters.Document.ALL | filters.VIDEO | filters.AUDIO | filters.VOICE | filters.VIDEO_NOTE
    ), on_message))
    app.add_error_handler(on_error)
    log.info("Omnaton bot started (PID %s). Vault: %s. AI: %s.", os.getpid(), config.VAULT, llm.describe())
    app.run_polling(drop_pending_updates=False)  # messages sent while the bot was off are processed, not dropped


if __name__ == "__main__":
    main()
