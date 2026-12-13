"""Ad return (what each platform's ads brought in) and cost-creep alerts (what you pay suppliers going up)."""
from tests.harness import *

THIS = TODAY.strftime("%Y-%m")
B = finance.prev_month(THIS)       # last month
A = finance.prev_month(B)          # the month before
day = lambda ym, d=10: datetime.date.fromisoformat(f"{ym}-{d:02d}")
D = lambda n: TODAY + datetime.timedelta(days=n)
alert_msgs = lambda: [t for c, t, _ in SENT if c == 1 and "Cost went up" in t]


async def run():
    # =============================================================== ad spend is tagged with a platform
    db.add_sale("Seed", "Seed Cust", 100.0, 50.0, logged_by="t", sale_date=day(A), platform="Facebook")   # a platform you already use
    await send("/expense"); await send("100"); r = await send("Instagram ads")
    check("an ad-like category asks which platform the ad's customers buy on", "Which platform do customers" in alltext(r))
    check("...and offers the platform named in the category first", "✅ Instagram (from the category)" in buttons(r))
    check("...plus the standard three, 'Facebook' (already in your sales) and a skip", all(b in buttons(r) for b in ("📱 WhatsApp", "✈️ Telegram", "📸 Instagram", "Facebook", "⏭ Not for one platform")))
    await tap("f:exp_platform:guess"); await tap("f:exp_note:skip"); await tap("f:exp_date:today"); r = await tap("f:exp_repeat:once")
    check("review shows the ad platform", "Ad platform: Instagram" in alltext(r))
    await tap("cf:expense:save"); check("saved with the platform", dict(db.list_all_expenses()[-1])["platform"] == "Instagram")

    await send("/expense"); await send("40"); r = await send("Rent")
    check("a non-ad category (Rent) does NOT ask for a platform", "Which platform" not in alltext(r) and "optional" in alltext(r)); await send("/cancel")

    await send("/expense"); await send("50"); await send("Ads"); r = await tap("f:exp_platform:x0")
    check("a platform you already use can be tapped", "optional" in alltext(r)); await tap("f:exp_note:skip"); await tap("f:exp_date:today"); await tap("f:exp_repeat:once"); await tap("cf:expense:save")
    check("...and is stored as spelled", dict(db.list_all_expenses()[-1])["platform"] == "Facebook")
    await send("/expense"); await send("60"); await send("Ads"); r = await tap("f:exp_platform:other"); check("'Other' asks you to type it", "Type the platform" in alltext(r))
    await send("tiktok"); await tap("f:exp_note:skip"); await tap("f:exp_date:today"); await tap("f:exp_repeat:once"); await tap("cf:expense:save")
    check("a typed platform is saved", dict(db.list_all_expenses()[-1])["platform"] == "tiktok")
    await send("/expense"); await send("70"); await send("Ads"); await tap("f:exp_platform:skip"); await tap("f:exp_note:skip"); await tap("f:exp_date:today"); await tap("f:exp_repeat:once"); await tap("cf:expense:save")
    check("'Not for one platform' leaves it empty", dict(db.list_all_expenses()[-1])["platform"] is None)
    r = await send("/expenses"); check("the expense list shows the platform", "📣 Instagram" in alltext(r))

    # a monthly ad budget carries its platform into every month
    await send("/expense"); await send("900"); await send("Instagram ads"); await tap("f:exp_platform:guess"); await tap("f:exp_note:skip"); await tap("f:exp_date:today"); await tap("f:exp_repeat:monthly"); await tap("cf:expense:save")
    tmpl = db.list_recurring()[-1]; check("the monthly template keeps the platform", tmpl["platform"] == "Instagram")
    nxt = db.post_due_recurring(datetime.date(2031, 6, 30))
    gen = [c for c in nxt if c["amount"] == 900]
    check("...and so does each expense it creates", gen and dict(db.get_entry("expense", gen[0]["id"]))["platform"] == "Instagram")
    with db.get_conn() as c:
        c.execute("DELETE FROM expenses"); c.execute("DELETE FROM recurring_expenses"); c.execute("DELETE FROM sales"); c.commit()

    # =============================================================== /adreturn -- numbers worked out by hand
    # month A: C3 first bought on Instagram (so C3 is NOT a new customer in month B)
    db.add_sale("Early", "C3", 100.0, 50.0, logged_by="t", sale_date=day(A), platform="Instagram")
    # month B -- Instagram ads 3,000 + 2,000; WhatsApp ads 3,000; "Facebook ads" 700 with no platform; Rent 1,000 (not an ad)
    for amount, plat, cat in ((3000, "Instagram", "Ads"), (2000, "Instagram", "Instagram ads"), (3000, "WhatsApp", "Ads"), (700, None, "Facebook ads"), (1000, None, "Rent")):
        db.add_expense(float(amount), cat, None, day(B), "t", platform=plat)
    db.add_subscription("C1", "Netflix", 6000.0, 3000.0, day(B), 30, logged_by="t", platform="Instagram")      # profit 3,000   (new)
    db.add_sale("Mug", "C2", 12000.0, 7000.0, logged_by="t", sale_date=day(B), platform="Instagram")           # profit 5,000   (new)
    db.add_sale("Pen", "C3", 2000.0, 1000.0, logged_by="t", sale_date=day(B), platform="Instagram")            # profit 1,000   (NOT new)
    db.add_sale("Cap", "C4", 2000.0, 1500.0, logged_by="t", sale_date=day(B), platform="WhatsApp")             # profit   500   (new)
    db.add_sale("Hat", "C5", 1000.0, 400.0, logged_by="t", sale_date=day(B), platform="Telegram")              # profit   600   (new, but no Telegram ads)
    db.add_sale("Bag", "C6", 500.0, 100.0, logged_by="t", sale_date=day(B))                                    # no platform recorded
    r = await send("/adreturn last"); t = alltext(r)
    check("title names the month", f"Ad return — {finance.label(B)}" in t)
    check("Instagram: ads 5,000 (3,000 + 2,000)", "<b>Instagram</b> — ads 5,000.00" in t)
    check("Instagram: sales 20,000 over 3 orders = 4.0× the spend", "Sales on Instagram: 20,000.00 (3 orders) → <b>4.0×</b>" in t)
    check("Instagram: profit 9,000 − ads 5,000 = 4,000 (+80%)", "Gross profit 9,000.00 − ads 5,000.00 = <b>4,000.00</b>  (+80% return)" in t)
    check("Instagram: only C1 and C2 are NEW (C3 bought before) -> 2,500 each", "New customers: <b>2</b> → 2,500.00 per new customer" in t)
    check("Instagram is paying for itself, with a small-sample warning", "✅ Paying for itself" in t and "Only 2 new customers so far" in t)
    check("WhatsApp: ads 3,000 brought 2,000 (0.7×), loses 2,500 (-83%)", "<b>WhatsApp</b> — ads 3,000.00" in t and "(1 order) → <b>0.7×</b>" in t and "= <b>-2,500.00</b>  (-83% return)" in t)
    check("WhatsApp: 1 new customer at 3,000; not paying back", "New customers: <b>1</b> → 3,000.00 per new customer" in t and "🔻 Not paying back yet" in t)
    check("biggest spender is listed first", t.index("Instagram</b> — ads") < t.index("WhatsApp</b> — ads"))
    check("all ads: 8,000 -> 22,000 (2.8×), profit after ads 1,500", "<b>All ads:</b> 8,000.00 → 22,000.00 of sales (2.8×), profit after ads 1,500.00" in t)
    check("Telegram has sales but no ads -> shown as 'no ad spend'", "Sales with no ad spend" in t and "Telegram: 1,000.00 (gross profit 600.00)" in t)
    check("ad-like spend without a platform is flagged (and Rent is not)", "700.00 of ad-like spend (Facebook ads)" in t and "1,000.00 of ad-like" not in t)
    check("orders with no platform are flagged", "1 order (500.00) have no platform recorded" in t)
    check("the caveat about attribution is shown", "same platform in the same period" in t)

    r = await send("/adreturn 3m"); t = alltext(r)
    check("/adreturn 3m covers three months", "last 3 months" in t)
    check("...so C3's first purchase (month A) now counts: 3 new, 1,666.67 each, no small-sample warning for Instagram", "New customers: <b>3</b> → 1,666.67 per new customer" in t and t.count("too early") == 1)
    check("...and Instagram sales include month A (20,100)", "Sales on Instagram: 20,100.00 (4 orders)" in t)
    r = await send("/adreturn"); check("plain /adreturn defaults to the last 3 months", "last 3 months" in alltext(r))
    r = await send("/adreturn 1m"); check("1m = this month so far", "so far" in alltext(r))
    r = await send("/adreturn xyz"); check("nonsense is explained", "read that month" in alltext(r) and "/adreturn 6m" in alltext(r))
    r = await send("/adreturn 30m"); check("too many months is refused", "between 1m and 24m" in alltext(r))
    r = await send("/adreturn 2001-03"); check("a period with no ads explains how to start", "No ad spend tagged" in alltext(r) and "/expense" in alltext(r))
    r = await send("/adreturn", STAFF); check("staff can't see it", "owner-only" in alltext(r) and "Instagram" not in alltext(r))
    r = await send("/month last"); check("/month has a one-line ad summary", "📣 Ads: 8,000.00 → 22,000.00 of sales on those platforms (2.8×) — /adreturn" in alltext(r))

    # fix a missing platform from the editor: no crash, no jump to a customer-contact question
    fb = [e for e in db.list_expenses(B) if e["category"] == "Facebook ads"][0]["id"]
    await send(f"/editexpense {fb}"); r = await tap("ed:f:platform")
    check("editor: ad wording ('whose customers this ad brings in')", "customers this ad brings in" in alltext(r))
    r = await tap("ed:v:ig"); check("editor: choosing a platform just saves it (no contact question)", dict(db.get_entry("expense", fb))["platform"] == "Instagram" and "Editing expense" in alltext(r) and "phone" not in alltext(r).lower())
    await tap("ed:f:platform"); await tap("ed:v:other"); await send("Facebook"); check("editor: a typed platform", dict(db.get_entry("expense", fb))["platform"] == "Facebook")
    await tap("ed:f:platform"); await tap("ed:clear"); check("editor: platform can be cleared", dict(db.get_entry("expense", fb))["platform"] is None); await tap("ed:done")
    docs = {}
    async def fake_doc(update, document, caption=None, **kw): docs[caption] = document.input_file_content.decode()
    main.reply_document_to = fake_doc; await send("/export")
    check("expenses CSV has a platform column", "platform" in docs["💸 Expenses export"].splitlines()[0])

    # =============================================================== cost-creep alerts
    r = await send("/costs"); check("/costs with no changes says so", "No change" in alltext(r))
    db.save_product("sub", "Netflix", 199.0, 120.0, 30, "SupA"); pid = db.find_product("sub", "Netflix")["id"]
    base = lambda cust, item, cost, start, days=30, sup="SupA": db.add_subscription(cust, item, 199.0, cost, start, days, logged_by="t", supplier=sup)[0]
    base("Base1", "Netflix", 120.0, D(-40)); base("Base2", "Netflix", 120.0, D(-20))
    check("plan lengths: 30/31 days = 1 month, 90 = 3, 365 = 12, 3650 = lifetime, none = one-time", [costs.plan_months(x) for x in (30, 31, 90, 365, 3650, None)] == [1, 1, 3, 12, "lifetime", None])

    async def new_sub(cust, item, price, cost, supplier=None, duration="d30", u=OWNER):
        T = lambda d: tap(d, u)
        await send("/newsub", u); await send(cust, u); await T("f:platform:skip"); await send(item, u); await T("f:seller:skip"); await T("f:date:today")
        await send(price, u); await T("f:discount:none"); await send(cost, u)
        await (send(supplier, u) if supplier else T("f:supplier:skip")); await T("f:payment_method:UPI"); await T("f:pstatus:paid"); await T(f"f:duration:{duration}")
        return await T("cf:sub:save")

    SENT.clear(); r = await new_sub("Cost Cust", "Netflix", "199", "150", "SupA")
    check("the entry itself is saved normally", "saved" in alltext(r))
    a = alert_msgs(); t = a[0] if a else ""
    check("owner gets ONE alert, after the confirmation", len(a) == 1)
    check("alert names the product, plan and supplier", "Netflix (1 month, SupA)" in t)
    check("alert shows 120 -> 150 (+25%) and when it was last bought at 120", "120.00 → <b>150.00</b>  (+25%)" in t and f"last bought at 120.00 on {D(-20)}" in t)
    check("alert shows the margin on this sale falling 40% -> 25%", "margin falls from <b>40%</b> to <b>25%</b>" in t)
    check("alert says what price keeps the 40% margin (150 / 0.603 = 249)", "charge about <b>249.00</b>" in t)
    kb = [k for c, tx, k in SENT if c == 1 and "Cost went up" in tx][0]["reply_markup"].inline_keyboard[0][0]
    check("alert has an 'update saved cost' button", kb.text == "📝 Update saved cost to 150.00" and kb.callback_data == f"cc:upd:{pid}:15000")
    r = await tap(kb.callback_data, STAFF); check("staff can't change saved costs", db.get_product(pid)["default_cost"] == 120.0)
    r = await tap(kb.callback_data); check("owner: updates the product's cost", db.get_product(pid)["default_cost"] == 150.0 and "120.00 → 150.00" in alltext(r))
    r = await tap(kb.callback_data); check("tapping again is harmless", db.get_product(pid)["default_cost"] == 150.0 and not r)

    SENT.clear(); await new_sub("Cost Cust2", "Netflix", "199", "150", "SupA"); check("the same new cost again -> no repeat alert", not alert_msgs())
    SENT.clear(); await new_sub("Cost Cust3", "Netflix", "199", "155", "SupA"); check("a 3% change is below the 10% threshold -> no alert", not alert_msgs())
    SENT.clear(); await new_sub("Cost Cust4", "Netflix", "199", "140", "SupA"); check("a cost DROP is not pushed as an alert", not alert_msgs())
    r = await send("/costs"); t = alltext(r)
    check("/costs shows the latest change for Netflix SupA: 155 -> 140 under 'Gone down' (with date + margin)", "Gone down" in t and "Netflix (1 month, SupA): 155.00 → <b>140.00</b> (-10%)" in t and f"since {TODAY}" in t and "margin 22% → 30%" in t)
    SENT.clear(); await new_sub("Cost Cust5", "Netflix", "199", "400", "SupB"); check("a different supplier isn't compared with SupA", not alert_msgs())
    SENT.clear(); await new_sub("Cost Cust6", "Netflix", "2000", "1800", "SupA", duration="d365"); check("a different plan length (12 months) isn't compared with 1 month", not alert_msgs())
    with db.get_conn() as c: c.execute("DELETE FROM subscriptions WHERE customer='Cost Cust6'"); c.commit()
    base("Year1", "Netflix", 1500.0, D(-30), days=365)
    SENT.clear(); await new_sub("Cost Cust7", "Netflix", "2000", "1800", "SupA", duration="d365"); t = (alert_msgs() or [""])[0]
    check("...but 12 months IS compared with the previous 12-month cost", "Netflix (12 months, SupA)" in t and "1,500.00 → <b>1,800.00</b>  (+20%)" in t)

    # back-dated entries never raise alarms
    db.add_subscription("Late", "Netflix", 199.0, 300.0, D(-100), 30, logged_by="t", supplier="SupA")
    check("detect(): an entry that isn't the newest is ignored", costs.detect("sub", db.all_subscriptions()[-1]["id"]) is None)

    # a free (0) previous cost can't be compared; a huge jump gets a typo warning
    base("Zero1", "Freebie", 0.0, D(-10)); SENT.clear(); await new_sub("Z", "Freebie", "100", "50"); check("previous cost 0 -> no alert", not alert_msgs())
    base("Spot1", "Spotify", 100.0, D(-10), sup=None); SENT.clear(); await new_sub("Typo Cust", "Spotify", "150", "1000"); t = (alert_msgs() or [""])[0]
    check("a 10× jump says 'double-check it isn't a typo'", "very big jump" in t and "/editsub" in t and "+900%" in t)

    # one-time sales are compared too
    db.add_sale("Pen", "S1", 80.0, 30.0, logged_by="t", sale_date=D(-5))
    await send("/newsale"); await send("Pen"); await tap("f:customer:skip"); await tap("f:platform:skip"); await tap("f:seller:skip"); await tap("f:date:today")
    await send("80"); await tap("f:discount:none"); await send("40"); await tap("f:supplier:skip"); await tap("f:payment_method:Cash"); await tap("f:pstatus:paid")
    SENT.clear(); await tap("cf:sale:save"); t = (alert_msgs() or [""])[0]
    check("sales: 30 -> 40 (+33%) flagged as one-time", "Pen (one-time)" in t and "(+33%)" in t and "On this sale" in t)

    # staff saves it -> only the owner is told
    base("Hulu1", "Hulu", 50.0, D(-10), sup=None); SENT.clear()
    r = await new_sub("Staff Cust", "Hulu", "100", "80", u=STAFF)
    check("staff saved it: the OWNER gets the alert, the staff member doesn't", len(alert_msgs()) == 1 and "Cost went up" not in alltext(r))

    # off switch + safety
    base("Dis1", "Disney", 50.0, D(-10), sup=None); costs.ALERT_PCT = 0; SENT.clear(); await new_sub("Off Cust", "Disney", "100", "90"); costs.ALERT_PCT = 10.0
    check("COST_ALERT_PCT=0 turns the alerts off", not alert_msgs())
    real = costs.detect
    def broken(*a, **k): raise RuntimeError("cost check exploded")
    costs.detect = broken; before = len(subs()); r = await new_sub("Safe Cust", "Netflix", "199", "500", "SupA"); costs.detect = real
    check("if the cost check itself fails, the entry still saves", "saved" in alltext(r) and len(subs()) == before + 1)
    status, payload = db.renew_subscription(db.get_entry("sub", db.all_subscriptions()[0]["id"])["id"], paid=True, logged_by="t")
    check("renewals copy the cost, so they never alert", costs.detect("sub", payload["new_id"]) is None)

    # /costs
    db.add_subscription("Sp2", "Spotify", 150.0, 100.0, D(-9), 30, logged_by="t")        # (no supplier) a plain rise Spotify 100 -> 130 ...
    db.add_subscription("Sp3", "Spotify", 150.0, 130.0, D(-1), 30, logged_by="t")
    with db.get_conn() as c: c.execute("DELETE FROM subscriptions WHERE customer='Typo Cust'"); c.commit()
    r = await send("/costs"); t = alltext(r)
    check("/costs lists rises and drops, with dates and margins", "Gone up" in t and "Gone down" in t and "Spotify" in t and "100.00 → <b>130.00</b> (+30%)" in t and "margin 33% → 13%" in t)
    r = await send("/costs 1"); check("/costs can look at fewer days", "last 1 days" in alltext(r))
    r = await send("/costs abc"); check("/costs usage", "Usage" in alltext(r))
    r = await send("/costs", STAFF); check("staff can't see cost reports", "owner-only" in alltext(r))


finish(run)
