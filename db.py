import psycopg2
import psycopg2.extras
import calendar
import json
from datetime import date, timedelta
from contextlib import contextmanager

from config import DATABASE_URL


class _ConnWrapper:
    """
    Thin wrapper so call sites can keep using the sqlite3-style convenience API:
    conn.execute(sql, params).fetchall() / .fetchone(), on top of psycopg2.
    """
    def __init__(self, pg_conn):
        self._conn = pg_conn

    def execute(self, sql, params=None):
        cur = self._conn.cursor()
        cur.execute(sql, params or ())
        return cur

    def commit(self):
        self._conn.commit()


@contextmanager
def get_conn():
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor, connect_timeout=15)
    try:
        yield _ConnWrapper(conn)
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sales (
                id SERIAL PRIMARY KEY,
                item TEXT NOT NULL,
                customer TEXT,
                sold_price DOUBLE PRECISION NOT NULL,
                cost_price DOUBLE PRECISION NOT NULL,
                profit DOUBLE PRECISION NOT NULL,
                sale_date TEXT NOT NULL,
                logged_by TEXT,
                discount DOUBLE PRECISION DEFAULT 0,
                gross_price DOUBLE PRECISION,
                payment_method TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                id SERIAL PRIMARY KEY,
                customer TEXT NOT NULL,
                item TEXT NOT NULL,
                sold_price DOUBLE PRECISION NOT NULL,
                cost_price DOUBLE PRECISION NOT NULL,
                profit DOUBLE PRECISION NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                reminded_soon INTEGER DEFAULT 0,
                reminded_due INTEGER DEFAULT 0,
                active INTEGER DEFAULT 1,
                logged_by TEXT,
                discount DOUBLE PRECISION DEFAULT 0,
                gross_price DOUBLE PRECISION,
                payment_method TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS staff (
                user_id BIGINT PRIMARY KEY,
                name TEXT,
                added_date TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id SERIAL PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                default_price DOUBLE PRECISION,
                default_cost DOUBLE PRECISION,
                default_duration INTEGER,
                default_supplier TEXT
            )
        """)
        # free trials: a customer trying something before paying. status: active | converted | lost
        conn.execute("""
            CREATE TABLE IF NOT EXISTS trials (
                id SERIAL PRIMARY KEY,
                customer TEXT NOT NULL,
                item TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                cost_price DOUBLE PRECISION DEFAULT 0,
                seller TEXT,
                supplier TEXT,
                logged_by TEXT,
                platform TEXT,
                phone TEXT,
                tg_id BIGINT,
                tg_username TEXT,
                ig_username TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                converted_sub_id INTEGER,
                reminded_soon INTEGER DEFAULT 0,
                reminded_due INTEGER DEFAULT 0,
                created_at TIMESTAMPTZ DEFAULT now()
            )
        """)
        # everyone who has messaged the bot: Telegram only tells a bot who someone is when THEY contact it, so we
        # remember each person's numeric ID + current username. That's what lets us turn a @username into an ID
        # (and an ID into a username) without any further look-up.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tg_seen (
                tg_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                first_seen TIMESTAMPTZ DEFAULT now(),
                last_seen TIMESTAMPTZ DEFAULT now()
            )
        """)
        # business expenses (ads, rent, salaries, tools...) -- subtracted from profit in the month-end report
        conn.execute("""
            CREATE TABLE IF NOT EXISTS expenses (
                id SERIAL PRIMARY KEY,
                expense_date TEXT NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                category TEXT NOT NULL,
                note TEXT,
                logged_by TEXT,
                recurring_id INTEGER,
                created_at TIMESTAMPTZ DEFAULT now()
            )
        """)
        # "every month on day N" templates; a daily job adds the real expense when it falls due
        conn.execute("""
            CREATE TABLE IF NOT EXISTS recurring_expenses (
                id SERIAL PRIMARY KEY,
                amount DOUBLE PRECISION NOT NULL,
                category TEXT NOT NULL,
                note TEXT,
                day_of_month INTEGER NOT NULL,
                last_month TEXT,
                active INTEGER DEFAULT 1,
                logged_by TEXT,
                created_at TIMESTAMPTZ DEFAULT now()
            )
        """)
        # ad spend can be tagged with the platform whose customers the ad brings in (for /adreturn)
        conn.execute("ALTER TABLE expenses ADD COLUMN IF NOT EXISTS platform TEXT")
        conn.execute("ALTER TABLE recurring_expenses ADD COLUMN IF NOT EXISTS platform TEXT")
        # the owner's personal spending: separate tables, never part of business profit
        conn.execute("""
            CREATE TABLE IF NOT EXISTS personal_spends (
                id SERIAL PRIMARY KEY,
                spend_date TEXT NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                category TEXT NOT NULL,
                note TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS personal_budgets (
                category TEXT PRIMARY KEY,
                amount DOUBLE PRECISION NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS personal_goals (
                name TEXT PRIMARY KEY,
                target DOUBLE PRECISION NOT NULL,
                saved DOUBLE PRECISION NOT NULL DEFAULT 0
            )
        """)
        # outage compensations: "added N days to every running subscription of <item>"
        conn.execute("""
            CREATE TABLE IF NOT EXISTS compensations (
                id SERIAL PRIMARY KEY,
                item TEXT NOT NULL,
                days INTEGER NOT NULL,
                reason TEXT,
                logged_by TEXT,
                affected TEXT NOT NULL,
                undone INTEGER DEFAULT 0,
                created_at TIMESTAMPTZ DEFAULT now()
            )
        """)
        conn.commit()

        # migration: add columns for databases created before they existed
        common_cols = [
            ("logged_by", "TEXT"), ("discount", "DOUBLE PRECISION DEFAULT 0"),
            ("gross_price", "DOUBLE PRECISION"), ("payment_method", "TEXT"),
            ("seller", "TEXT"), ("supplier", "TEXT"),
            ("amount_paid", "DOUBLE PRECISION"), ("created_at", "TIMESTAMPTZ"),
            ("tg_username", "TEXT"), ("tg_id", "BIGINT"),
            # where the customer bought from (WhatsApp / Telegram / Instagram / other) + their contact there
            ("platform", "TEXT"), ("ig_username", "TEXT"), ("phone", "TEXT"),
        ]
        sub_only_cols = [("renewed_to", "INTEGER")]
        for table, new_cols in (
            ("sales", common_cols),
            ("subscriptions", common_cols + sub_only_cols),
        ):
            for col_name, col_type in new_cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col_name} {col_type}")
            # new rows get a timestamp automatically; old rows stay NULL on purpose
            # (so /undo never touches history it can't date)
            conn.execute(f"ALTER TABLE {table} ALTER COLUMN created_at SET DEFAULT now()")
        conn.execute("UPDATE sales SET gross_price = sold_price + COALESCE(discount,0) WHERE gross_price IS NULL")
        conn.execute(
            "UPDATE subscriptions SET gross_price = sold_price + COALESCE(discount,0) WHERE gross_price IS NULL"
        )
        # everything logged before payment tracking existed is treated as fully paid
        conn.execute("UPDATE sales SET amount_paid = sold_price WHERE amount_paid IS NULL")
        conn.execute("UPDATE subscriptions SET amount_paid = sold_price WHERE amount_paid IS NULL")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS products_kind_name_idx ON products (kind, LOWER(name))"
        )
        conn.commit()


# ---------- settings (owner chat id) ----------

def set_setting(key: str, value: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (%s, %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (key, value),
        )
        conn.commit()


def get_setting(key: str):
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=%s", (key,)).fetchone()
        return row["value"] if row else None


def get_owner_chat_id():
    val = get_setting("owner_chat_id")
    return int(val) if val else None


# ---------- sales ----------

def _iso(d):
    """Accept a date, a 'YYYY-MM-DD' string, or None (-> today) and return an ISO string."""
    if d is None:
        return date.today().isoformat()
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def add_sale(item, customer, sold_price, cost_price, logged_by=None,
             discount=0.0, gross_price=None, payment_method=None,
             sale_date=None, seller=None, supplier=None, amount_paid=None, tg_username=None, tg_id=None,
             platform=None, ig_username=None, phone=None):
    """
    sold_price = final/net amount actually received (after discount).
    gross_price = list price before discount; if not given, computed as sold_price + discount.
    amount_paid = money actually collected so far; defaults to sold_price (fully paid).
    """
    if gross_price is None:
        gross_price = sold_price + discount
    if amount_paid is None:
        amount_paid = sold_price
    profit = sold_price - cost_price
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO sales "
            "(item, customer, sold_price, cost_price, profit, sale_date, logged_by, "
            " discount, gross_price, payment_method, seller, supplier, amount_paid, tg_username, tg_id, "
            " platform, ig_username, phone) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (item, customer, sold_price, cost_price, profit, _iso(sale_date), logged_by,
             discount, gross_price, payment_method, seller, supplier, amount_paid, tg_username, tg_id,
             platform, ig_username, phone),
        )
        new_id = cur.fetchone()["id"]
        conn.commit()
        return new_id, profit


def get_sale(sale_id):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM sales WHERE id=%s", (sale_id,)).fetchone()


def update_sale(sale_id, sold_price, cost_price):
    """Fix price/cost. A fully-paid sale stays fully paid at the new price; a part-paid
    one keeps what was received (capped at the new price)."""
    profit = sold_price - cost_price
    with get_conn() as conn:
        conn.execute(
            "UPDATE sales SET "
            "amount_paid = CASE WHEN COALESCE(amount_paid, sold_price) >= sold_price THEN %s "
            "                   ELSE LEAST(amount_paid, %s) END, "
            "sold_price=%s, cost_price=%s, profit=%s WHERE id=%s",
            (sold_price, sold_price, sold_price, cost_price, profit, sale_id),
        )
        conn.commit()
    return profit


def delete_sale(sale_id):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM sales WHERE id=%s", (sale_id,))
        conn.commit()
        return cur.rowcount > 0


def list_sales(limit=10):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM sales ORDER BY id DESC LIMIT %s", (limit,)).fetchall()


def sales_summary(since_date: str = None):
    with get_conn() as conn:
        if since_date:
            row = conn.execute(
                "SELECT COUNT(*) as cnt, COALESCE(SUM(sold_price),0) as revenue, "
                "COALESCE(SUM(profit),0) as profit FROM sales WHERE sale_date >= %s",
                (since_date,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) as cnt, COALESCE(SUM(sold_price),0) as revenue, "
                "COALESCE(SUM(profit),0) as profit FROM sales"
            ).fetchone()
        return row


def payment_method_breakdown(since_date: str = None):
    with get_conn() as conn:
        if since_date:
            sales_rows = conn.execute(
                "SELECT COALESCE(payment_method, 'Unspecified') as method, "
                "COUNT(*) as cnt, COALESCE(SUM(sold_price),0) as revenue, COALESCE(SUM(profit),0) as profit "
                "FROM sales WHERE sale_date >= %s GROUP BY method",
                (since_date,),
            ).fetchall()
            sub_rows = conn.execute(
                "SELECT COALESCE(payment_method, 'Unspecified') as method, "
                "COUNT(*) as cnt, COALESCE(SUM(sold_price),0) as revenue, COALESCE(SUM(profit),0) as profit "
                "FROM subscriptions WHERE start_date >= %s GROUP BY method",
                (since_date,),
            ).fetchall()
        else:
            sales_rows = conn.execute(
                "SELECT COALESCE(payment_method, 'Unspecified') as method, "
                "COUNT(*) as cnt, COALESCE(SUM(sold_price),0) as revenue, COALESCE(SUM(profit),0) as profit "
                "FROM sales GROUP BY method"
            ).fetchall()
            sub_rows = conn.execute(
                "SELECT COALESCE(payment_method, 'Unspecified') as method, "
                "COUNT(*) as cnt, COALESCE(SUM(sold_price),0) as revenue, COALESCE(SUM(profit),0) as profit "
                "FROM subscriptions GROUP BY method"
            ).fetchall()

    combined = {}
    for r in list(sales_rows) + list(sub_rows):
        m = r["method"]
        combined.setdefault(m, {"count": 0, "revenue": 0.0, "profit": 0.0})
        combined[m]["count"] += r["cnt"]
        combined[m]["revenue"] += r["revenue"]
        combined[m]["profit"] += r["profit"]

    result = [{"method": m, **v} for m, v in combined.items()]
    result.sort(key=lambda x: x["revenue"], reverse=True)
    return result


def discount_summary(since_date: str = None):
    with get_conn() as conn:
        if since_date:
            s = conn.execute(
                "SELECT COALESCE(SUM(discount),0) as discount, COALESCE(SUM(gross_price),0) as gross, "
                "COALESCE(SUM(sold_price),0) as net FROM sales WHERE sale_date >= %s",
                (since_date,),
            ).fetchone()
            sub = conn.execute(
                "SELECT COALESCE(SUM(discount),0) as discount, COALESCE(SUM(gross_price),0) as gross, "
                "COALESCE(SUM(sold_price),0) as net FROM subscriptions WHERE start_date >= %s",
                (since_date,),
            ).fetchone()
        else:
            s = conn.execute(
                "SELECT COALESCE(SUM(discount),0) as discount, COALESCE(SUM(gross_price),0) as gross, "
                "COALESCE(SUM(sold_price),0) as net FROM sales"
            ).fetchone()
            sub = conn.execute(
                "SELECT COALESCE(SUM(discount),0) as discount, COALESCE(SUM(gross_price),0) as gross, "
                "COALESCE(SUM(sold_price),0) as net FROM subscriptions"
            ).fetchone()
    return {
        "total_discount": s["discount"] + sub["discount"],
        "gross_revenue": s["gross"] + sub["gross"],
        "net_revenue": s["net"] + sub["net"],
    }


# ---------- subscriptions ----------

def add_subscription(customer, item, sold_price, cost_price, start_date: date, duration_days: int,
                      logged_by=None, discount=0.0, gross_price=None, payment_method=None,
                      seller=None, supplier=None, amount_paid=None, phone=None, tg_username=None,
                      tg_id=None, platform=None, ig_username=None):
    end_date = start_date.fromordinal(start_date.toordinal() + duration_days)
    if gross_price is None:
        gross_price = sold_price + discount
    if amount_paid is None:
        amount_paid = sold_price
    profit = sold_price - cost_price
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO subscriptions "
            "(customer, item, sold_price, cost_price, profit, start_date, end_date, logged_by, "
            " discount, gross_price, payment_method, seller, supplier, amount_paid, phone, tg_username, "
            " tg_id, platform, ig_username) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (customer, item, sold_price, cost_price, profit,
             start_date.isoformat(), end_date.isoformat(), logged_by,
             discount, gross_price, payment_method, seller, supplier, amount_paid, phone, tg_username,
             tg_id, platform, ig_username),
        )
        new_id = cur.fetchone()["id"]
        conn.commit()
        return new_id, end_date, profit


def get_subscription(sub_id):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM subscriptions WHERE id=%s", (sub_id,)).fetchone()


def update_subscription(sub_id, sold_price, cost_price):
    profit = sold_price - cost_price
    with get_conn() as conn:
        conn.execute(
            "UPDATE subscriptions SET "
            "amount_paid = CASE WHEN COALESCE(amount_paid, sold_price) >= sold_price THEN %s "
            "                   ELSE LEAST(amount_paid, %s) END, "
            "sold_price=%s, cost_price=%s, profit=%s WHERE id=%s",
            (sold_price, sold_price, sold_price, cost_price, profit, sub_id),
        )
        conn.commit()
    return profit


# ---------- generic field editor (used by the /editsale and /editsub screens) ----------

_EDITABLE = {
    "expense": ("expenses", {"amount", "category", "note", "expense_date", "platform"}),
    "sale": ("sales", {
        "item", "customer", "sale_date", "sold_price", "cost_price", "discount",
        "payment_method", "amount_paid", "seller", "supplier", "tg_username", "tg_id",
        "platform", "ig_username", "phone",
    }),
    "sub": ("subscriptions", {
        "item", "customer", "phone", "start_date", "end_date", "sold_price", "cost_price",
        "discount", "payment_method", "amount_paid", "seller", "supplier", "tg_username", "tg_id",
        "platform", "ig_username",
    }),
}


def get_entry(kind, entry_id):
    """kind is 'sale' or 'sub'."""
    table = _EDITABLE[kind][0]
    with get_conn() as conn:
        return conn.execute(f"SELECT * FROM {table} WHERE id=%s", (entry_id,)).fetchone()


def update_entry(kind, entry_id, changes: dict):
    """
    Change any editable fields of a sale/subscription and keep the derived columns consistent:
      * profit        = sold_price - cost_price
      * gross_price   = sold_price + discount
      * amount_paid   : a fully-paid entry stays fully paid when the price changes; a part-paid
                        one keeps what was received (capped at the new price)
      * end_date (subscriptions): reminders are re-armed for a future date, or the entry is
                        marked as ended (no surprise reminder) for a past date
    Returns the updated row, or None if the id doesn't exist.
    """
    table, allowed = _EDITABLE[kind]
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"Not editable: {', '.join(sorted(unknown))}")
    if not changes:
        return get_entry(kind, entry_id)

    with get_conn() as conn:
        old = conn.execute(f"SELECT * FROM {table} WHERE id=%s", (entry_id,)).fetchone()
        if not old:
            return None
        new = dict(old)
        new.update(changes)
        sets = dict(changes)

        if "sold_price" in changes or "cost_price" in changes:
            sets["profit"] = new["sold_price"] - new["cost_price"]
        if "sold_price" in changes or "discount" in changes:
            sets["gross_price"] = new["sold_price"] + (new.get("discount") or 0)
        if "sold_price" in changes and "amount_paid" not in changes:
            old_paid = old["amount_paid"] if old["amount_paid"] is not None else old["sold_price"]
            if old_paid >= old["sold_price"]:
                sets["amount_paid"] = changes["sold_price"]
            else:
                sets["amount_paid"] = min(old_paid, changes["sold_price"])
        if kind == "sub" and "end_date" in changes and not old.get("renewed_to"):
            if changes["end_date"] >= date.today().isoformat():
                sets.update(reminded_soon=0, reminded_due=0, active=1)
            else:
                sets.update(reminded_soon=1, reminded_due=1, active=0)

        assignments = ", ".join(f"{col}=%s" for col in sets)  # column names come from the whitelist above
        conn.execute(
            f"UPDATE {table} SET {assignments} WHERE id=%s",
            (*sets.values(), entry_id),
        )
        conn.commit()
        return conn.execute(f"SELECT * FROM {table} WHERE id=%s", (entry_id,)).fetchone()


def delete_subscription(sub_id):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM subscriptions WHERE id=%s", (sub_id,))
        conn.commit()
        return cur.rowcount > 0


def list_active_subscriptions():
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM subscriptions WHERE active=1 ORDER BY end_date ASC"
        ).fetchall()


def subscriptions_due_for_reminder(today: date, days_before: int):
    """Returns (soon_list, due_today_list) that haven't been reminded yet."""
    with get_conn() as conn:
        soon = conn.execute(
            "SELECT * FROM subscriptions WHERE active=1 AND reminded_soon=0 AND end_date = %s",
            ((today.fromordinal(today.toordinal() + days_before)).isoformat(),),
        ).fetchall()
        due = conn.execute(
            "SELECT * FROM subscriptions WHERE active=1 AND reminded_due=0 AND end_date <= %s",
            (today.isoformat(),),
        ).fetchall()
        return soon, due


def mark_reminded_soon(sub_id):
    with get_conn() as conn:
        conn.execute("UPDATE subscriptions SET reminded_soon=1 WHERE id=%s", (sub_id,))
        conn.commit()


def mark_reminded_due(sub_id):
    with get_conn() as conn:
        conn.execute("UPDATE subscriptions SET reminded_due=1, active=0 WHERE id=%s", (sub_id,))
        conn.commit()


def profit_summary(since_date: str = None):
    with get_conn() as conn:
        if since_date:
            sales_row = conn.execute(
                "SELECT COALESCE(SUM(profit),0) as p FROM sales WHERE sale_date >= %s", (since_date,)
            ).fetchone()
            subs_row = conn.execute(
                "SELECT COALESCE(SUM(profit),0) as p FROM subscriptions WHERE start_date >= %s", (since_date,)
            ).fetchone()
        else:
            sales_row = conn.execute("SELECT COALESCE(SUM(profit),0) as p FROM sales").fetchone()
            subs_row = conn.execute("SELECT COALESCE(SUM(profit),0) as p FROM subscriptions").fetchone()
        return sales_row["p"] + subs_row["p"]


# ---------- monthly profit tracker ----------

def monthly_profit_summary(num_months: int = 6):
    """
    Most recent month first:
    [{month, sales_profit, sub_profit, total_profit, revenue, expenses, trial_cost, net}, ...]
    total_profit is the gross profit (before expenses); net = total_profit - expenses - trial_cost.
    Months that only have expenses are included too.
    """
    with get_conn() as conn:
        sales_rows = conn.execute(
            "SELECT LEFT(sale_date,7) as month, COALESCE(SUM(profit),0) as profit, "
            "COALESCE(SUM(sold_price),0) as revenue FROM sales GROUP BY month"
        ).fetchall()
        sub_rows = conn.execute(
            "SELECT LEFT(start_date,7) as month, COALESCE(SUM(profit),0) as profit, "
            "COALESCE(SUM(sold_price),0) as revenue FROM subscriptions GROUP BY month"
        ).fetchall()
        exp_rows = conn.execute(
            "SELECT LEFT(expense_date,7) as month, COALESCE(SUM(amount),0) as total FROM expenses GROUP BY month"
        ).fetchall()
        trial_rows = conn.execute(
            "SELECT LEFT(start_date,7) as month, COALESCE(SUM(cost_price),0) as total FROM trials GROUP BY month"
        ).fetchall()

    blank = lambda: {"sales_profit": 0.0, "sub_profit": 0.0, "revenue": 0.0, "expenses": 0.0, "trial_cost": 0.0}
    combined = {}
    for r in sales_rows:
        m = combined.setdefault(r["month"], blank())
        m["sales_profit"] += r["profit"]
        m["revenue"] += r["revenue"]
    for r in sub_rows:
        m = combined.setdefault(r["month"], blank())
        m["sub_profit"] += r["profit"]
        m["revenue"] += r["revenue"]
    for r in exp_rows:
        combined.setdefault(r["month"], blank())["expenses"] += r["total"]
    for r in trial_rows:
        combined.setdefault(r["month"], blank())["trial_cost"] += r["total"]

    result = []
    for month in sorted(combined.keys(), reverse=True)[:num_months]:
        d = combined[month]
        gross = d["sales_profit"] + d["sub_profit"]
        result.append({
            "month": month,
            "sales_profit": d["sales_profit"],
            "sub_profit": d["sub_profit"],
            "total_profit": gross,
            "revenue": d["revenue"],
            "expenses": d["expenses"],
            "trial_cost": d["trial_cost"],
            "net": gross - d["expenses"] - d["trial_cost"],
        })
    return result


def profit_for_month(year_month: str):
    with get_conn() as conn:
        sales_row = conn.execute(
            "SELECT COALESCE(SUM(profit),0) as p, COALESCE(SUM(sold_price),0) as r "
            "FROM sales WHERE LEFT(sale_date,7) = %s",
            (year_month,),
        ).fetchone()
        sub_row = conn.execute(
            "SELECT COALESCE(SUM(profit),0) as p, COALESCE(SUM(sold_price),0) as r "
            "FROM subscriptions WHERE LEFT(start_date,7) = %s",
            (year_month,),
        ).fetchone()
    return {
        "sales_profit": sales_row["p"],
        "sub_profit": sub_row["p"],
        "total_profit": sales_row["p"] + sub_row["p"],
        "revenue": sales_row["r"] + sub_row["r"],
    }


# ---------- customer profiles ----------

def customer_profile(name: str):
    with get_conn() as conn:
        sales = conn.execute(
            "SELECT * FROM sales WHERE LOWER(customer) = LOWER(%s) ORDER BY sale_date DESC", (name,)
        ).fetchall()
        subs = conn.execute(
            "SELECT * FROM subscriptions WHERE LOWER(customer) = LOWER(%s) ORDER BY start_date DESC", (name,)
        ).fetchall()

    total_sales_revenue = sum(r["sold_price"] for r in sales)
    total_sales_profit = sum(r["profit"] for r in sales)
    total_sub_revenue = sum(r["sold_price"] for r in subs)
    total_sub_profit = sum(r["profit"] for r in subs)
    active_subs = [r for r in subs if r["active"] == 1]

    return {
        "sales": sales,
        "subscriptions": subs,
        "active_subscriptions": active_subs,
        "total_revenue": total_sales_revenue + total_sub_revenue,
        "total_profit": total_sales_profit + total_sub_profit,
    }


def find_customer_names(query: str, limit=8):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT customer FROM ("
            "  SELECT customer FROM sales WHERE customer IS NOT NULL"
            "  UNION"
            "  SELECT customer FROM subscriptions"
            ") t WHERE customer ILIKE %s LIMIT %s",
            (f"%{query}%", limit),
        ).fetchall()
        return [r["customer"] for r in rows]


# ---------- top customers / products ----------

def top_customers(limit=5):
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT MIN(customer) as customer, SUM(profit) as total_profit, SUM(sold_price) as total_revenue
            FROM (
                SELECT customer, profit, sold_price FROM sales WHERE customer IS NOT NULL
                UNION ALL
                SELECT customer, profit, sold_price FROM subscriptions
            ) t
            GROUP BY LOWER(customer)
            ORDER BY total_profit DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()


def top_products(limit=5):
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT MIN(item) as item, SUM(profit) as total_profit, SUM(sold_price) as total_revenue,
                   COUNT(*) as times_sold
            FROM (
                SELECT item, profit, sold_price FROM sales
                UNION ALL
                SELECT item, profit, sold_price FROM subscriptions
            ) t
            GROUP BY LOWER(item)
            ORDER BY total_profit DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()


def abc_analysis():
    """
    Classic ABC analysis of every product/item by profit contribution:
      Tier A = items whose cumulative profit share reaches up to 80%
      Tier B = the next slice up to 95%
      Tier C = the remaining long tail
    Returns a list sorted by profit descending, each entry a dict with
    item, profit, revenue, times_sold, profit_pct, cumulative_pct, tier.
    Returns [] if there's no profit data yet, or if total profit isn't positive
    (e.g. everything logged so far is a net loss -- tiering isn't meaningful then).
    """
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT MIN(item) as item, SUM(profit) as total_profit, SUM(sold_price) as total_revenue,
                   COUNT(*) as times_sold
            FROM (
                SELECT item, profit, sold_price FROM sales
                UNION ALL
                SELECT item, profit, sold_price FROM subscriptions
            ) t
            GROUP BY LOWER(item)
            ORDER BY total_profit DESC
            """
        ).fetchall()

    total_profit = sum(r["total_profit"] for r in rows)
    if total_profit <= 0:
        return []

    result = []
    cumulative_pct = 0.0
    for r in rows:
        profit = r["total_profit"]
        profit_pct = max(profit, 0) / total_profit * 100
        # Classify using the cumulative % *before* this item, so the item that pushes
        # the running total past a threshold is still counted in the tier it started in
        # -- otherwise a single dominant product (e.g. 85% of all profit alone) would
        # incorrectly land in Tier B instead of A.
        if cumulative_pct < 80:
            tier = "A"
        elif cumulative_pct < 95:
            tier = "B"
        else:
            tier = "C"
        cumulative_pct += profit_pct
        result.append({
            "item": r["item"],
            "profit": profit,
            "revenue": r["total_revenue"],
            "times_sold": r["times_sold"],
            "profit_pct": round(profit_pct, 1),
            "cumulative_pct": round(min(cumulative_pct, 100.0), 1),
            "tier": tier,
        })
    return result


# ---------- staff management ----------

def add_staff(user_id: int, name: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO staff (user_id, name, added_date) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_id) DO UPDATE SET name = EXCLUDED.name",
            (user_id, name, date.today().isoformat()),
        )
        conn.commit()


def remove_staff(user_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM staff WHERE user_id=%s", (user_id,))
        conn.commit()
        return cur.rowcount > 0


def list_staff():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM staff ORDER BY added_date ASC").fetchall()


def is_staff(user_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT 1 FROM staff WHERE user_id=%s", (user_id,)).fetchone()
        return row is not None


def is_authorized(user_id: int):
    """Owner is always authorized; otherwise must be in the staff table."""
    owner_id = get_owner_chat_id()
    if owner_id is not None and int(user_id) == int(owner_id):
        return True
    return is_staff(user_id)


# ---------- search ----------

def search_records(query: str, limit=15):
    like = f"%{query}%"
    with get_conn() as conn:
        sales = conn.execute(
            "SELECT * FROM sales WHERE item ILIKE %s OR customer ILIKE %s "
            "ORDER BY sale_date DESC LIMIT %s",
            (like, like, limit),
        ).fetchall()
        subs = conn.execute(
            "SELECT * FROM subscriptions WHERE item ILIKE %s OR customer ILIKE %s "
            "ORDER BY start_date DESC LIMIT %s",
            (like, like, limit),
        ).fetchall()
        return sales, subs


# ---------- renewal / churn rate ----------

def renewal_churn_stats(grace_days: int = 30):
    """
    Looks at subscriptions that have ended (active=0). For each, checks whether
    the same customer+item shows up again as a later subscription within
    `grace_days` of the old end date -- if so, it's counted as renewed.
    """
    with get_conn() as conn:
        ended = conn.execute(
            "SELECT * FROM subscriptions WHERE active=0 ORDER BY end_date ASC"
        ).fetchall()
        all_subs = conn.execute("SELECT * FROM subscriptions").fetchall()

    total = len(ended)
    if total == 0:
        return {"total_ended": 0, "renewed": 0, "churned": 0, "renewal_rate_pct": 0.0, "churned_details": []}

    renewed = 0
    churned_details = []
    for old in ended:
        old_end = date.fromisoformat(old["end_date"])
        cutoff = old_end.fromordinal(old_end.toordinal() + grace_days)
        # a one-tap /renew links old -> new directly, which is more reliable than guessing by dates
        found = bool(old.get("renewed_to"))
        for other in ([] if found else all_subs):
            if other["id"] == old["id"]:
                continue
            if (other["customer"] or "").strip().lower() != (old["customer"] or "").strip().lower():
                continue
            if (other["item"] or "").strip().lower() != (old["item"] or "").strip().lower():
                continue
            other_start = date.fromisoformat(other["start_date"])
            if old_end <= other_start <= cutoff:
                found = True
                break
        if found:
            renewed += 1
        else:
            churned_details.append((old["customer"], old["item"], old["end_date"]))

    churned = total - renewed
    rate = round(renewed / total * 100, 1)
    return {
        "total_ended": total,
        "renewed": renewed,
        "churned": churned,
        "renewal_rate_pct": rate,
        "churned_details": churned_details,
    }


# ---------- export & backup ----------

def all_sales():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM sales ORDER BY sale_date ASC").fetchall()


def all_subscriptions():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM subscriptions ORDER BY start_date ASC").fetchall()


def full_backup_dict():
    """Full data export as plain dicts/lists -- used for the /backup command's JSON dump."""
    with get_conn() as conn:
        sales = conn.execute("SELECT * FROM sales ORDER BY id").fetchall()
        subs = conn.execute("SELECT * FROM subscriptions ORDER BY id").fetchall()
        staff = conn.execute("SELECT * FROM staff ORDER BY user_id").fetchall()
        settings = conn.execute("SELECT * FROM settings").fetchall()
        products = conn.execute("SELECT * FROM products ORDER BY id").fetchall()
        trials = conn.execute("SELECT * FROM trials ORDER BY id").fetchall()
        expenses = conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
        recurring = conn.execute("SELECT * FROM recurring_expenses ORDER BY id").fetchall()
        compensations = conn.execute("SELECT * FROM compensations ORDER BY id").fetchall()
    return {
        "sales": [dict(r) for r in sales],
        "subscriptions": [dict(r) for r in subs],
        "staff": [dict(r) for r in staff],
        "products": [dict(r) for r in products],
        "trials": [dict(r) for r in trials],
        "expenses": [dict(r) for r in expenses],
        "recurring_expenses": [dict(r) for r in recurring],
        "compensations": [dict(r) for r in compensations],
        "settings": {r["key"]: r["value"] for r in settings},
    }


# =====================================================================
# Seller / supplier / dues / expiring / renew / undo / catalog
# =====================================================================

def _recent_values(column: str, limit: int):
    """Most recently used distinct non-empty values of sales/subscriptions.<column>."""
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT v, MAX(d) AS last_used FROM (
                SELECT {column} AS v, sale_date AS d FROM sales WHERE COALESCE({column}, '') <> ''
                UNION ALL
                SELECT {column} AS v, start_date AS d FROM subscriptions WHERE COALESCE({column}, '') <> ''
            ) t
            GROUP BY v
            ORDER BY last_used DESC, v ASC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
    return [r["v"] for r in rows]


def recent_sellers(limit=6):
    return _recent_values("seller", limit)


def recent_suppliers(limit=6):
    return _recent_values("supplier", limit)


def top_sellers(limit=5):
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT MIN(seller) AS seller, SUM(profit) AS total_profit,
                   SUM(sold_price) AS total_revenue, COUNT(*) AS deals
            FROM (
                SELECT seller, profit, sold_price FROM sales WHERE COALESCE(seller, '') <> ''
                UNION ALL
                SELECT seller, profit, sold_price FROM subscriptions WHERE COALESCE(seller, '') <> ''
            ) t
            GROUP BY LOWER(seller)
            ORDER BY total_profit DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()


def customer_phone(name):
    """Most recent phone/WhatsApp number saved for this customer (case-insensitive), or None."""
    if not name:
        return None
    with get_conn() as conn:
        for table in ("subscriptions", "sales"):
            row = conn.execute(
                f"SELECT phone FROM {table} WHERE LOWER(customer) = LOWER(%s) "
                "AND COALESCE(phone, '') <> '' ORDER BY id DESC LIMIT 1",
                (name,),
            ).fetchone()
            if row:
                return row["phone"]
    return None


def customer_ig(name):
    """Most recent Instagram username saved for this customer (case-insensitive), or None."""
    if not name:
        return None
    with get_conn() as conn:
        for table in ("subscriptions", "sales"):
            row = conn.execute(
                f"SELECT ig_username FROM {table} WHERE LOWER(customer) = LOWER(%s) "
                "AND COALESCE(ig_username, '') <> '' ORDER BY id DESC LIMIT 1",
                (name,),
            ).fetchone()
            if row:
                return row["ig_username"]
    return None


def customer_platform(name):
    """The platform this customer bought from last time (e.g. 'WhatsApp'), or None."""
    if not name:
        return None
    with get_conn() as conn:
        for table in ("subscriptions", "sales"):
            row = conn.execute(
                f"SELECT platform FROM {table} WHERE LOWER(customer) = LOWER(%s) "
                "AND COALESCE(platform, '') <> '' ORDER BY id DESC LIMIT 1",
                (name,),
            ).fetchone()
            if row:
                return row["platform"]
    return None


def customer_tg(name):
    """
    Most recent Telegram contact saved for this customer (case-insensitive):
    {"tg_id": int|None, "tg_username": str|None}, or None if there isn't one.
    """
    if not name:
        return None
    with get_conn() as conn:
        for table in ("subscriptions", "sales"):
            row = conn.execute(
                f"SELECT tg_id, tg_username FROM {table} WHERE LOWER(customer) = LOWER(%s) "
                "AND (tg_id IS NOT NULL OR COALESCE(tg_username, '') <> '') ORDER BY id DESC LIMIT 1",
                (name,),
            ).fetchone()
            if row:
                return {"tg_id": row["tg_id"], "tg_username": row["tg_username"] or None}
    return None


def link_customer_tg(name, tg_id, username) -> int:
    """
    Attach a Telegram ID (and its username, when known) to this customer's older entries that
    don't have an ID yet, so the daily username check keeps *all* of them up to date.
    Entries that already have an ID are left alone. Returns rows updated.
    """
    if not name or not tg_id:
        return 0
    total = 0
    with get_conn() as conn:
        for table in ("subscriptions", "sales"):
            cur = conn.execute(
                f"UPDATE {table} SET tg_id=%s, tg_username=COALESCE(%s, tg_username) "
                "WHERE LOWER(customer) = LOWER(%s) AND tg_id IS NULL",
                (tg_id, username, name),
            )
            total += cur.rowcount
        conn.commit()
    return total


def note_tg_seen(tg_id: int, username, first_name=None) -> None:
    """Remember who this person is. A username can only belong to one person, so it's taken off anyone else."""
    with get_conn() as conn:
        if username:
            conn.execute("UPDATE tg_seen SET username=NULL WHERE LOWER(username)=LOWER(%s) AND tg_id<>%s",
                         (username, tg_id))
        conn.execute(
            "INSERT INTO tg_seen (tg_id, username, first_name) VALUES (%s, %s, %s) "
            "ON CONFLICT (tg_id) DO UPDATE SET username=EXCLUDED.username, first_name=EXCLUDED.first_name, "
            "last_seen=now()",
            (tg_id, username, first_name),
        )
        conn.commit()


def tg_seen_by_username(username: str):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM tg_seen WHERE LOWER(username)=LOWER(%s)", (username,)).fetchone()


def tg_seen_by_id(tg_id: int):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM tg_seen WHERE tg_id=%s", (tg_id,)).fetchone()


def pending_tg_usernames() -> list:
    """Usernames saved on entries that don't have a numeric ID yet (lower-case, each once)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT LOWER(tg_username) AS u FROM ("
            " SELECT tg_username FROM subscriptions WHERE tg_id IS NULL AND COALESCE(tg_username, '') <> '' "
            " UNION ALL "
            " SELECT tg_username FROM sales WHERE tg_id IS NULL AND COALESCE(tg_username, '') <> ''"
            ") t ORDER BY 1"
        ).fetchall()
    return [r["u"] for r in rows]


def link_id_by_username(tg_id: int, username: str) -> list:
    """
    We now know the numeric ID behind this @username: put it on every entry that has the username but no ID
    (and use Telegram's exact spelling of the username). Returns the customers' names, one per entry.
    """
    customers = []
    with get_conn() as conn:
        for table in ("subscriptions", "sales"):
            rows = conn.execute(
                f"SELECT customer FROM {table} WHERE tg_id IS NULL AND LOWER(tg_username)=LOWER(%s)", (username,)
            ).fetchall()
            if rows:
                conn.execute(
                    f"UPDATE {table} SET tg_id=%s, tg_username=%s WHERE tg_id IS NULL AND LOWER(tg_username)=LOWER(%s)",
                    (tg_id, username, username),
                )
                customers += [r["customer"] for r in rows]
        conn.commit()
    return customers


def set_tg_id_for_username(username: str, tg_id: int) -> list:
    """Link every saved @username without a numeric ID to the Telegram user who contacted the bot.

    Returns customer names for the entries updated, matching the tracking caller's expectations.
    """
    clean = (username or "").strip().lstrip("@")
    if not clean or not tg_id:
        return []
    return link_id_by_username(int(tg_id), clean)


def tg_ids_to_check() -> list:
    """Every distinct Telegram ID saved on any sale or subscription."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT tg_id FROM subscriptions WHERE tg_id IS NOT NULL "
            "UNION SELECT tg_id FROM sales WHERE tg_id IS NOT NULL ORDER BY 1"
        ).fetchall()
    return [r["tg_id"] for r in rows]


def set_tg_username_for_id(tg_id: int, new_username):
    """
    Point every entry with this Telegram ID at the current username (None = they removed it).
    Returns [(customer, old_username), ...] for the entries that actually changed.
    """
    changed = []
    with get_conn() as conn:
        for table in ("subscriptions", "sales"):
            rows = conn.execute(
                f"SELECT customer, tg_username FROM {table} "
                "WHERE tg_id=%s AND tg_username IS DISTINCT FROM %s",
                (tg_id, new_username),
            ).fetchall()
            if rows:
                conn.execute(
                    f"UPDATE {table} SET tg_username=%s WHERE tg_id=%s AND tg_username IS DISTINCT FROM %s",
                    (new_username, tg_id, new_username),
                )
                changed += [(r["customer"], r["tg_username"]) for r in rows]
        conn.commit()
    return changed


def set_customer_phone(name: str, phone: str) -> int:
    """Sets the phone on every subscription and sale of this customer. Returns rows updated."""
    total = 0
    with get_conn() as conn:
        for table in ("subscriptions", "sales"):
            cur = conn.execute(
                f"UPDATE {table} SET phone=%s WHERE LOWER(customer) = LOWER(%s)", (phone, name)
            )
            total += cur.rowcount
        conn.commit()
    return total


# ---------- payments owed ----------

def dues():
    """Everything not fully paid. Returns (sales_rows, sub_rows, total_balance)."""
    with get_conn() as conn:
        sales = conn.execute(
            "SELECT *, sold_price - COALESCE(amount_paid, sold_price) AS balance FROM sales "
            "WHERE sold_price - COALESCE(amount_paid, sold_price) > 0.005 ORDER BY sale_date ASC, id ASC"
        ).fetchall()
        subs = conn.execute(
            "SELECT *, sold_price - COALESCE(amount_paid, sold_price) AS balance FROM subscriptions "
            "WHERE sold_price - COALESCE(amount_paid, sold_price) > 0.005 ORDER BY start_date ASC, id ASC"
        ).fetchall()
    total = sum(r["balance"] for r in sales) + sum(r["balance"] for r in subs)
    return sales, subs, total


def record_payment(kind: str, record_id: int, amount=None):
    """
    Record money received against a sale ('sale') or subscription ('sub').
    amount=None means "the whole remaining balance". The payment is capped at the balance.
    Returns dict(sold, paid, balance, applied) or None if the record doesn't exist.
    """
    table = "sales" if kind == "sale" else "subscriptions"
    with get_conn() as conn:
        row = conn.execute(f"SELECT sold_price, amount_paid FROM {table} WHERE id=%s", (record_id,)).fetchone()
        if not row:
            return None
        sold = row["sold_price"]
        paid_before = row["amount_paid"] if row["amount_paid"] is not None else sold
        balance_before = max(sold - paid_before, 0.0)
        applied = balance_before if amount is None else min(max(amount, 0.0), balance_before)
        paid_after = paid_before + applied
        conn.execute(f"UPDATE {table} SET amount_paid=%s WHERE id=%s", (paid_after, record_id))
        conn.commit()
    return {"sold": sold, "paid": paid_after, "balance": max(sold - paid_after, 0.0), "applied": applied}


# ---------- expiring / renew ----------

def expiring_subs(days: int, today: date = None):
    """Active subscriptions ending within `days` days (including already-overdue ones)."""
    today = today or date.today()
    limit = today.fromordinal(today.toordinal() + days).isoformat()
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM subscriptions WHERE active=1 AND end_date <= %s ORDER BY end_date ASC, id ASC",
            (limit,),
        ).fetchall()


LIFETIME_THRESHOLD_DAYS = 3650  # keep in sync with main.py: 10+ years == "lifetime"


def renew_subscription(sub_id: int, paid: bool = True, logged_by=None, today: date = None):
    """
    Clone a subscription for another term, same price/cost/seller/supplier/phone.
    The new term is sold today. If the old one still has days left, those days are
    added on, so the customer doesn't lose them by renewing early.

    Returns (status, payload):
      ("ok", dict(new_id, old, start, end, duration, extra_days, profit))
      ("missing", None) | ("lifetime", None) | ("already", new_id_of_earlier_renewal)
    """
    today = today or date.today()
    old = get_subscription(sub_id)
    if not old:
        return "missing", None
    if old.get("renewed_to"):
        return "already", old["renewed_to"]

    old_start = date.fromisoformat(old["start_date"])
    old_end = date.fromisoformat(old["end_date"])
    term_days = (old_end - old_start).days
    if term_days >= LIFETIME_THRESHOLD_DAYS:
        return "lifetime", None

    extra = max(0, (old_end - today).days)
    duration = term_days + extra
    sold = old["sold_price"]
    new_id, end_date, profit = add_subscription(
        old["customer"], old["item"], sold, old["cost_price"], today, duration,
        logged_by=logged_by, discount=old["discount"] or 0.0, gross_price=old["gross_price"],
        payment_method=old["payment_method"], seller=old["seller"], supplier=old["supplier"],
        amount_paid=sold if paid else 0.0, phone=old["phone"], tg_username=old.get("tg_username"),
        tg_id=old.get("tg_id"), platform=old.get("platform"), ig_username=old.get("ig_username"),
    )
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE subscriptions SET renewed_to=%s, active=0, reminded_due=1 "
            "WHERE id=%s AND renewed_to IS NULL",
            (new_id, sub_id),
        )
        if cur.rowcount == 0:  # someone renewed it a split second earlier -> undo our duplicate
            conn.execute("DELETE FROM subscriptions WHERE id=%s", (new_id,))
            conn.commit()
            return "already", get_subscription(sub_id)["renewed_to"]
        conn.commit()
    return "ok", {
        "new_id": new_id, "old": old, "start": today, "end": end_date,
        "duration": duration, "extra_days": extra, "profit": profit,
    }


# ---------- duplicate detection ----------

def find_duplicates(kind: str, customer, item: str, day_iso: str, sold_price: float, logged_by, limit: int = 3):
    """
    Entries that look like the one about to be saved.
      * customer known: same customer + item + date (an exact repeat is almost always an accident)
      * no customer (walk-in sale): same item, date and price logged by the same person in the last 10 minutes
    kind: 'sale' | 'sub'. Newest first.
    """
    table, datecol = ("sales", "sale_date") if kind == "sale" else ("subscriptions", "start_date")
    with get_conn() as conn:
        if customer:
            return conn.execute(
                f"SELECT * FROM {table} WHERE LOWER(customer) = LOWER(%s) AND LOWER(item) = LOWER(%s) "
                f"AND {datecol} = %s ORDER BY id DESC LIMIT %s",
                (customer, item, day_iso, limit),
            ).fetchall()
        return conn.execute(
            f"SELECT * FROM {table} WHERE customer IS NULL AND LOWER(item) = LOWER(%s) AND {datecol} = %s "
            "AND ABS(sold_price - %s) < 0.005 AND logged_by IS NOT DISTINCT FROM %s "
            "AND created_at > now() - make_interval(mins => 10) ORDER BY id DESC LIMIT %s",
            (item, day_iso, sold_price, logged_by, limit),
        ).fetchall()


# ---------- free trials ----------

def find_product(kind: str, name: str):
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM products WHERE kind=%s AND LOWER(name)=LOWER(%s) LIMIT 1", (kind, name)
        ).fetchone()


def add_trial(customer, item, days, *, start=None, cost_price=0.0, seller=None, supplier=None, logged_by=None,
              platform=None, phone=None, tg_id=None, tg_username=None, ig_username=None):
    """Returns (trial_id, end_date)."""
    start = start or date.today()
    end = start + timedelta(days=int(days))
    with get_conn() as conn:
        row = conn.execute(
            "INSERT INTO trials (customer, item, start_date, end_date, cost_price, seller, supplier, logged_by, "
            "platform, phone, tg_id, tg_username, ig_username) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (customer, item, start.isoformat(), end.isoformat(), cost_price, seller, supplier, logged_by,
             platform, phone, tg_id, tg_username, ig_username),
        ).fetchone()
        conn.commit()
    return row["id"], end


def get_trial(trial_id: int):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM trials WHERE id=%s", (trial_id,)).fetchone()


def list_active_trials():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM trials WHERE status='active' ORDER BY end_date, id").fetchall()


def find_active_trial(customer: str, item: str):
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM trials WHERE status='active' AND LOWER(customer)=LOWER(%s) AND LOWER(item)=LOWER(%s) "
            "ORDER BY id DESC LIMIT 1", (customer, item),
        ).fetchone()


def trials_due_for_reminder(today: date):
    """(ending_tomorrow, ended_or_ends_today) among active trials that haven't been reminded yet."""
    with get_conn() as conn:
        soon = conn.execute(
            "SELECT * FROM trials WHERE status='active' AND reminded_soon=0 AND end_date = %s",
            ((today + timedelta(days=1)).isoformat(),),
        ).fetchall()
        due = conn.execute(
            "SELECT * FROM trials WHERE status='active' AND reminded_due=0 AND end_date <= %s",
            (today.isoformat(),),
        ).fetchall()
    return soon, due


def mark_trial_reminded(trial_id: int, due: bool):
    col = "reminded_due" if due else "reminded_soon"
    with get_conn() as conn:
        conn.execute(f"UPDATE trials SET {col}=1 WHERE id=%s", (trial_id,))
        conn.commit()


def set_trial_status(trial_id: int, status: str, sub_id=None) -> bool:
    """Decide an active trial. Only an undecided trial can change, so a double tap does nothing."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE trials SET status=%s, converted_sub_id=%s WHERE id=%s AND status='active'",
            (status, sub_id, trial_id),
        )
        conn.commit()
        return cur.rowcount > 0


def convert_matching_trial(customer: str, item: str, sub_id: int):
    """A paid subscription was logged: if that customer had an undecided trial of the same item, it converted."""
    trial = find_active_trial(customer, item) if customer else None
    if trial and set_trial_status(trial["id"], "converted", sub_id):
        return trial["id"]
    return None


def close_stale_trials(today: date, days: int = 14) -> int:
    """Trials nobody decided on for `days` days after they ended count as lost."""
    cutoff = (today - timedelta(days=days)).isoformat()
    with get_conn() as conn:
        cur = conn.execute("UPDATE trials SET status='lost' WHERE status='active' AND end_date < %s", (cutoff,))
        conn.commit()
        return cur.rowcount


def delete_trial(trial_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM trials WHERE id=%s", (trial_id,))
        conn.commit()
        return cur.rowcount > 0


def trial_stats(since_iso: str) -> dict:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) n, COALESCE(SUM(cost_price), 0) cost FROM trials WHERE start_date >= %s "
            "GROUP BY status", (since_iso,),
        ).fetchall()
    stats = {"active": 0, "converted": 0, "lost": 0, "cost": 0.0}
    for r in rows:
        stats[r["status"]] = r["n"]
        stats["cost"] += r["cost"]
    stats["started"] = stats["active"] + stats["converted"] + stats["lost"]
    return stats


# ---------- expenses ----------

def add_expense(amount: float, category: str, note, day: date, logged_by, recurring_id=None, platform=None) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "INSERT INTO expenses (expense_date, amount, category, note, logged_by, recurring_id, platform) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (day.isoformat(), amount, category, note, logged_by, recurring_id, platform),
        ).fetchone()
        conn.commit()
    return row["id"]


def list_expenses(year_month: str, limit: int = None):
    sql = "SELECT * FROM expenses WHERE LEFT(expense_date,7)=%s ORDER BY expense_date DESC, id DESC"
    params = [year_month]
    if limit:
        sql += " LIMIT %s"
        params.append(limit)
    with get_conn() as conn:
        return conn.execute(sql, params).fetchall()


def list_all_expenses():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM expenses ORDER BY expense_date, id").fetchall()


def delete_expense(expense_id: int):
    """Removes it and returns the row that was removed (None if there was no such expense)."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM expenses WHERE id=%s", (expense_id,)).fetchone()
        if row:
            conn.execute("DELETE FROM expenses WHERE id=%s", (expense_id,))
            conn.commit()
        return row


def find_duplicate_expenses(amount: float, category: str, day_iso: str, note, limit: int = 3):
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM expenses WHERE ABS(amount - %s) < 0.005 AND LOWER(category) = LOWER(%s) "
            "AND expense_date = %s AND COALESCE(LOWER(note), '') = COALESCE(LOWER(%s), '') ORDER BY id DESC LIMIT %s",
            (amount, category, day_iso, note, limit),
        ).fetchall()


def expense_categories(limit: int = 6) -> list:
    """Categories you've used, most used first (one spelling each)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT MIN(category) AS category, COUNT(*) AS n FROM expenses GROUP BY LOWER(category) "
            "ORDER BY n DESC, MIN(category) LIMIT %s", (limit,),
        ).fetchall()
    return [r["category"] for r in rows]


def add_recurring(amount: float, category: str, note, day_of_month: int, last_month: str, logged_by,
                  platform=None) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "INSERT INTO recurring_expenses (amount, category, note, day_of_month, last_month, logged_by, platform) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (amount, category, note, day_of_month, last_month, logged_by, platform),
        ).fetchone()
        conn.commit()
    return row["id"]


def list_recurring(active_only: bool = True):
    with get_conn() as conn:
        sql = "SELECT * FROM recurring_expenses" + (" WHERE active=1" if active_only else "") + " ORDER BY id"
        return conn.execute(sql).fetchall()


def stop_recurring(recurring_id: int):
    """Stops a monthly expense (past ones stay). Returns the template, or None if it was missing / already stopped."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM recurring_expenses WHERE id=%s AND active=1", (recurring_id,)).fetchone()
        if row:
            conn.execute("UPDATE recurring_expenses SET active=0 WHERE id=%s", (recurring_id,))
            conn.commit()
        return row


def recurring_due_date(template, year: int, month: int) -> date:
    """The day a monthly expense falls in this month (a 31st becomes the 28th/29th/30th in shorter months)."""
    return date(year, month, min(template["day_of_month"], calendar.monthrange(year, month)[1]))


def post_due_recurring(today: date) -> list:
    """
    Adds this month's expense for every active monthly template whose day has come and that hasn't been added
    for this month yet. Missed days within the month are caught up (dated on the day they were due).
    Returns [{id, amount, category, note, date}, ...] for the ones just added.
    """
    ym, created = today.strftime("%Y-%m"), []
    with get_conn() as conn:
        for t in conn.execute("SELECT * FROM recurring_expenses WHERE active=1 ORDER BY id").fetchall():
            if t["last_month"] == ym:
                continue
            due = recurring_due_date(t, today.year, today.month)
            if today < due:
                continue
            row = conn.execute(
                "INSERT INTO expenses (expense_date, amount, category, note, logged_by, recurring_id, platform) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (due.isoformat(), t["amount"], t["category"], t["note"], t["logged_by"], t["id"], t["platform"]),
            ).fetchone()
            conn.execute("UPDATE recurring_expenses SET last_month=%s WHERE id=%s", (ym, t["id"]))
            created.append({"id": row["id"], "amount": t["amount"], "category": t["category"],
                            "note": t["note"], "date": due.isoformat()})
        conn.commit()
    return created


def month_report(year_month: str) -> dict:
    """
    Everything for one month ('YYYY-MM'): sales by sale date, subscriptions by start date (the same basis as
    /monthly and /stats), expenses by their date, and the cost of free trials started that month.
    net_profit = gross_profit - expenses_total - trial_cost.
    """
    def part(conn, table, datecol):
        return conn.execute(
            f"SELECT COUNT(*) AS n, COALESCE(SUM(sold_price),0) AS revenue, COALESCE(SUM(cost_price),0) AS cost, "
            f"COALESCE(SUM(profit),0) AS profit, COALESCE(SUM(COALESCE(amount_paid, sold_price)),0) AS collected "
            f"FROM {table} WHERE LEFT({datecol},7) = %s", (year_month,),
        ).fetchone()

    with get_conn() as conn:
        s = part(conn, "sales", "sale_date")
        u = part(conn, "subscriptions", "start_date")
        cats = conn.execute(
            "SELECT MIN(category) AS category, COALESCE(SUM(amount),0) AS total, COUNT(*) AS n FROM expenses "
            "WHERE LEFT(expense_date,7) = %s GROUP BY LOWER(category) ORDER BY total DESC, MIN(category)",
            (year_month,),
        ).fetchall()
        t = conn.execute(
            "SELECT COALESCE(SUM(cost_price),0) AS cost, COUNT(*) AS n FROM trials WHERE LEFT(start_date,7) = %s",
            (year_month,),
        ).fetchone()
    revenue = s["revenue"] + u["revenue"]
    gross = s["profit"] + u["profit"]
    collected = s["collected"] + u["collected"]
    expenses_total = sum(c["total"] for c in cats)
    net = gross - expenses_total - t["cost"]
    return {
        "month": year_month,
        "sales_n": s["n"], "subs_n": u["n"],
        "revenue": revenue, "goods_cost": s["cost"] + u["cost"], "gross_profit": gross,
        "collected": collected, "owed": max(revenue - collected, 0.0),
        "categories": [(c["category"], c["total"], c["n"]) for c in cats], "expenses_total": expenses_total,
        "expense_n": sum(c["n"] for c in cats),
        "trial_cost": t["cost"], "trial_n": t["n"],
        "net_profit": net,
        "has_data": bool(s["n"] or u["n"] or cats or t["n"]),
    }


# ---------- ad return (what each platform's ads brought in) ----------

def platforms_in_use(limit: int = 8) -> list:
    """Platform names you already use on sales, subscriptions or ads, most used first (one spelling each)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT MIN(platform) AS platform, COUNT(*) AS n FROM ("
            " SELECT platform FROM sales WHERE COALESCE(platform,'') <> '' "
            " UNION ALL SELECT platform FROM subscriptions WHERE COALESCE(platform,'') <> '' "
            " UNION ALL SELECT platform FROM expenses WHERE COALESCE(platform,'') <> ''"
            ") t GROUP BY LOWER(platform) ORDER BY n DESC, 1 LIMIT %s", (limit,),
        ).fetchall()
    return [r["platform"] for r in rows]


def ad_report(from_ym: str, to_ym: str) -> dict:
    """
    Ad spend vs what was sold, per platform, for the months from_ym..to_ym ('YYYY-MM', inclusive).
      spend:         expenses tagged with a platform
      sales:         sales + subscriptions bought on that platform (revenue, gross profit, how many)
      new_customers: named customers whose FIRST purchase ever was in this period, by the platform of that purchase
    Also returns what couldn't be matched: untagged expenses (the caller picks out the ad-like ones) and
    sales/subscriptions with no platform recorded.
    """
    span = (from_ym, to_ym)
    with get_conn() as conn:
        spend = conn.execute(
            "SELECT MIN(platform) AS name, LOWER(platform) AS p, SUM(amount) AS spend, COUNT(*) AS n FROM expenses "
            "WHERE COALESCE(platform,'') <> '' AND LEFT(expense_date,7) BETWEEN %s AND %s GROUP BY LOWER(platform)", span,
        ).fetchall()
        sold = {}
        for table, datecol in (("sales", "sale_date"), ("subscriptions", "start_date")):
            for r in conn.execute(
                f"SELECT MIN(platform) AS name, LOWER(platform) AS p, COUNT(*) AS n, COALESCE(SUM(sold_price),0) AS revenue, "
                f"COALESCE(SUM(profit),0) AS profit FROM {table} WHERE COALESCE(platform,'') <> '' "
                f"AND LEFT({datecol},7) BETWEEN %s AND %s GROUP BY LOWER(platform)", span,
            ).fetchall():
                e = sold.setdefault(r["p"], {"name": r["name"], "n": 0, "revenue": 0.0, "profit": 0.0})
                e["n"] += r["n"]; e["revenue"] += r["revenue"]; e["profit"] += r["profit"]
        newc = conn.execute(
            "WITH purchases AS ("
            " SELECT LOWER(customer) AS c, sale_date AS d, platform, 0 AS k, id FROM sales WHERE COALESCE(customer,'') <> '' "
            " UNION ALL "
            " SELECT LOWER(customer), start_date, platform, 1, id FROM subscriptions WHERE COALESCE(customer,'') <> ''"
            "), firsts AS (SELECT DISTINCT ON (c) c, d, platform FROM purchases ORDER BY c, d, k, id) "
            "SELECT LOWER(platform) AS p, COUNT(*) AS n FROM firsts "
            "WHERE LEFT(d,7) BETWEEN %s AND %s AND COALESCE(platform,'') <> '' GROUP BY LOWER(platform)", span,
        ).fetchall()
        untagged = conn.execute(
            "SELECT category, amount FROM expenses WHERE COALESCE(platform,'') = '' AND LEFT(expense_date,7) BETWEEN %s AND %s",
            span,
        ).fetchall()
        no_platform = {"n": 0, "revenue": 0.0}
        for table, datecol in (("sales", "sale_date"), ("subscriptions", "start_date")):
            r = conn.execute(
                f"SELECT COUNT(*) AS n, COALESCE(SUM(sold_price),0) AS revenue FROM {table} "
                f"WHERE COALESCE(platform,'') = '' AND LEFT({datecol},7) BETWEEN %s AND %s", span,
            ).fetchone()
            no_platform["n"] += r["n"]; no_platform["revenue"] += r["revenue"]
    return {
        "spend": {r["p"]: {"name": r["name"], "spend": r["spend"], "n": r["n"]} for r in spend},
        "sold": sold,
        "new_customers": {r["p"]: r["n"] for r in newc},
        "untagged": [(r["category"], r["amount"]) for r in untagged],
        "no_platform": no_platform,
    }


# ---------- supplier cost history (cost-creep alerts) ----------

def cost_rows(item=None) -> list:
    """
    Every sale and subscription as a comparable cost data point:
    {kind, id, item, supplier, date, cost, sold, term_days}  (term_days is None for one-time sales).
    """
    where, params = "", []
    if item is not None:
        where, params = " WHERE LOWER(item) = LOWER(%s)", [item]
    with get_conn() as conn:
        sales_rows = conn.execute(
            "SELECT 'sale' AS kind, id, item, supplier, sale_date AS date, cost_price AS cost, sold_price AS sold, "
            f"NULL::int AS term_days FROM sales{where}", params,
        ).fetchall()
        sub_rows = conn.execute(
            "SELECT 'sub' AS kind, id, item, supplier, start_date AS date, cost_price AS cost, sold_price AS sold, "
            f"(end_date::date - start_date::date) AS term_days FROM subscriptions{where}", params,
        ).fetchall()
    return [dict(r) for r in list(sales_rows) + list(sub_rows)]


def get_cost_row(kind: str, entry_id: int):
    return next((r for r in cost_rows() if r["kind"] == kind and r["id"] == entry_id), None)


def update_product_cost(product_id: int, cost: float):
    """Sets a saved product's default cost. Returns the updated product, or None if it doesn't exist."""
    with get_conn() as conn:
        row = conn.execute("UPDATE products SET default_cost=%s WHERE id=%s RETURNING *", (cost, product_id)).fetchone()
        conn.commit()
        return row


# ---------- outage compensation ----------

def _running_subscriptions(conn, today: date, item=None):
    """Subscriptions that are running right now and haven't been replaced by a renewal (lifetime ones excluded)."""
    sql = ("SELECT * FROM subscriptions WHERE renewed_to IS NULL AND start_date <= %s AND end_date >= %s")
    params = [today.isoformat(), today.isoformat()]
    if item is not None:
        sql += " AND LOWER(item) = LOWER(%s)"
        params.append(item)
    rows = conn.execute(sql + " ORDER BY end_date, id", params).fetchall()
    return [r for r in rows
            if (date.fromisoformat(r["end_date"]) - date.fromisoformat(r["start_date"])).days < LIFETIME_THRESHOLD_DAYS]


def compensation_items(today: date = None):
    """[(item, running_subscription_count)] biggest first -- the products an outage could have affected."""
    today = today or date.today()
    with get_conn() as conn:
        rows = _running_subscriptions(conn, today)
    counts = {}
    for r in rows:
        key = r["item"].strip().lower()
        counts.setdefault(key, [r["item"], 0])[1] += 1
    return sorted(((name, n) for name, n in counts.values()), key=lambda x: (-x[1], x[0].lower()))


def compensation_targets(item: str, today: date = None):
    today = today or date.today()
    with get_conn() as conn:
        return _running_subscriptions(conn, today, item)


def _rearm_reminders(conn, sub_id: int, new_end_iso: str, today: date):
    """After an end date moves: remind again for a future date; mark as ended (no surprise reminder) for a past one."""
    if new_end_iso >= today.isoformat():
        conn.execute("UPDATE subscriptions SET reminded_soon=0, reminded_due=0, active=1 WHERE id=%s", (sub_id,))
    else:
        conn.execute("UPDATE subscriptions SET reminded_soon=1, reminded_due=1, active=0 WHERE id=%s", (sub_id,))


def apply_compensation(item: str, days: int, reason, logged_by, today: date = None):
    """
    Adds `days` to the end date of every running subscription of `item`, in one transaction, and records it so it
    can be undone. Returns (compensation_id, [subscription rows with a 'new_end' key]) or None if nothing matched.
    """
    today = today or date.today()
    with get_conn() as conn:
        rows = _running_subscriptions(conn, today, item)
        if not rows:
            return None
        affected, out = [], []
        for r in rows:
            new_end = (date.fromisoformat(r["end_date"]) + timedelta(days=days)).isoformat()
            conn.execute("UPDATE subscriptions SET end_date=%s WHERE id=%s", (new_end, r["id"]))
            _rearm_reminders(conn, r["id"], new_end, today)
            affected.append({"id": r["id"], "old_end": r["end_date"], "new_end": new_end})
            out.append({**dict(r), "new_end": new_end})
        comp = conn.execute(
            "INSERT INTO compensations (item, days, reason, logged_by, affected) VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (item, days, reason, logged_by, json.dumps(affected)),
        ).fetchone()
        conn.commit()
    return comp["id"], out


def get_compensation(comp_id: int):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM compensations WHERE id=%s", (comp_id,)).fetchone()


def list_compensations(limit: int = 10):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM compensations ORDER BY id DESC LIMIT %s", (limit,)).fetchall()


def undo_compensation(comp_id: int, today: date = None):
    """
    Takes the days back off the same subscriptions (from their *current* end date, so later edits survive).
    Returns ("ok", count) | ("missing", 0) | ("already", 0).
    """
    today = today or date.today()
    with get_conn() as conn:
        comp = conn.execute("SELECT * FROM compensations WHERE id=%s", (comp_id,)).fetchone()
        if not comp:
            return "missing", 0
        # claim it first: a second tap finds undone=1 and does nothing
        cur = conn.execute("UPDATE compensations SET undone=1 WHERE id=%s AND undone=0", (comp_id,))
        if cur.rowcount == 0:
            return "already", 0
        count = 0
        for a in json.loads(comp["affected"]):
            sub = conn.execute("SELECT end_date, renewed_to FROM subscriptions WHERE id=%s", (a["id"],)).fetchone()
            if not sub:
                continue  # deleted since
            new_end = (date.fromisoformat(sub["end_date"]) - timedelta(days=comp["days"])).isoformat()
            conn.execute("UPDATE subscriptions SET end_date=%s WHERE id=%s", (new_end, a["id"]))
            if not sub["renewed_to"]:
                _rearm_reminders(conn, a["id"], new_end, today)
            count += 1
        conn.commit()
    return "ok", count


# ---------- undo ----------

def latest_entry_by(logged_by: str, within_hours: int = 24):
    """
    The most recent sale/subscription this person logged in the last `within_hours`.
    Returns ("sale"|"sub", row) or None. Rows logged before timestamps existed are ignored.
    """
    with get_conn() as conn:
        sale = conn.execute(
            "SELECT * FROM sales WHERE logged_by=%s AND created_at IS NOT NULL "
            "AND created_at > now() - make_interval(hours => %s) ORDER BY created_at DESC, id DESC LIMIT 1",
            (logged_by, within_hours),
        ).fetchone()
        sub = conn.execute(
            "SELECT * FROM subscriptions WHERE logged_by=%s AND created_at IS NOT NULL "
            "AND created_at > now() - make_interval(hours => %s) ORDER BY created_at DESC, id DESC LIMIT 1",
            (logged_by, within_hours),
        ).fetchone()
    if sale and sub:
        return ("sale", sale) if sale["created_at"] >= sub["created_at"] else ("sub", sub)
    if sale:
        return "sale", sale
    if sub:
        return "sub", sub
    return None


def is_renewal_target(sub_id: int) -> bool:
    """True if this subscription was created by renewing an earlier one."""
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM subscriptions WHERE renewed_to=%s", (sub_id,)).fetchone() is not None


def undo_subscription(sub_id: int) -> bool:
    """Delete a subscription; if it was created by a one-tap renewal, reopen the original."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE subscriptions SET renewed_to=NULL, active=1, reminded_due=0 WHERE renewed_to=%s",
            (sub_id,),
        )
        cur = conn.execute("DELETE FROM subscriptions WHERE id=%s", (sub_id,))
        conn.commit()
        return cur.rowcount > 0


# ---------- suppliers ----------

def supplier_report():
    """
    Returns dict(suppliers=[...], comparisons=[...]).
    suppliers: per supplier -> deals, total_cost, revenue, profit, margin_pct (profit / revenue).
    comparisons: items bought from 2+ suppliers -> avg cost per supplier, cheapest first.
    """
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT MIN(supplier) AS supplier, COUNT(*) AS deals, SUM(cost_price) AS total_cost,
                   SUM(sold_price) AS revenue, SUM(profit) AS profit
            FROM (
                SELECT supplier, cost_price, sold_price, profit FROM sales WHERE COALESCE(supplier,'') <> ''
                UNION ALL
                SELECT supplier, cost_price, sold_price, profit FROM subscriptions WHERE COALESCE(supplier,'') <> ''
            ) t
            GROUP BY LOWER(supplier)
            ORDER BY profit DESC
            """
        ).fetchall()
        per_item = conn.execute(
            """
            SELECT MIN(item) AS item, MIN(supplier) AS supplier, COUNT(*) AS deals, AVG(cost_price) AS avg_cost
            FROM (
                SELECT item, supplier, cost_price FROM sales WHERE COALESCE(supplier,'') <> ''
                UNION ALL
                SELECT item, supplier, cost_price FROM subscriptions WHERE COALESCE(supplier,'') <> ''
            ) t
            GROUP BY LOWER(item), LOWER(supplier)
            """
        ).fetchall()

    suppliers = []
    for r in rows:
        revenue = r["revenue"] or 0.0
        suppliers.append({
            "supplier": r["supplier"], "deals": r["deals"], "total_cost": r["total_cost"],
            "revenue": revenue, "profit": r["profit"],
            "margin_pct": (r["profit"] / revenue * 100) if revenue > 0 else 0.0,
        })

    by_item = {}
    for r in per_item:
        by_item.setdefault(r["item"].lower(), {"item": r["item"], "options": []})["options"].append(
            {"supplier": r["supplier"], "avg_cost": r["avg_cost"], "deals": r["deals"]}
        )
    comparisons = []
    for entry in by_item.values():
        if len(entry["options"]) >= 2:
            entry["options"].sort(key=lambda o: o["avg_cost"])
            comparisons.append(entry)
    comparisons.sort(key=lambda e: e["item"].lower())
    return {"suppliers": suppliers, "comparisons": comparisons}


# ---------- period totals (morning summary) ----------

def period_totals(start_iso: str, end_iso: str):
    """Sales by sale_date and subscriptions by start_date, inclusive range of ISO date strings."""
    with get_conn() as conn:
        s = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(sold_price),0) AS revenue, COALESCE(SUM(profit),0) AS profit "
            "FROM sales WHERE sale_date >= %s AND sale_date <= %s", (start_iso, end_iso)
        ).fetchone()
        u = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(sold_price),0) AS revenue, COALESCE(SUM(profit),0) AS profit "
            "FROM subscriptions WHERE start_date >= %s AND start_date <= %s", (start_iso, end_iso)
        ).fetchone()
    return {
        "sales_n": s["n"], "subs_n": u["n"],
        "revenue": s["revenue"] + u["revenue"], "profit": s["profit"] + u["profit"],
    }


# ---------- product catalog ----------

def save_product(kind: str, name: str, price, cost, duration, supplier):
    """Create, or update if a product with the same kind+name already exists. Returns (id, created)."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM products WHERE kind=%s AND LOWER(name)=LOWER(%s)", (kind, name)
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE products SET name=%s, default_price=%s, default_cost=%s, default_duration=%s, "
                "default_supplier=%s WHERE id=%s",
                (name, price, cost, duration, supplier, row["id"]),
            )
            conn.commit()
            return row["id"], False
        cur = conn.execute(
            "INSERT INTO products (kind, name, default_price, default_cost, default_duration, default_supplier) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (kind, name, price, cost, duration, supplier),
        )
        new_id = cur.fetchone()["id"]
        conn.commit()
        return new_id, True


def list_products(kind=None):
    with get_conn() as conn:
        if kind:
            return conn.execute(
                "SELECT * FROM products WHERE kind=%s ORDER BY LOWER(name)", (kind,)
            ).fetchall()
        return conn.execute("SELECT * FROM products ORDER BY kind, LOWER(name)").fetchall()


def get_product(product_id: int):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM products WHERE id=%s", (product_id,)).fetchone()


def delete_product(product_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM products WHERE id=%s", (product_id,))
        conn.commit()
        return cur.rowcount > 0


# ---------- assigning sellers to existing records ----------

def _seller_table(kind: str):
    return ("sales", "sale_date") if kind == "sale" else ("subscriptions", "start_date")


def set_seller(kind: str, ids, seller):
    """Set (or clear, with seller=None) the seller on the given ids. Returns the ids that existed."""
    table, _ = _seller_table(kind)
    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE {table} SET seller=%s WHERE id = ANY(%s) RETURNING id", (seller, list(ids))
        )
        found = sorted(r["id"] for r in cur.fetchall())
        conn.commit()
    return found


def next_unassigned(kind: str, skip_ids=()):
    """Oldest record with no seller (ignoring skip_ids). Returns (row or None, how many are left)."""
    table, _ = _seller_table(kind)
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT * FROM {table} WHERE COALESCE(seller, '') = '' AND NOT (id = ANY(%s)) "
            f"ORDER BY id ASC LIMIT 1", (list(skip_ids),)
        ).fetchone()
        left = conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} WHERE COALESCE(seller, '') = '' AND NOT (id = ANY(%s))",
            (list(skip_ids),),
        ).fetchone()["n"]
    return row, left


def count_unassigned(kind: str) -> int:
    table, _ = _seller_table(kind)
    with get_conn() as conn:
        return conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} WHERE COALESCE(seller, '') = ''"
        ).fetchone()["n"]


def count_unassigned_for_customer(kind: str, customer: str, exclude_ids=()) -> int:
    table, _ = _seller_table(kind)
    with get_conn() as conn:
        return conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} WHERE LOWER(customer) = LOWER(%s) "
            f"AND COALESCE(seller, '') = '' AND NOT (id = ANY(%s))",
            (customer, list(exclude_ids)),
        ).fetchone()["n"]


def assign_customer_unassigned(kind: str, customer: str, seller: str, exclude_ids=()):
    """Give `seller` to every still-unassigned record of this customer. Returns the ids changed."""
    table, _ = _seller_table(kind)
    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE {table} SET seller=%s WHERE LOWER(customer) = LOWER(%s) "
            f"AND COALESCE(seller, '') = '' AND NOT (id = ANY(%s)) RETURNING id",
            (seller, customer, list(exclude_ids)),
        )
        ids = sorted(r["id"] for r in cur.fetchall())
        conn.commit()
    return ids


# ---------- personal spending ----------
def add_personal_spend(spend_date, amount, category, note):
    with get_conn() as conn:
        row = conn.execute("INSERT INTO personal_spends (spend_date, amount, category, note) "
                           "VALUES (%s, %s, %s, %s) RETURNING id", (spend_date, amount, category, note)).fetchone()
        conn.commit()
    return row["id"]


def list_personal_spends(ym):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM personal_spends WHERE LEFT(spend_date, 7) = %s "
                            "ORDER BY spend_date DESC, id DESC", (ym,)).fetchall()


def delete_personal_spend(spend_id):
    with get_conn() as conn:
        row = conn.execute("DELETE FROM personal_spends WHERE id = %s RETURNING id", (spend_id,)).fetchone()
        conn.commit()
    return row is not None


def personal_budgets():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM personal_budgets ORDER BY category").fetchall()
    return {r["category"]: r["amount"] for r in rows}


def set_personal_budget(category, amount):
    with get_conn() as conn:
        if amount:
            conn.execute("INSERT INTO personal_budgets (category, amount) VALUES (%s, %s) "
                         "ON CONFLICT (category) DO UPDATE SET amount = EXCLUDED.amount", (category, amount))
        else:
            conn.execute("DELETE FROM personal_budgets WHERE category = %s", (category,))
        conn.commit()


def personal_backup():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM personal_spends ORDER BY id").fetchall()
    return {"personal_spends": [dict(r) for r in rows], "personal_budgets": personal_budgets(),
            "personal_goals": list(personal_goals().values())}


def personal_spends_between(first, last):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM personal_spends WHERE spend_date BETWEEN %s AND %s",
                            (first, last)).fetchall()


def personal_goals():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM personal_goals ORDER BY name").fetchall()
    return {r["name"]: dict(r) for r in rows}


def set_personal_goal(name, target):
    with get_conn() as conn:
        if target:
            conn.execute("INSERT INTO personal_goals (name, target) VALUES (%s, %s) "
                         "ON CONFLICT (name) DO UPDATE SET target = EXCLUDED.target", (name, target))
        else:
            conn.execute("DELETE FROM personal_goals WHERE name = %s", (name,))
        conn.commit()


def add_personal_saving(name, amount):
    with get_conn() as conn:
        row = conn.execute("UPDATE personal_goals SET saved = saved + %s WHERE name = %s RETURNING name",
                           (amount, name)).fetchone()
        conn.commit()
    return row is not None


def get_setting_value(key):
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=%s", (key,)).fetchone()
    return row["value"] if row else None


def set_setting_value(key, value):
    with get_conn() as conn:
        conn.execute("INSERT INTO settings (key, value) VALUES (%s, %s) "
                     "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (key, value))
        conn.commit()


def first_personal_spend_date():
    with get_conn() as conn:
        return conn.execute("SELECT MIN(spend_date) AS d FROM personal_spends").fetchone()["d"]


def lapsed_subscriptions(today):
    """Customer + item pairs whose latest subscription has ended and was never renewed or bought again."""
    latest = {}
    for r in all_subscriptions():
        key = ((r["customer"] or "").strip().lower(), (r["item"] or "").strip().lower())
        if key not in latest or r["end_date"] > latest[key]["end_date"]:
            latest[key] = r
    rows = [dict(r) for r in latest.values() if r["end_date"] < today.isoformat() and not r.get("renewed_to")]
    return sorted(rows, key=lambda r: r["end_date"], reverse=True)
