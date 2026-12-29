"""
Personal spending (owner only). Kept in its own tables, so it never changes business profit.

    /spend 250 food [note]   log a spend (today)
    /budget food 5000        set a monthly limit (0 removes it); /budget lists them
    /myspends [month]        totals by category, what is left, and recent entries
    /delspend <id>           delete a wrong entry
    /spend 250               then tap a category button
    /week                    last 7 days compared with the 7 before (also sent on Sundays)
    /goal phone 20000        set a savings goal (0 removes it)
    /save phone 500          add money you saved towards it
    /goals                   progress on each goal
A daily job reminds the owner if nothing was logged that day.
"""
import calendar
import io
import logging
import math
from datetime import date, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import alerts
import db
import finance
from helpers import ack, esc, is_owner, money, reply_long, reply_to, require_auth


CATEGORIES = ("food", "eatingout", "travel", "shopping", "bills", "health", "other")
_tapped = set()  # button messages already used, so a double tap logs only once


async def _owner(update: Update) -> bool:
    if not await require_auth(update):
        return False
    if not is_owner(update):
        await reply_to(update, "🔒 Personal spending is private to the owner.")
        return False
    return True


def _amount(text: str, allow_zero=False) -> float:
    n = float(text.replace(",", "").replace("₹", ""))
    if not math.isfinite(n) or n < 0 or (n == 0 and not allow_zero):
        raise ValueError
    return round(n, 2)


def _status(spent: float, limit: float, today: date = None) -> str:
    pct = f"{spent * 100 / limit:.0f}%"
    if spent > limit:
        return f"🔴 {pct} used, over by {money(spent - limit)}"
    icon = "🟡" if spent >= 0.8 * limit else "🟢"
    text = f"{icon} {pct} used, {money(limit - spent)} left"
    if today and limit > spent:  # safe to spend: what is left, shared over the remaining days (today included)
        days = calendar.monthrange(today.year, today.month)[1] - today.day + 1
        text += f" (about {money((limit - spent) / days)} a day)"
    return text


def _log(amount: float, category: str, note=None) -> str:
    today = date.today()
    spend_id = db.add_personal_spend(today.isoformat(), amount, category, note)
    spent = sum(r["amount"] for r in db.list_personal_spends(today.strftime("%Y-%m")) if r["category"] == category)
    text = f"✅ #{spend_id}: {money(amount)} on {esc(category)}.\nThis month: {money(spent)}"
    limit = db.personal_budgets().get(category)
    if limit:
        text += f" of {money(limit)}\n{_status(spent, limit, today)}"
    return text


async def spend_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    args = context.args or []
    try:
        amount = _amount(args[0])
    except (IndexError, ValueError):
        await reply_to(update, "Use: <code>/spend 250 food</code>, or <code>/spend 250</code> and tap a category.")
        return
    if len(args) == 1:
        names = list(CATEGORIES) + [c for c in db.personal_budgets() if c not in CATEGORIES]
        buttons = [InlineKeyboardButton(c.title(), callback_data=f"ps:{amount}:{c}") for c in names
                   if len(f"ps:{amount}:{c}".encode()) <= 64]  # Telegram's limit for button data
        await reply_to(update, f"{money(amount)} on what?", reply_markup=InlineKeyboardMarkup(
            [buttons[i:i + 3] for i in range(0, len(buttons), 3)]))
        return
    await reply_to(update, _log(amount, args[1].lower()[:30], " ".join(args[2:])[:100] or None))


async def spend_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    query = update.callback_query
    await ack(update)
    key = (query.message.chat.id, query.message.message_id)
    if key in _tapped:
        return
    _tapped.add(key)
    _, amount, category = query.data.split(":", 2)
    await query.edit_message_text(_log(float(amount), category), parse_mode=ParseMode.HTML)


async def budget_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    args = context.args or []
    if not args:
        lines = [f"• {esc(c)}: {money(v)}" for c, v in db.personal_budgets().items()]
        await reply_long(update, "\n".join(["<b>Monthly limits</b>"] + lines) if lines
                         else "No limits yet. Set one: <code>/budget food 5000</code>")
        return
    try:
        category, limit = args[0].lower()[:30], _amount(args[1], allow_zero=True)
    except (IndexError, ValueError):
        await reply_to(update, "Use: <code>/budget food 5000</code> (0 removes the limit).")
        return
    db.set_personal_budget(category, limit)
    await reply_to(update, f"🎯 {esc(category)}: limit {money(limit)} a month." if limit
                   else f"Limit removed for {esc(category)}.")


async def myspends_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    try:
        ym = finance.parse_month(" ".join(context.args or []), date.today())
    except ValueError as e:
        await reply_to(update, f"⚠️ {esc(e)} Try <code>/myspends last</code>.")
        return
    rows, budgets, totals = db.list_personal_spends(ym), db.personal_budgets(), {}
    for r in rows:
        totals[r["category"]] = totals.get(r["category"], 0) + r["amount"]
    lines = [f"👛 <b>Personal spending — {finance.label(ym)}</b>", f"Total: <b>{money(sum(totals.values()))}</b>", ""]
    for category in sorted(set(totals) | set(budgets), key=lambda c: -totals.get(c, 0)):
        line = f"• {esc(category)}: {money(totals.get(category, 0))}"
        if category in budgets:
            line += f" — {_status(totals.get(category, 0), budgets[category],
                                        date.today() if ym == date.today().strftime("%Y-%m") else None)}"
        lines.append(line)
    if rows:
        lines += ["", "<b>Latest entries</b>"] + [
            f"#{r['id']} · {r['spend_date']} · {esc(r['category'])} · {money(r['amount'])}"
            + (f" · {esc(r['note'])}" if r["note"] else "") for r in rows[:10]]
    await reply_long(update, "\n".join(lines))


async def delspend_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    arg = (context.args or [""])[0].lstrip("#")
    if not (arg.isdecimal() and len(arg) < 10):
        await reply_to(update, "Use: <code>/delspend 12</code> (ids are shown in /myspends).")
        return
    await reply_to(update, f"🗑 Deleted #{arg}." if db.delete_personal_spend(int(arg)) else f"No entry #{arg}.")


def week_text(today: date) -> str:
    start, before = today - timedelta(days=6), today - timedelta(days=13)
    this, last = {}, 0
    for r in db.personal_spends_between(before.isoformat(), today.isoformat()):
        if r["spend_date"] >= start.isoformat():
            this[r["category"]] = this.get(r["category"], 0) + r["amount"]
        else:
            last += r["amount"]
    total = sum(this.values())
    diff = total - last
    change = "same as" if abs(diff) < 0.005 else f"{money(abs(diff))} {'more' if diff > 0 else 'less'} than"
    return "\n".join([f"📅 <b>Last 7 days: {money(total)}</b>", f"That is {change} the 7 days before."]
                     + [f"• {esc(c)}: {money(v)}" for c, v in sorted(this.items(), key=lambda x: -x[1])])


async def week_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _owner(update):
        await reply_long(update, week_text(date.today()))


def wants() -> list:
    saved = db.get_setting_value("personal_wants")
    return saved.split() if saved else ["eatingout", "shopping", "entertainment"]


def streak_text(today: date) -> str:
    first = db.first_personal_spend_date()
    if not first:
        return "🔥 Log your first spend and the streak starts counting."
    names, first = wants(), date.fromisoformat(first)
    days = {r["spend_date"] for r in db.personal_spends_between(first.isoformat(), today.isoformat())
            if r["category"] in names}
    run = best = 0
    for n in range((today - first).days + 1):
        run = 0 if (first + timedelta(days=n)).isoformat() in days else run + 1
        best = max(best, run)
    return (f"🔥 No-spend streak: <b>{run} day{'' if run == 1 else 's'}</b> (best {best}).\n"
            f"Wants: {esc(', '.join(names))}. Days with nothing logged count as no-spend.")


async def streak_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _owner(update):
        await reply_to(update, streak_text(date.today()))


async def wants_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    if context.args:
        db.set_setting_value("personal_wants", " ".join(a.lower()[:30] for a in context.args[:15]))
    await reply_to(update, f"Wants: {esc(', '.join(wants()))}\nChange: <code>/wants eatingout shopping</code>")


def _totals(ym: str) -> dict:
    totals = {}
    for r in db.list_personal_spends(ym):
        totals[r["category"]] = totals.get(r["category"], 0) + r["amount"]
    return totals


def report(ym: str):
    """(caption, PNG bytes) for a month compared with the one before, or (text, None) if both are empty."""
    before = finance.prev_month(ym)
    now, old = _totals(ym), _totals(before)
    if not now and not old:
        return f"No personal spending logged for {finance.label(ym)}.", None
    from matplotlib.figure import Figure  # imported here so the bot still starts if it is missing
    names = sorted(set(now) | set(old), key=lambda c: now.get(c, 0))
    fig = Figure(figsize=(8, max(3, 0.6 * len(names) + 1)))
    ax = fig.subplots()
    ys = range(len(names))
    ax.barh([y + 0.2 for y in ys], [now.get(c, 0) for c in names], 0.4, label=finance.label(ym))
    ax.barh([y - 0.2 for y in ys], [old.get(c, 0) for c in names], 0.4, label=finance.label(before), color="#bbbbbb")
    ax.set_yticks(list(ys), names)
    ax.legend()
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130)
    caption = (f"📊 {finance.label(ym)}: {money(sum(now.values()))}\n"
               f"{finance.label(before)}: {money(sum(old.values()))}")
    return caption, buf.getvalue()


async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    try:
        ym = finance.parse_month(" ".join(context.args or []), date.today())
    except ValueError as e:
        await reply_to(update, f"⚠️ {esc(e)} Try <code>/myreport last</code>.")
        return
    caption, png = report(ym)
    if png is None:
        await reply_to(update, caption)
    else:
        await update.message.reply_photo(png, caption=caption)


async def run_daily(bot, today: date):
    owner = db.get_owner_chat_id()
    if owner is None:
        return
    day = today.isoformat()
    if not db.personal_spends_between(day, day):
        await bot.send_message(int(owner), "👛 Nothing logged today. Spent anything? Send /spend 250")
    if today.weekday() == 6:  # Sunday
        await bot.send_message(int(owner), week_text(today), parse_mode=ParseMode.HTML)
    if today.day == 1:  # last month's chart
        caption, png = report(finance.prev_month(today.strftime("%Y-%m")))
        if png:
            await bot.send_photo(int(owner), png, caption=caption)


async def daily_job(context: ContextTypes.DEFAULT_TYPE):
    try:
        await run_daily(context.bot, date.today())
    except Exception as e:
        await alerts.report(e, "Personal spending daily job")


def _goal_line(g) -> str:
    saved, target = g["saved"], g["target"]
    if saved >= target:
        return f"🎉 {esc(g['name'])}: {money(saved)} of {money(target)}, goal reached"
    return f"🎯 {esc(g['name'])}: {money(saved)} of {money(target)} ({int(saved * 100 // target)}%), {money(target - saved)} to go"


async def goal_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    args = context.args or []
    try:
        name, target = args[0].lower()[:30], _amount(args[1], allow_zero=True)
    except (IndexError, ValueError):
        await reply_to(update, "Use: <code>/goal phone 20000</code> (0 removes the goal).")
        return
    db.set_personal_goal(name, target)
    await reply_to(update, _goal_line(db.personal_goals()[name]) if target else f"Goal removed: {esc(name)}.")


async def save_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner(update):
        return
    args = context.args or []
    try:
        name, amount = args[0].lower()[:30], _amount(args[1])
    except (IndexError, ValueError):
        await reply_to(update, "Use: <code>/save phone 500</code>")
        return
    if not db.add_personal_saving(name, amount):
        await reply_to(update, f"No goal called {esc(name)}. Set it first: <code>/goal {esc(name)} 20000</code>")
        return
    await reply_to(update, _goal_line(db.personal_goals()[name]))


async def goals_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _owner(update):
        goals = db.personal_goals().values()
        await reply_long(update, "\n".join(map(_goal_line, goals)) if goals
                         else "No goals yet. Set one: <code>/goal phone 20000</code>")
