"""Expenses, recurring expenses and the month-end net-profit report."""
from tests.harness import *

THIS = TODAY.strftime("%Y-%m")
B = finance.prev_month(THIS)          # last month
A = finance.prev_month(B)             # the month before
day = lambda ym, d=10: datetime.date.fromisoformat(f"{ym}-{d:02d}")
exp = lambda r: dict(db.get_entry("expense", r))


async def add_expense_via_flow(amount, category_tap=None, category_text=None, note=None, when="today", repeat="once", u=OWNER):
    await send("/expense", u); await send(str(amount), u)
    r = await (tap(f"f:exp_category:{category_tap}", u) if category_tap else send(category_text, u))
    if "Which platform do customers" in alltext(r):      # ad-like categories also ask which platform
        await tap("f:exp_platform:skip", u)
    await (send(note, u) if note else tap("f:exp_note:skip", u))
    await (tap("f:exp_date:today", u) if when == "today" else send(when, u))
    review = await tap(f"f:exp_repeat:{repeat}", u)
    saved = await tap("cf:expense:save", u)
    return review, saved


async def run():
    # =============================================================== recurring expenses (date logic, far-future dates so
    # they can't mix with real months)
    t1 = db.add_recurring(500, "Tools", "SaaS", 15, "2031-10", "t")
    db.add_recurring(2000, "Rent", None, 31, "2031-01", "t")
    t3 = db.add_recurring(99, "Old", None, 1, "2031-10", "t"); db.stop_recurring(t3)
    check("not added before its day", db.post_due_recurring(datetime.date(2031, 11, 14)) == [])
    made = db.post_due_recurring(datetime.date(2031, 11, 15))
    check("added on its day, dated that day", any(c["category"] == "Tools" and c["date"] == "2031-11-15" for c in made))
    check("never added twice in a month", db.post_due_recurring(datetime.date(2031, 11, 20)) == [])
    late = db.post_due_recurring(datetime.date(2031, 12, 20))
    check("if the bot missed the day, it catches up within the month (dated the day it was due)", any(c["category"] == "Tools" and c["date"] == "2031-12-15" for c in late))
    feb = [c for c in db.post_due_recurring(datetime.date(2031, 2, 28)) if c["category"] == "Rent"]
    check("a 31st template lands on the last day of a short month", feb and feb[0]["date"] == "2031-02-28")
    check("a stopped template is never added", all(c["category"] != "Old" for c in db.post_due_recurring(datetime.date(2031, 12, 25))))
    check("generated expenses point back at their template", exp(db.list_expenses("2031-11")[0]["id"])["recurring_id"] == t1)

    # the daily job tells the owner, and sends last month's report exactly once
    with db.get_conn() as c:
        c.execute("DELETE FROM settings WHERE key='last_month_report'"); c.execute("UPDATE recurring_expenses SET last_month='2031-10' WHERE id=%s", (t1,)); c.commit()
    SENT.clear(); await finance.run_daily(app.bot, datetime.date(2031, 11, 15))
    n = [t for c, t, _ in SENT if c == 1]
    check("daily job: owner told which monthly expenses were added", any("Monthly expenses added" in t and "Tools" in t for t in n))
    check("first ever run does NOT send an old report out of the blue", not any("Last month's result" in t for t in n))
    SENT.clear(); await finance.run_daily(app.bot, datetime.date(2031, 12, 1))
    n = [t for c, t, _ in SENT if c == 1]
    check("on the 1st: last month's result is sent", any("Last month's result" in t and "November 2031" in t and "Tools" in t for t in n))
    SENT.clear(); await finance.run_daily(app.bot, datetime.date(2031, 12, 1)); check("...and only once", not [1 for c, t, _ in SENT if "Last month's result" in t])
    real = db.post_due_recurring
    def boom(*a, **k): raise RuntimeError("db hiccup")
    db.post_due_recurring = boom; ALERTS.clear(); await finance.daily_job(ctx); db.post_due_recurring = real
    check("a failing daily job alerts the owner instead of dying silently", len(ALERTS) == 1)
    with db.get_conn() as c:   # clean up the synthetic data
        c.execute("DELETE FROM expenses WHERE LEFT(expense_date,4)='2031'"); c.execute("DELETE FROM recurring_expenses"); c.commit()

    # =============================================================== /expense flow
    r = await send("/expense", STAFF); check("staff can't add expenses (owner only)", "owner" in alltext(r).lower() and not db.list_expenses(THIS))
    await send("/expense")
    for bad in ("abc", "0", "-5", "12abc"):
        r = await send(bad); check(f"amount {bad!r} refused", "digits only" in alltext(r) or "more than zero" in alltext(r) or "negative" in alltext(r))
    r = await send("1,500.50"); check("amount accepts commas / decimals, then asks the category", "kind of expense" in alltext(r) and "Ads" in buttons(r) and "Rent" in buttons(r))
    r = await tap("f:exp_category:c0"); check("an ad category (Ads) asks which platform", "Which platform do customers" in alltext(r))
    r = await tap("f:exp_platform:skip"); check("then an optional note", "optional" in alltext(r))
    r = await tap("f:exp_note:skip"); r = await send("2099-01-01"); check("a future date is refused", "future" in alltext(r))
    r = await tap("f:exp_date:yesterday"); check("Yesterday button works, then asks about repeating", "every month" in alltext(r).lower())
    r = await tap("f:exp_repeat:once"); t = alltext(r)
    check("review shows amount, category, date", "1,500.50" in t and "Ads" in t and (TODAY - datetime.timedelta(days=1)).isoformat() in t and "just this once" in t)
    r = await tap("cf:expense:save"); check("saved", "saved" in alltext(r) and "/month" in alltext(r))
    row = dict(db.list_all_expenses()[-1]); check("stored correctly", row["amount"] == 1500.5 and row["category"] == "Ads" and row["note"] is None and row["expense_date"] == (TODAY - datetime.timedelta(days=1)).isoformat())
    db.delete_expense(row["id"])

    # custom category + one spelling per category
    await add_expense_via_flow(40, category_text="packaging", note="boxes")
    await add_expense_via_flow(60, category_text="PACKAGING")
    check("typing a category in other capitals reuses the existing spelling", [c for c in {e["category"] for e in db.list_all_expenses()}] == ["packaging"])
    await send("/expense"); r = await send("5")
    check("your own categories appear as buttons next time (most used first)", "packaging" in buttons(r))
    await send("/cancel")
    with db.get_conn() as c: c.execute("DELETE FROM expenses"); c.commit()

    # duplicates
    await add_expense_via_flow(250, category_tap="c0", when=day(B).isoformat())      # Ads 250 on B-10
    review, saved = await add_expense_via_flow(250, category_tap="c0", when=day(B).isoformat())
    check("same amount + category + date -> duplicate warning, not saved", "looks like a duplicate" in alltext(saved) and len(db.list_expenses(B)) == 1)
    r = await tap("cf:expense:force"); check("Save anyway works", len(db.list_expenses(B)) == 2)
    db.delete_expense(db.list_expenses(B)[0]["id"])

    # =============================================================== the month-end report -- numbers checked by hand
    # month A:  one sale 2000 (cost 500)  + Ads 300                       -> net 1,200
    db.add_sale("Setup", "Cust A", 2000.0, 500.0, logged_by="t", sale_date=day(A))
    db.add_expense(300.0, "Ads", None, day(A), "t")
    # month B:  sales 1000 (cost 600) and 500 (cost 200, only 200 paid), subscription 800 (cost 500)
    #           expenses Ads 250 (already added above) + Rent 1000 + Tools 150;  a free trial that cost 50
    db.add_sale("Pen", "Cust B1", 1000.0, 600.0, logged_by="t", sale_date=day(B))
    db.add_sale("Mug", "Cust B2", 500.0, 200.0, logged_by="t", sale_date=day(B), amount_paid=200.0)
    db.add_subscription("Cust B3", "Netflix", 800.0, 500.0, day(B), 30, logged_by="t")
    db.add_expense(1000.0, "Rent", "shop", day(B), "t"); db.add_expense(150.0, "Tools", None, day(B), "t")
    db.add_trial("Trialist", "Spotify", 7, start=day(B), cost_price=50.0)

    r = await send("/month last"); t = alltext(r)
    check("revenue 2,300 · cost of goods 1,300 · gross profit 1,000", "2,300.00" in t and "1,300.00" in t and "<b>Gross profit</b>: 1,000.00" in t)
    check("margin shown (1000/2300 = 43%)", "43% margin" in t)
    check("2 sales + 1 subscription counted", "2 sales" in t and "1 subscription" in t)
    check("expenses 1,400 split by category with shares", "<b>Expenses</b>: 1,400.00" in t and "Rent: 1,000.00 — 71%" in t and "Ads: 250.00 — 18%" in t and "Tools: 150.00 — 11%" in t)
    check("free-trial cost 50 is counted as a cost", "Free-trial costs: 50.00" in t)
    check("NET = 1,000 - 1,400 - 50 = a loss of -450, said plainly", "NET LOSS" in t and "-450.00" in t)
    check("compared with the month before (net 1,200 -> 1,650 less)", "1,650.00 less than" in t and "1,200.00" in t)
    check("cash view: collected 2,000, still owed 300", "Collected 2,000.00" in t and "still owed to you 300.00" in t)
    check("month-end report has ⬅️ / ➡️ / expenses buttons", any("⬅️" in b for b in buttons(r)) and any("➡️" in b for b in buttons(r)) and any("expenses" in b.lower() for b in buttons(r)))
    r = await send(f"/month {A}"); t = alltext(r); check("an older month: net 1,200 and no 'less than' (nothing before it)", "1,200.00" in t and "NET PROFIT — what you keep: 1,200.00" in t and "less than" not in t)
    r = await tap(f"mo:{B}"); check("the ⬅️/➡️ buttons open that month", "Rent: 1,000.00" in alltext(r))
    r = await tap(f"mx:{B}"); check("the 'expenses' button lists them", "Expenses — " in alltext(r) and "Rent" in alltext(r))
    month_name = finance.label(B).split()[0][:3].lower()
    r = await send(f"/month {month_name}"); check("a month name works (/month " + month_name + ")", "Rent: 1,000.00" in alltext(r))
    r = await send(f"/month {B[5:]}-{B[:4]}"); check("MM-YYYY works", "Rent: 1,000.00" in alltext(r))
    r = await send("/month xyz"); check("nonsense is explained, with examples", "read that month" in alltext(r) and "/month last" in alltext(r))
    r = await send("/month 2099-01"); check("a future month is refused", "started yet" in alltext(r))
    r = await send("/month 2001-03"); check("an empty month says so", "Nothing logged" in alltext(r))
    r = await send("/month", STAFF); check("staff can't see the report", "owner-only" in alltext(r) and "Gross profit" not in alltext(r))

    # this month so far (in progress): sale 1000 cost 400, expense 200 -> net 400
    db.add_sale("Today", "Cust T", 1000.0, 400.0, logged_by="t", sale_date=TODAY); db.add_expense(200.0, "Ads", "now", TODAY, "t")
    r = await send("/month"); t = alltext(r)
    check("current month is labelled 'so far' with its day count", "so far (day" in t and "NET PROFIT so far" in t and "400.00" in t)
    check("no ➡️ button on the current month", not any("➡️" in b for b in buttons(r)))
    check("it says how last month ended", "ended at -450.00" in t)

    # =============================================================== /monthly, /summary, exports, backup
    r = await send("/monthly 24"); t = alltext(r)
    check("/monthly (owner) shows net after expenses per month", f"{B} — net <b>-450.00</b> (gross 1000.00 − expenses 1450.00)" in t)
    r = await send("/monthly 24", STAFF); t = alltext(r); check("/monthly for staff stays gross-only (no expenses)", "net" not in t.lower() and "expenses" not in t.lower() and f"{B}" in t)
    r = await send(f"/monthly {B}"); check("/monthly <month> shows the full report to the owner", "NET LOSS" in alltext(r))
    r = await send("/summary"); check("owner's /summary has the month-so-far line", "This month so far" in alltext(r) and "net profit" in alltext(r))
    r = await send("/summary", STAFF); check("staff's /summary has no expense figures", "This month so far" not in alltext(r))
    docs = {}
    async def fake_doc(update, document, caption=None, **kw): docs[caption] = document.input_file_content.decode()
    main.reply_document_to = fake_doc
    await send("/export"); check("owner's /export includes expenses.csv with the data", "💸 Expenses export" in docs and "Rent" in docs["💸 Expenses export"] and len(docs) == 3)
    docs.clear(); await send("/export", STAFF); check("staff's /export has no expenses file", "💸 Expenses export" not in docs and len(docs) == 2)
    bk = db.full_backup_dict(); check("/backup includes expenses + monthly templates", len(bk["expenses"]) >= 5 and "recurring_expenses" in bk)

    # =============================================================== /expenses list, delete, edit
    r = await send(f"/expenses {B}"); t = alltext(r)
    check("/expenses lists the month with ids, total and delete buttons", "1,400.00" in t and "Rent" in t and any(b.startswith("🗑") for b in buttons(r)))
    rent_id = [e["id"] for e in db.list_expenses(B) if e["category"] == "Rent"][0]
    r = await tap(f"ex:del:{rent_id}"); check("🗑 asks before deleting", "Delete expense" in alltext(r) and "Yes, delete" in " ".join(buttons(r)) and db.get_entry("expense", rent_id))
    r = await tap("ex:no"); check("'Keep it' keeps it", db.get_entry("expense", rent_id))
    r = await tap(f"ex:yes:{rent_id}"); check("'Yes' deletes it and the report follows", not db.get_entry("expense", rent_id) and "Deleted expense" in alltext(r))
    r = await send(f"/month {B}"); check("report updates after the delete (expenses 400, net 550)", "<b>Expenses</b>: 400.00" in alltext(r) and "550.00" in alltext(r))
    db.add_expense(1000.0, "Rent", "shop", day(B), "t")
    r = await tap("ex:yes:99999"); check("deleting something already gone is handled", not r)
    r = await send("/delexpense 99999"); check("/delexpense unknown id", "No expense" in alltext(r)); r = await send("/delexpense x"); check("/delexpense usage", "Usage" in alltext(r))
    r = await send("/expenses", STAFF); check("staff can't list expenses", "owner-only" in alltext(r))

    tools_id = [e["id"] for e in db.list_expenses(B) if e["category"] == "Tools"][0]
    await send(f"/editexpense {tools_id}"); r = await tap("ed:f:amount"); r = await send("0"); check("editor: amount 0 refused", "more than 0" in alltext(r))
    r = await send("abc"); check("editor: non-number refused", "valid number" in alltext(r))
    r = await send("175"); check("editor: amount changed", exp(tools_id)["amount"] == 175 and "Amount updated" in alltext(r))
    await tap("ed:f:category"); await send("Software"); check("editor: category changed", exp(tools_id)["category"] == "Software")
    await tap("ed:f:note"); await send("annual plan"); await tap("ed:f:note"); await tap("ed:clear"); check("editor: note set then cleared", exp(tools_id)["note"] is None)
    await tap("ed:f:expense_date"); r = await send("2099-01-01"); check("editor: future date refused", "future" in alltext(r))
    await send(day(A, 5).isoformat()); check("editor: date moves it to another month", exp(tools_id)["expense_date"] == day(A, 5).isoformat())
    r = await send(f"/month {A}"); check("...and that month's report now includes it (1,200 - 175 = 1,025)", "175.00" in alltext(r) and "1,025.00" in alltext(r)); await tap("ed:done")
    r = await send(f"/edit expense {tools_id}"); check("/edit expense <id> works too", "Editing expense" in alltext(r)); await send("/cancel")
    r = await send(f"/editexpense {tools_id}", STAFF); check("staff can't edit expenses", "owner" in alltext(r).lower() and "Editing" not in alltext(r))
    r = await send("/editexpense 99999"); check("editing an unknown id is handled", "No expense" in alltext(r) or "no expense" in alltext(r).lower())

    # =============================================================== repeating via the flow, and /recurring
    review, saved = await add_expense_via_flow(5000, category_text="Salary", note="staff", repeat="monthly")
    check("review says it repeats on that day", f"every month on day {TODAY.day}" in alltext(review))
    tmpl = db.list_recurring()[0]; e = [x for x in db.list_expenses(THIS) if x["category"] == "Salary"][0]
    check("a monthly template + this month's expense are both created and linked", tmpl["amount"] == 5000 and tmpl["day_of_month"] == TODAY.day and tmpl["last_month"] == THIS and e["recurring_id"] == tmpl["id"])
    check("saved message explains how to stop it", "/recurring" in alltext(saved))
    r = await send("/recurring"); check("/recurring lists it with the next date and a Stop button", "Salary" in alltext(r) and "5,000.00" in alltext(r) and "next" in alltext(r) and any("Stop" in b for b in buttons(r)))
    check("next date is next month (this month's was already added)", finance.next_due(dict(tmpl), TODAY) > TODAY)
    r = await tap(f"rx:stop:{tmpl['id']}"); check("Stop switches it off but keeps the past expense", not db.list_recurring() and "Stopped" in alltext(r) and db.list_expenses(THIS))
    r = await tap(f"rx:stop:{tmpl['id']}"); check("stopping twice is harmless", not r)
    r = await send("/recurring"); check("empty list explains how to create one", "No monthly expenses" in alltext(r))
    r = await send("/recurring", STAFF); check("staff can't see recurring expenses", "owner-only" in alltext(r))

    # parse_month on its own
    pm = finance.parse_month; d = datetime.date(2026, 3, 15)
    check("parse_month: '', this, last, YYYY-M, M/YYYY, names, 2-digit year", pm("", d) == "2026-03" and pm("last", d) == "2026-02" and pm("2025-7", d) == "2025-07" and pm("7/2025", d) == "2025-07" and pm("dec", d) == "2025-12" and pm("march", d) == "2026-03" and pm("sept 24", d) == "2024-09")
    for bad in ("2026-13", "ma", "13/2025", "2026-04"):
        try: pm(bad, d); ok = False
        except ValueError: ok = True
        check(f"parse_month rejects {bad!r}", ok)


finish(run)
