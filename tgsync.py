"""
Keeps customers' Telegram usernames and IDs up to date.

- ID -> username: daily check via getChat (only works for people who pressed Start on this bot).
- username -> ID: when someone who was saved by @username only talks to the bot, track_user()
  sees their numeric ID and links it automatically.
"""
import asyncio
import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError
from telegram.ext import ContextTypes

import alerts
import db
from helpers import esc, resync_sheets_in_background

logger = logging.getLogger(__name__)

OK, UNREACHABLE, ERROR = "ok", "unreachable", "error"


def _pending_set() -> set:
    """Lower-cased usernames saved without a numeric ID yet."""
    out = set()
    for p in db.pending_tg_usernames():
        name = p if isinstance(p, str) else (p["tg_username"] if "tg_username" in p.keys() else p[0])
        if name:
            out.add(str(name).lstrip("@").lower())
    return out


async def track_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Runs on every update (handler group -1). Never blocks or breaks the real handler.
    If this person was saved by @username only, store their numeric ID; if their username
    changed, refresh it.
    """
    try:
        user = update.effective_user
        chat = update.effective_chat
        if not user or user.is_bot or (chat and chat.type != "private"):
            return
        changed = False
        uname = (user.username or "").lower()
        if uname and uname in _pending_set():
            rows = db.set_tg_id_for_username(uname, user.id)  # assumed db helper, see note
            changed = bool(rows)
        if user.id in set(db.tg_ids_to_check()):
            rows = db.set_tg_username_for_id(user.id, user.username or None)
            real = [(c, o) for c, o in rows if (o or "").lower() != uname]
            changed = changed or bool(real)
        if changed:
            resync_sheets_in_background()
    except Exception:
        logger.exception("track_user failed (ignored)")


async def lookup(bot, tg_id: int):
    """Returns (status, username): ok / unreachable / error."""
    for attempt in range(2):
        try:
            chat = await bot.get_chat(tg_id)
        except RetryAfter as e:
            if attempt == 0:
                await asyncio.sleep(min(float(e.retry_after) + 1, 30))
                continue
            return ERROR, None
        except (BadRequest, Forbidden):
            return UNREACHABLE, None
        except TelegramError:
            logger.exception("Telegram lookup failed for %s", tg_id)
            return ERROR, None
        if getattr(chat, "type", "private") != "private":
            return UNREACHABLE, None
        return OK, (chat.username or None)
    return ERROR, None


def _changes_text(changes: list, linked: list = None) -> str:
    lines = ["🔄 <b>Telegram username update</b>", ""]
    for c in changes:
        who = ", ".join(esc(n) for n in sorted(c["customers"])) or "—"
        old = ", ".join(f"@{esc(o)}" for o in sorted(c["old"])) or "none"
        n = c["entries"]
        if c["new"]:
            lines.append(f"• {who}: {old} → <b>@{esc(c['new'])}</b> ({n} entr{'y' if n == 1 else 'ies'})")
        else:
            lines.append(f"• {who}: {old} → <b>no username</b> (they removed it) — the Telegram button is hidden until they set one")
    for l in linked or []:
        who = ", ".join(esc(n) for n in sorted(l["customers"])) or "—"
        lines.append(f"• {who}: @{esc(l['username'])} → ID <code>{l['tg_id']}</code> linked")
    return "\n".join(lines)


async def sync_all(bot) -> dict:
    """
    Re-checks every saved ID. Returns:
      checked, unreachable, errors  (counts)
      waiting  (count of @usernames still without an ID; they're linked when the person presses Start)
      changes  (real username changes)
      linked   (usernames that just got an ID)
    """
    result = {"checked": 0, "unreachable": 0, "errors": 0, "waiting": 0, "changes": [], "linked": []}
    for tg_id in db.tg_ids_to_check():
        status, username = await lookup(bot, tg_id)
        result["checked"] += 1
        if status == UNREACHABLE:
            result["unreachable"] += 1
        elif status == ERROR:
            result["errors"] += 1
        else:
            changed = db.set_tg_username_for_id(tg_id, username)
            real = [(c, o) for c, o in changed if (o or "").lower() != (username or "").lower()]
            if real:
                result["changes"].append({
                    "tg_id": tg_id, "new": username,
                    "old": {o for _, o in real if o},
                    "customers": {c for c, _ in real if c},
                    "entries": len(real),
                })
        await asyncio.sleep(0.05)
    # usernames with no ID: Bot API can't resolve a user from @username, so they wait for track_user()
    result["waiting"] = len(_pending_set())
    return result


async def sync_job(context: ContextTypes.DEFAULT_TYPE):
    """Daily job: refresh usernames, message the owner only when something changed."""
    try:
        result = await sync_all(context.bot)
    except Exception as e:
        await alerts.report(e, "Telegram username check")
        return
    logger.info(
        "Telegram username sync: %s checked, %s changed, %s can't be seen yet, %s errors",
        result["checked"], len(result["changes"]), result["unreachable"], result["errors"],
    )
    if not (result["changes"] or result["linked"]):
        return
    resync_sheets_in_background()
    owner_id = db.get_owner_chat_id()
    if owner_id:
        try:
            await context.bot.send_message(
                chat_id=owner_id, text=_changes_text(result["changes"], result["linked"]),
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            logger.exception("Couldn't send the username-change notice")
