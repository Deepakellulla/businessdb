"""
Cost-creep alerts: tells the owner when what you pay for a product goes up, and what that does to your margin.

    (automatic)   when you save a sale/subscription whose cost is higher than the last time you bought the same
                  thing, the owner gets a message: "Netflix cost went 120 → 150 (+25%). Your margin falls from
                  40% to 25%. To keep 40% you'd need to charge about 249." with a button to update the saved cost.
    /costs [days] every cost change in the last N days (default 90): what went up, what came down.

"Same thing" means the same product, supplier and plan length (a 1-month and a 12-month Netflix have different
costs and are never compared with each other; neither are two different suppliers). Only the newest entry is
compared, so back-dating an old entry never raises a false alarm, and once you've seen a rise it isn't repeated:
the next entry at the new cost matches the last one.
"""
import logging
import math
from datetime import date, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import db
from config import COST_ALERT_PCT
from helpers import ack, esc, is_owner, money, reply_long, reply_to, require_auth

logger = logging.getLogger(__name__)

ALERT_PCT = COST_ALERT_PCT       # module-level so tests can change it
TYPO_RATIO = 5.0                 # a jump this big is probably a typo as much as a price rise
_pending: list = []              # alerts waiting to be sent once the person has their save confirmation


# ------------------------------------------------------------------ what counts as "the same thing"

def plan_months(term_days):
    """None for a one-time sale; 'lifetime'; else the length in months (30/31-day terms are both 1)."""
    if term_days is None:
        return None
    if term_days >= db.LIFETIME_THRESHOLD_DAYS:
        return "lifetime"
    return max(1, round(term_days / 30.4))


def key_of(row) -> tuple:
    return (row["kind"], (row["item"] or "").strip().lower(), (row["supplier"] or "").strip().lower(), plan_months(row["term_days"]))


def plan_text(row) -> str:
    months = plan_months(row["term_days"])
    if months is None:
        return "one-time"
    if months == "lifetime":
        return "lifetime"
    return f"{months} month" + ("s" if months != 1 else "")


def label(row) -> str:
    bits = [plan_text(row)] + ([row["supplier"]] if row["supplier"] else [])
    return f"{esc(row['item'])} ({esc(', '.join(bits))})"


def history(row) -> list:
    """All entries of the same thing, oldest first."""
    same = [r for r in db.cost_rows(row["item"]) if key_of(r) == key_of(row)]
    return sorted(same, key=lambda r: (r["date"], r["id"]))


def margin(price: float, cost: float):
    return (price - cost) / price * 100 if price and price > 0.005 else None


# ------------------------------------------------------------------ detecting a rise

def detect(kind: str, entry_id: int):
    """Compare a just-saved entry with the previous one of the same thing. Returns an alert dict, or None."""
    if ALERT_PCT <= 0:
        return None
    row = db.get_cost_row(kind, entry_id)
    if not row:
        return None
    hist = history(row)
    if len(hist) < 2 or (hist[-1]["kind"], hist[-1]["id"]) != (kind, entry_id):
        return None            # nothing to compare with, or this isn't the newest entry (a back-dated one)
    prev = hist[-2]
    old, new = prev["cost"] or 0.0, row["cost"] or 0.0
    if old <= 0.005 or new <= old:
        return None
    pct = (new - old) / old * 100
    if pct < ALERT_PCT:
        return None
    return {"row": row, "prev": prev, "old": old, "new": new, "pct": pct}


def alert_text(a: dict) -> str:
    row, prev, old, new, pct = a["row"], a["prev"], a["old"], a["new"], a["pct"]
    lines = [f"📈 <b>Cost went up:</b> {label(row)}", "",
             f"Cost: {money(old)} → <b>{money(new)}</b>  (+{pct:.0f}%) — last bought at {money(old)} on {prev['date']}"]
    price = row["sold"]
    before, after = margin(price, old), margin(price, new)
    if before is not None:
        lines.append(f"On this {'sale' if row['kind'] == 'sale' else 'subscription'} (sold at {money(price)}) "
                     f"your margin falls from <b>{before:.0f}%</b> to <b>{after:.0f}%</b>.")
        if 0 < before < 100 and after < before:
            needed = math.ceil(new / (1 - before / 100))
            lines.append(f"To keep a {before:.0f}% margin you'd need to charge about <b>{money(needed)}</b>.")
    if new / old >= TYPO_RATIO:
        lines.append("⚠️ That's a very big jump — double-check it isn't a typo "
                     f"(/edit{'sale' if row['kind'] == 'sale' else 'sub'} {row['id']}).")
    lines.append(f"\n<i>{'Sale' if row['kind'] == 'sale' else 'Subscription'} #{row['id']}</i>")
    return "\n".join(lines)


def alert_keyboard(a: dict):
    row, new = a["row"], a["new"]
    product = db.find_product(row["kind"], row["item"])
    if product and abs((product["default_cost"] or 0) - new) > 0.005:
        return InlineKeyboardMarkup([[InlineKeyboardButton(
            f"📝 Update saved cost to {money(new)}", callback_data=f"cc:upd:{product['id']}:{int(round(new * 100))}")]])
    return None


# ------------------------------------------------------------------ queue: sent right after the person's confirmation

def queue(alert: dict) -> None:
    _pending.append(alert)


def clear_pending() -> None:
    _pending.clear()


async def send_pending(bot) -> None:
    """Message the owner about any cost rises found while saving (whoever saved the entry)."""
    alerts_to_send, owner_id = list(_pending), db.get_owner_chat_id()
    _pending.clear()
    if not owner_id:
        return
    for a in alerts_to_send:
        await bot.send_message(chat_id=owner_id, text=alert_text(a), parse_mode=ParseMode.HTML,
                               reply_markup=alert_keyboard(a))


async def update_cost_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """📝 Update saved cost — changes the product's default cost so new entries start from it."""
    if not await require_auth(update):
        return
    if not is_owner(update):
        await ack(update, "Only the owner can change saved costs.", alert=True)
        return
    _, _, pid, cents = update.callback_query.data.split(":")
    product, new = db.get_product(int(pid)), int(cents) / 100
    if not product:
        await ack(update, "That saved product no longer exists.", alert=True)
        return
    if abs((product["default_cost"] or 0) - new) < 0.005:
        await ack(update, "Already updated.", alert=True)
        return
    old = product["default_cost"] or 0
    db.update_product_cost(int(pid), new)
    await ack(update)
    try:
        await update.callback_query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    await reply_to(update, f"✅ Saved cost for <b>{esc(product['name'])}</b>: {money(old)} → {money(new)}. "
                           "New entries will start from it.")


# ------------------------------------------------------------------ /costs: every change in the last N days

def changes_since(days: int, today: date = None) -> list:
    """
    For each product/supplier/plan: the latest time its cost changed (if that was within `days`).
    [{row (the entry where the new cost first appeared), old, new, pct, price (latest selling price)}...]
    """
    today = today or date.today()
    cutoff = (today - timedelta(days=days)).isoformat()
    groups = {}
    for r in db.cost_rows():
        groups.setdefault(key_of(r), []).append(r)
    found = []
    for rows in groups.values():
        rows.sort(key=lambda r: (r["date"], r["id"]))
        change = None
        for i in range(len(rows) - 1, 0, -1):          # the most recent change point
            if abs((rows[i]["cost"] or 0) - (rows[i - 1]["cost"] or 0)) > 0.005:
                change = i
                break
        if change is None or rows[change]["date"] < cutoff:
            continue
        old, new = rows[change - 1]["cost"] or 0, rows[change]["cost"] or 0
        found.append({"row": rows[change], "old": old, "new": new,
                      "pct": ((new - old) / old * 100) if old > 0.005 else None, "price": rows[-1]["sold"]})
    return found


async def costs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_auth(update):
        return
    if not is_owner(update):
        await reply_to(update, "💹 Cost reports are owner-only.")
        return
    days = 90
    if context.args:
        if not context.args[0].isdigit() or not 1 <= int(context.args[0]) <= 730:
            await reply_to(update, "Usage: <code>/costs</code> or <code>/costs 30</code> (days, 1–730)")
            return
        days = int(context.args[0])
    found = changes_since(days)
    if not found:
        await reply_to(update, f"💹 No change in what you pay for any product in the last {days} days. "
                               "I'll message you the moment one goes up.")
        return
    ups = sorted([f for f in found if f["new"] > f["old"]], key=lambda f: -(f["pct"] if f["pct"] is not None else 1e9))
    downs = sorted([f for f in found if f["new"] < f["old"]], key=lambda f: f["pct"] if f["pct"] is not None else 0)

    def line(f):
        row = f["row"]
        pct = f"{f['pct']:+.0f}%" if f["pct"] is not None else "new"
        m_old, m_new = margin(f["price"], f["old"]), margin(f["price"], f["new"])
        extra = f" · margin {m_old:.0f}% → {m_new:.0f}%" if m_old is not None and f["price"] else ""
        return f"• {label(row)}: {money(f['old'])} → <b>{money(f['new'])}</b> ({pct}) since {row['date']}{extra}"

    lines = [f"💹 <b>Cost changes — last {days} days</b>", ""]
    if ups:
        lines += ["📈 <b>Gone up</b>"] + [line(f) for f in ups[:12]] + [""]
    if downs:
        lines += ["📉 <b>Gone down</b>"] + [line(f) for f in downs[:12]] + [""]
    lines.append("<i>Margins use your latest selling price. Alerts for rises of "
                 f"{ALERT_PCT:.0f}%+ come automatically.</i>" if ALERT_PCT > 0 else "<i>Automatic alerts are off (COST_ALERT_PCT=0).</i>")
    await reply_long(update, "\n".join(lines))
