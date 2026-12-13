"""
Expenses and month-end profit.

    /expense                log an expense (amount, category, note, date, repeat monthly?)
    /expenses [month]       the month's expenses, each with a 🗑 button
    /editexpense <id>       change any field
    /month [which]          the profit report: revenue, cost, gross profit, expenses, NET PROFIT (what you keep)
    /recurring              monthly expenses (rent, salary, tools…) that are added automatically
    /adreturn [period]      what each platform's ads brought in: sales, profit after the ads, cost per new customer

Net profit = gross profit (sales + subscriptions, the same figures as /monthly and /stats)
             - the month's expenses - what free trials cost you.
All of this is owner-only: expenses include things like salaries.
"""
import logging
import re
from datetime import date, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import alerts
import db
from helpers import ack, esc, is_owner, looks_like_ad, money, reply_long, reply_to, require_auth

logger = logging.getLogger(__name__)

MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august",
               "september", "october", "november", "december"]
OWNER_ONLY_TEXT = "💸 Expenses and profit reports are owner-only (they include things like salaries)."


# ------------------------------------------------------------------ months

def _ym(d: date) -> str:
    return d.strftime("%Y-%m")


def prev_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:])
    return _ym(date(y, m, 1) - timedelta(days=1))


def next_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:])
    return _ym(date(y + (m == 12), m % 12 + 1, 1))


def label(ym: str) -> str:
    return date(int(ym[:4]), int(ym[5:]), 1).strftime("%B %Y")


def parse_month(text: str, today: date) -> str:
    """'' / this / last / 2026-10 / 10-2026 / oct / october 2026  ->  'YYYY-MM'. Raises ValueError if unclear."""
    t = (text or "").strip().lower()
    if t in ("", "this", "current", "now"):
        return _ym(today)
    if t in ("last", "prev", "previous"):
        return prev_month(_ym(today))
    year = month = None
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})", t)
    if m:
        year, month = int(m.group(1)), int(m.group(2))
    else:
        m = re.fullmatch(r"(\d{1,2})[-/](\d{4})", t)
        if m:
            month, year = int(m.group(1)), int(m.group(2))
        else:
            m = re.fullmatch(r"([a-z]{3,9})\.?\s*(\d{2}|\d{4})?", t)
            if m:
                matches = [i for i, name in enumerate(MONTH_NAMES, 1) if name.startswith(m.group(1))]
                if len(matches) == 1:
                    month = matches[0]
                    if m.group(2):
                        year = int(m.group(2)) + (2000 if len(m.group(2)) == 2 else 0)
                    else:  # no year given: the most recent such month that has started
                        year = today.year if month <= today.month else today.year - 1
    if not year or not month or not 1 <= month <= 12 or not 2000 <= year <= 2100:
        raise ValueError("I couldn't read that month.")
    if (year, month) > (today.year, today.month):
        raise ValueError("That month hasn't started yet.")
    return f"{year:04d}-{month:02d}"


# ------------------------------------------------------------------ the report

def report_text(ym: str, today: date = None) -> str:
    today = today or date.today()
    r = db.month_report(ym)
    in_progress = ym == _ym(today)
    days_in_month = (date(int(ym[:4]) + (int(ym[5:]) == 12), int(ym[5:]) % 12 + 1, 1) - date(int(ym[:4]), int(ym[5:]), 1)).days
    title = f"📅 <b>{label(ym)}</b> — " + (f"so far (day {today.day} of {days_in_month})" if in_progress else "month-end report")
    if not r["has_data"]:
        return f"{title}\n\nNothing logged for this month yet."

    lines = [title, ""]
    lines.append(f"💰 <b>Revenue</b> (what you sold): {money(r['revenue'])}")
    lines.append(f"     {r['sales_n']} sale{'s' if r['sales_n'] != 1 else ''} · "
                 f"{r['subs_n']} subscription{'s' if r['subs_n'] != 1 else ''}")
    lines.append(f"🧾 Cost of what you sold: {money(r['goods_cost'])}")
    margin = f"  ({r['gross_profit'] / r['revenue'] * 100:.0f}% margin)" if r["revenue"] > 0.005 else ""
    lines.append(f"📈 <b>Gross profit</b>: {money(r['gross_profit'])}{margin}")
    lines.append("")

    lines.append(f"💸 <b>Expenses</b>: {money(r['expenses_total'])}" + (f"  ({r['expense_n']})" if r["expense_n"] else ""))
    for name, total, n in r["categories"][:8]:
        share = f" — {total / r['expenses_total'] * 100:.0f}%" if r["expenses_total"] > 0.005 else ""
        lines.append(f"     • {esc(name)}: {money(total)}{share}")
    if len(r["categories"]) > 8:
        rest = sum(total for _, total, _ in r["categories"][8:])
        lines.append(f"     • {len(r['categories']) - 8} more categories: {money(rest)}")
    if r["expense_n"] == 0:
        lines.append("     none logged yet — add them with /expense")
    if r["trial_cost"] > 0.005:
        lines.append(f"🧪 Free-trial costs: {money(r['trial_cost'])}  ({r['trial_n']} trial{'s' if r['trial_n'] != 1 else ''})")
    ads = db.ad_report(ym, ym)
    if ads["spend"]:
        ad_spend = sum(v["spend"] for v in ads["spend"].values())
        ad_sales = sum(ads["sold"].get(p, {"revenue": 0.0})["revenue"] for p in ads["spend"])
        lines.append(f"📣 Ads: {money(ad_spend)} → {money(ad_sales)} of sales on those platforms "
                     f"({ad_sales / ad_spend:.1f}×) — /adreturn")
    lines.append("")

    net = r["net_profit"]
    if net >= 0:
        lines.append(f"✅ <b>NET PROFIT{' so far' if in_progress else ''} — what you keep: {money(net)}</b>"
                     + (f"  ({net / r['revenue'] * 100:.0f}% of revenue)" if r["revenue"] > 0.005 else ""))
    else:
        lines.append(f"🔻 <b>NET LOSS{' so far' if in_progress else ''}: {money(net)}</b> — expenses are higher than your gross profit")

    prev_ym = prev_month(ym)
    p = db.month_report(prev_ym)
    if p["has_data"]:
        diff = net - p["net_profit"]
        prev_name = label(prev_ym).split()[0]
        if in_progress:
            lines.append(f"↔️ {prev_name} ended at {money(p['net_profit'])}")
        else:
            lines.append(f"{'↗️' if diff >= 0 else '↘️'} {money(abs(diff))} {'more' if diff >= 0 else 'less'} than {prev_name} ({money(p['net_profit'])})")

    lines.append("")
    cash = f"💵 Collected {money(r['collected'])}"
    if r["owed"] > 0.005:
        cash += f" · still owed to you {money(r['owed'])} (/dues)"
    lines.append(cash)
    return "\n".join(lines)


def month_keyboard(ym: str, today: date = None) -> InlineKeyboardMarkup:
    today = today or date.today()
    row = [InlineKeyboardButton(f"⬅️ {label(prev_month(ym)).split()[0]}", callback_data=f"mo:{prev_month(ym)}")]
    if ym < _ym(today):
        row.append(InlineKeyboardButton(f"{label(next_month(ym)).split()[0]} ➡️", callback_data=f"mo:{next_month(ym)}"))
    return InlineKeyboardMarkup([row, [InlineKeyboardButton("💸 This month's expenses", callback_data=f"mx:{ym}")]])


def month_to_date_line(today: date):
    """One line for the morning summary, or None if there's nothing yet this month."""
    r = db.month_report(_ym(today))
    if not (r["revenue"] > 0.005 or r["expenses_total"] > 0.005):
        return None
    costs = r["expenses_total"] + r["trial_cost"]
    return (f"📅 <b>This month so far:</b> revenue {money(r['revenue'])} · expenses {money(costs)} · "
            f"net {'profit' if r['net_profit'] >= 0 else 'loss'} <b>{money(r['net_profit'])}</b> — /month")


# ------------------------------------------------------------------ commands

async def _owner_only(update: Update) -> bool:
    if not await require_auth(update):
        return False
    if not is_owner(update):
        await ack(update, "Owner only", alert=True)
        await reply_to(update, OWNER_ONLY_TEXT)
        return False
    return True


async def month_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    today = date.today()
    try:
        ym = parse_month(" ".join(context.args or []), today)
    except ValueError as e:
        await reply_to(update, f"⚠️ {esc(e)}\nTry <code>/month</code>, <code>/month last</code>, "
                               "<code>/month 2026-10</code> or <code>/month oct</code>.")
        return
    await reply_long(update, report_text(ym, today), reply_markup=month_keyboard(ym, today))


async def month_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """⬅️ / ➡️ under a report."""
    if not await _owner_only(update):
        return
    await ack(update)
    ym = update.callback_query.data[3:]
    today = date.today()
    await reply_long(update, report_text(ym, today), reply_markup=month_keyboard(ym, today))


def _expense_line(r) -> str:
    note = f" — {esc(r['note'])}" if r.get("note") else ""
    again = " 🔁" if r.get("recurring_id") else ""
    plat = f" · 📣 {esc(r['platform'])}" if r.get("platform") else ""
    return f"• #{r['id']} {r['expense_date'][5:]} · <b>{esc(r['category'])}</b> {money(r['amount'])}{plat}{note}{again}"


async def _send_expenses(update: Update, ym: str):
    rows = [dict(r) for r in db.list_expenses(ym)]
    if not rows:
        await reply_to(update, f"No expenses logged for {label(ym)}. Add one with /expense.")
        return
    total = sum(r["amount"] for r in rows)
    lines = [f"💸 <b>Expenses — {label(ym)}</b>: {money(total)} ({len(rows)})", ""]
    lines += [_expense_line(r) for r in rows[:15]]
    if len(rows) > 15:
        lines.append(f"…and {len(rows) - 15} more")
    lines += ["", "✏️ <code>/editexpense &lt;id&gt;</code> to change one · 🔁 = added automatically every month"]
    buttons = [[InlineKeyboardButton(f"🗑 #{r['id']} {r['category'][:12]} {money(r['amount'])}", callback_data=f"ex:del:{r['id']}")]
               for r in rows[:8]]
    await reply_long(update, "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))


async def expenses_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    try:
        ym = parse_month(" ".join(context.args or []), date.today())
    except ValueError as e:
        await reply_to(update, f"⚠️ {esc(e)} Try <code>/expenses</code>, <code>/expenses last</code> or <code>/expenses 2026-10</code>.")
        return
    await _send_expenses(update, ym)


async def month_expenses_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    await ack(update)
    await _send_expenses(update, update.callback_query.data[3:])


async def delexpense_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    if not context.args or not context.args[0].isdigit():
        await reply_to(update, "Usage: <code>/delexpense &lt;id&gt;</code> (see IDs in /expenses)")
        return
    row = db.delete_expense(int(context.args[0]))
    await reply_to(update, f"🗑 Deleted expense #{row['id']}: {esc(row['category'])} {money(row['amount'])} "
                           f"({row['expense_date']})." if row else f"No expense with ID {context.args[0]}.")


async def expense_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ex:del:<id> asks, ex:yes:<id> deletes, ex:no keeps."""
    if not await _owner_only(update):
        return
    parts = update.callback_query.data.split(":")
    action = parts[1]
    if action == "no":
        await ack(update)
        await reply_to(update, "👍 Kept.")
        return
    expense_id = int(parts[2])
    row = db.get_entry("expense", expense_id)
    if not row:
        await ack(update, "That expense is already gone.", alert=True)
        return
    await ack(update)
    if action == "del":
        await reply_to(
            update, f"Delete expense #{expense_id} — <b>{esc(row['category'])}</b> {money(row['amount'])} on {row['expense_date']}?",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🗑 Yes, delete", callback_data=f"ex:yes:{expense_id}"),
                                                InlineKeyboardButton("Keep it", callback_data="ex:no")]]),
        )
        return
    db.delete_expense(expense_id)
    try:
        await update.callback_query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    await reply_to(update, f"🗑 Deleted expense #{expense_id}: {esc(row['category'])} {money(row['amount'])}.")


# ------------------------------------------------------------------ ad return

_ICONS = {"whatsapp": "📱", "telegram": "✈️", "instagram": "📸"}


def ad_period(text: str, today: date):
    """'' / 3m / last / 2026-10 / oct ... -> (from_ym, to_ym, title). Default: the last 3 months (ads take time to pay off)."""
    t = (text or "").strip().lower() or "3m"
    m = re.fullmatch(r"(\d{1,2})m", t)
    if m:
        n = int(m.group(1))
        if not 1 <= n <= 24:
            raise ValueError("Use between 1m and 24m (for example 3m).")
        to = _ym(today)
        frm = to
        for _ in range(n - 1):
            frm = prev_month(frm)
        return frm, to, (f"last {n} months ({label(frm)} – {label(to)})" if n > 1 else f"{label(to)} so far")
    ym = parse_month(t, today)
    return ym, ym, label(ym)


def ad_report_text(from_ym: str, to_ym: str, title: str) -> str:
    r = db.ad_report(from_ym, to_ym)
    rows = []
    for p in set(r["spend"]) | set(r["sold"]):
        sp, sd = r["spend"].get(p), r["sold"].get(p)
        rows.append({"name": (sp or sd)["name"], "spend": sp["spend"] if sp else 0.0,
                     "revenue": sd["revenue"] if sd else 0.0, "profit": sd["profit"] if sd else 0.0,
                     "n": sd["n"] if sd else 0, "new": r["new_customers"].get(p, 0)})
    with_ads = sorted([x for x in rows if x["spend"] > 0.005], key=lambda x: (-x["spend"], x["name"].lower()))
    organic = sorted([x for x in rows if x["spend"] <= 0.005], key=lambda x: (-x["revenue"], x["name"].lower()))

    lines = [f"📣 <b>Ad return — {title}</b>", ""]
    if not with_ads:
        lines.append("No ad spend tagged with a platform in this period.")
        lines.append("Log ads with /expense (category <b>Ads</b>) and pick the platform — then I can show what they brought in.")
        lines.append("")
    for x in with_ads:
        after = x["profit"] - x["spend"]
        roas = x["revenue"] / x["spend"]
        lines.append(f"{_ICONS.get(x['name'].lower(), '🌐')} <b>{esc(x['name'])}</b> — ads {money(x['spend'])}")
        lines.append(f"   Sales on {esc(x['name'])}: {money(x['revenue'])} ({x['n']} order{'s' if x['n'] != 1 else ''}) → <b>{roas:.1f}×</b> the ad spend")
        lines.append(f"   Gross profit {money(x['profit'])} − ads {money(x['spend'])} = <b>{money(after)}</b>  ({after / x['spend'] * 100:+.0f}% return)")
        if x["new"]:
            lines.append(f"   New customers: <b>{x['new']}</b> → {money(x['spend'] / x['new'])} per new customer")
        else:
            lines.append("   New customers: 0")
        if x["revenue"] <= 0.005:
            lines.append("   🔻 Nothing sold on this platform in this period yet")
        elif after >= 0.005:
            lines.append("   ✅ Paying for itself")
        else:
            lines.append("   🔻 Not paying back yet — the ads cost more than the profit they brought")
        if x["new"] < 3:
            lines.append(f"   <i>Only {x['new']} new customer{'s' if x['new'] != 1 else ''} so far — too early to be sure.</i>")
        lines.append("")
    if len(with_ads) > 1:
        spend = sum(x["spend"] for x in with_ads)
        rev = sum(x["revenue"] for x in with_ads)
        profit = sum(x["profit"] for x in with_ads)
        lines.append(f"<b>All ads:</b> {money(spend)} → {money(rev)} of sales ({rev / spend:.1f}×), "
                     f"profit after ads {money(profit - spend)}")
        lines.append("")
    if organic:
        lines.append("🌱 <b>Sales with no ad spend</b>")
        lines += [f"   • {esc(x['name'])}: {money(x['revenue'])} (gross profit {money(x['profit'])})" for x in organic[:6]]
        lines.append("")

    untagged = [(c, a) for c, a in r["untagged"] if looks_like_ad(c)]
    if untagged:
        names = ", ".join(sorted({esc(c) for c, _ in untagged}))
        lines.append(f"ℹ️ {money(sum(a for _, a in untagged))} of ad-like spend ({names}) has no platform, so it isn't counted above — "
                     "set one with /editexpense.")
    if r["no_platform"]["n"]:
        lines.append(f"ℹ️ {r['no_platform']['n']} order{'s' if r['no_platform']['n'] != 1 else ''} "
                     f"({money(r['no_platform']['revenue'])}) have no platform recorded, so they aren't counted above.")
    lines.append("<i>Ad spend is matched with sales bought on the same platform in the same period. Ads can take weeks to pay off, "
                 "so judge over 2–3 months (/adreturn 3m). If ads on one platform send people to buy on another, tag the ad "
                 "with where they buy.</i>")
    return "\n".join(lines)


async def adreturn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    try:
        frm, to, title = ad_period(" ".join(context.args or []), date.today())
    except ValueError as e:
        await reply_to(update, f"⚠️ {esc(e)} Try <code>/adreturn</code> (last 3 months), <code>/adreturn 1m</code>, "
                               "<code>/adreturn 6m</code>, <code>/adreturn last</code> or <code>/adreturn 2026-10</code>.")
        return
    await reply_long(update, ad_report_text(frm, to, title))


# ------------------------------------------------------------------ recurring

def next_due(template, today: date) -> date:
    """When this monthly expense will next be added: this month if it hasn't been yet, else next month."""
    y, m = today.year, today.month
    if template["last_month"] == _ym(today):
        y, m = (y + (m == 12), m % 12 + 1)
    return db.recurring_due_date(template, y, m)


async def recurring_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    rows = [dict(r) for r in db.list_recurring()]
    if not rows:
        await reply_to(update, "🔁 No monthly expenses yet.\nWhen you add an expense with /expense, choose "
                               "<b>Every month</b> and it will be added automatically (rent, salaries, tools…).")
        return
    today = date.today()
    lines = ["🔁 <b>Monthly expenses</b> (added automatically)", ""]
    total = 0.0
    for t in rows:
        total += t["amount"]
        note = f" — {esc(t['note'])}" if t.get("note") else ""
        lines.append(f"• #{t['id']} <b>{esc(t['category'])}</b> {money(t['amount'])}{note} · day {t['day_of_month']} · next {next_due(t, today).isoformat()}")
    lines += ["", f"≈ {money(total)} every month"]
    buttons = [[InlineKeyboardButton(f"🛑 Stop #{t['id']} {t['category'][:14]}", callback_data=f"rx:stop:{t['id']}")] for t in rows[:8]]
    await reply_to(update, "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))


async def recurring_stop_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _owner_only(update):
        return
    row = db.stop_recurring(int(update.callback_query.data.split(":")[2]))
    if not row:
        await ack(update, "Already stopped.", alert=True)
        return
    await ack(update)
    try:
        await update.callback_query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    await reply_to(update, f"🛑 Stopped: {esc(row['category'])} {money(row['amount'])} will no longer be added every month. "
                           "Past months stay as they are.")


# ------------------------------------------------------------------ daily job

async def run_daily(bot, today: date) -> None:
    """Add recurring expenses that fell due; on a new month, send last month's result (once)."""
    owner_id = db.get_owner_chat_id()
    created = db.post_due_recurring(today)
    if created and owner_id:
        lines = ["🔁 <b>Monthly expenses added</b>", ""]
        lines += [f"• {esc(c['category'])} {money(c['amount'])} ({c['date']})" + (f" — {esc(c['note'])}" if c["note"] else "")
                  for c in created]
        await bot.send_message(chat_id=owner_id, text="\n".join(lines), parse_mode=ParseMode.HTML)

    prev_ym = prev_month(_ym(today))
    last = db.get_setting("last_month_report")
    if last is None:
        db.set_setting("last_month_report", prev_ym)   # first run ever: don't send an old report out of the blue
        return
    if last < prev_ym:
        if owner_id and db.month_report(prev_ym)["has_data"]:
            await bot.send_message(
                chat_id=owner_id, parse_mode=ParseMode.HTML,
                text="🗓 <b>Last month's result</b>\n\n" + report_text(prev_ym, today),
                reply_markup=month_keyboard(prev_ym, today),
            )
        db.set_setting("last_month_report", prev_ym)   # only after it was sent, so a failure is retried tomorrow


async def daily_job(context: ContextTypes.DEFAULT_TYPE):
    try:
        await run_daily(context.bot, date.today())
    except Exception as e:
        await alerts.report(e, "Expenses daily job")
