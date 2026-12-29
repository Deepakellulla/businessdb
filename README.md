# Business Tracker Telegram Bot

Tracks your sales and customer subscriptions (price, cost, profit) and
automatically reminds you before — and when — a subscription ends.

### Interface

- **Tap the ☰ menu button** next to the text box (or send `/menu`) for a button-based menu — no need to remember commands.
- **Guided data entry**: `/newsale` and `/newsub` walk you through each field with a step counter ("Step 3/6"), quick-tap buttons for common choices (skip customer, no discount, payment method, subscription duration), and free-text entry wherever a number or name is needed.
- **Review before saving**: every new sale/subscription ends with a summary screen — tap ✅ Confirm & Save, 🔁 Start Over, or ❌ Cancel. Nothing is written to the database until you confirm.

## What it does

**Log**
- `/newsale` — log a one-time sale. Asks: item (or tap a saved product), customer, **which platform they bought from** (📱 WhatsApp / ✈️ Telegram / 📸 Instagram / other, optional) and their contact there, **seller**, date (tap Today or type a past date to backfill), price, discount, cost, **supplier**, payment method, **paid / part-paid / unpaid** — then a review screen with ✅ Confirm / 🔁 Start Over / ❌ Cancel. Nothing is saved until you confirm. The review screen warns about loss-making or low-margin sales.
- `/newsub` — same, for subscriptions, plus the platform they bought from (and their contact there) and a duration (30 / 90 / 365 days, any number, or **🔓 Lifetime**). Lifetime subscriptions never trigger renewal reminders.
- `/undo` — took the wrong entry? Deletes the last sale/subscription *you* logged, within the last 24 hours (asks first). Undoing a renewal re-opens the original subscription.

**Money owed**
- `/dues` — everyone who hasn't paid in full, with the balance, and the total owed to you.
- `/receive sale 12 500` / `/receive sub 5` — record a payment against a sale or subscription (leave the amount off for the full remaining balance).

**Renewals**
- `/expiring [days]` — subscriptions ending in the next N days (default 7), with a 💬 WhatsApp button per customer who has a phone number.
- `/renew <id>` (or `/renew <id> due` if they haven't paid yet) — one-tap renewal at the same price. If the old one still has days left, they carry over, so renewing early doesn't cost the customer anything.
- **Reminder messages** (3 days before, and when it ends) now come with 🔁 *Renew (paid)* / 🕓 *Renew (pay later)* buttons and a 💬 *WhatsApp the customer* button that opens a chat with the renewal message already typed.
- `/setphone Alice Smith 9876543210` — add a phone number to a customer's existing subscriptions.

**Adding sellers to older entries** (owner only)
- `/assignseller` — walks through subscriptions that have no seller, oldest first, one at a time: tap a seller, type a new name, or skip. If a customer has several unassigned entries, it asks whether to give them all the same seller. `/assignseller sales` does the same for sales. Your Google Sheet updates when you finish or tap Stop; a session ends by itself after 10 idle minutes.
- `/setseller sub 5,6,9-12 Ravi` — set one seller on specific entries in one go (IDs from `/subs`; `sale` instead of `sub` for sales; use `-` as the name to clear a seller).
- `/subs` tells you how many active subscriptions still have no seller.

**Reports**
- `/summary` — yesterday's sales and profit, this month so far, what's expiring this week, what you're owed. **Also sent to you automatically every morning** (08:00 by default).
- `/stats` · `/monthly` (`/monthly 12`, `/monthly 2026-05`) · `/top` (customers, products, sellers) · `/abc` · `/renewal`
- `/suppliers` — each supplier's total spend, profit and margin, plus "same item, different suppliers" price comparisons so you can see who's cheapest.
- `/subs` · `/sales` · `/customer <name>` · `/search <keyword>`

**Saved products (owner sets up, everyone uses)**
- `/addproduct` — save a regular item or plan with its default price, cost, duration and supplier. It then appears as a tap button in `/newsale` / `/newsub` and pre-fills the price, cost and duration.
- `/products` — list them · `/delproduct <id>` — remove one.

**Data**
- `/export` (CSV) · `/backup` (JSON, includes products) · `/syncsheets` (see Google Sheets below)
- `/expense`, `/expenses`, `/editexpense`, `/delexpense`, `/recurring`, `/month` — expenses and month-end net profit (see *Expenses and month-end profit*)
- `/adreturn` — what each platform's ads brought in · `/costs` — supplier cost changes (see *Ad return* and *Cost-creep alerts*)
- `/newtrial`, `/trials`, `/deltrial` — free trials (see *Free trials*) · `/compensate`, `/compensations` — add days after an outage (see *Outage compensation*) · `/health`, `/testalert` — alerts (see *Alerts when something breaks*)
- `/syncusernames` — re-check every saved Telegram ID right now and update any changed usernames (see *Customers' Telegram* below)
- `/editsale <id>` / `/editsub <id>` (or `/edit sale <id>` / `/edit sub <id>`) — open an entry and change **any field** (item, customer, Telegram username, date, prices, discount, payment method, amount paid, seller, supplier; for subscriptions also phone, start and end date). Tap a field, send the new value, repeat, then tap Done. Profit, gross price and the paid/due amount are recalculated automatically.
- `/deletesale <id>` / `/deletesub <id>` — remove an entry (find IDs in `/sales`, `/subs`, `/dues`)
- `/menu` — everything above as tappable buttons

### Payment method & discounts

`/newsale` and `/newsub` now ask two extra questions:
- **Price before discount, then discount amount** — the bot works out the net amount actually received and the profit off that. `/stats` shows total discounts given, and gross vs. net revenue, whenever any discount has been logged.
- **Payment method** — pick Cash / UPI / Card / Other from the on-screen keyboard (or type your own). `/stats` breaks down revenue and profit per payment method, useful for reconciling against your bank/UPI statements.

Both fields are optional in spirit — just send `0` for no discount, and whichever payment method fits.

### Multi-staff access

By default only the person who first ran `/start` (the "owner") can log or change data.
To let someone else on your team use the bot:

1. They message the bot and send `/myid` to get their Telegram user ID
2. You (the owner) run `/addstaff <their_id> <their name>`
3. They can now use `/newsale`, `/newsub`, `/export`, etc. Everything they log is tagged with who logged it (visible in `/export` and `/sales`).
4. `/staff` lists everyone with access; `/removestaff <id>` revokes it.

Only the owner receives subscription reminders — staff can log data but reminders always go to the owner's chat.
- Daily reminders sent automatically:
  - **3 days before** a subscription ends (configurable)
  - **On the day** it ends (subscription is then marked inactive)

### Storage

Data lives in a **PostgreSQL** database — nothing is stored on the bot's local disk, so it's safe to redeploy or restart without losing data (unlike a local SQLite file). You'll need a Postgres connection string; see setup options below.

## 1. Create your bot

1. Open Telegram, message **@BotFather**
2. Send `/newbot`, follow the prompts
3. Copy the token it gives you (looks like `123456789:AAExample...`)

## 2. Set up PostgreSQL

Pick whichever fits you:

**Already have one?** Skip to step 3 — you just need its connection string in the form `postgresql://user:password@host:5432/dbname`.

**Free hosted Postgres (easiest, no server to manage):**
- [Neon](https://neon.tech) or [Supabase](https://supabase.com) — both have a free tier, sign up, create a project, and copy the connection string it gives you (include `?sslmode=require`).
- Railway also offers a Postgres add-on if you're already deploying there — one click from your project dashboard.

**Local Docker (for testing on your own machine):**
```bash
docker run --name business-bot-db -e POSTGRES_PASSWORD=devpass \
  -e POSTGRES_DB=businessbot -p 5432:5432 -d postgres:16
```
Connection string: `postgresql://postgres:devpass@localhost:5432/businessbot`

The bot creates all its tables automatically on first run — no manual schema setup needed.

## 3. Configure

```bash
cp .env.example .env
```

Edit `.env`: paste your bot token into `BOT_TOKEN`, and your connection string into `DATABASE_URL`. Adjust `REMINDER_HOUR` /
`REMINDER_DAYS_BEFORE` if you want reminders at a different time or lead time
(server's local time zone is used).

### Timezone and daily jobs

Servers run in UTC. Set **`TIMEZONE`** (e.g. `Asia/Kolkata`) so that:
- the **date stamped on each entry** is your local date (otherwise a sale logged at 1 am can land on yesterday, which moves profit into the wrong month), and
- **reminders and the morning summary** fire at *your* 9:00 / 8:00, not UTC's.

If you don't set it, it uses `TZ` if present, otherwise `Asia/Kolkata`. (Earlier versions of this README said `TZ` alone was enough for reminders — it wasn't; the scheduler ignored it and ran in UTC.)

| Variable | Default | What it does |
|---|---|---|
| `TIMEZONE` | `Asia/Kolkata` | Timezone for entry dates and the daily jobs |
| `REMINDER_HOUR` / `REMINDER_MINUTE` | `9` / `0` | When subscription reminders go out |
| `REMINDER_DAYS_BEFORE` | `3` | How many days ahead of expiry to warn you |
| `MORNING_SUMMARY_HOUR` / `_MINUTE` | `8` / `0` | When the daily summary is sent (`-1` turns it off) |
| `TG_SYNC_HOUR` / `_MINUTE` | `3` / `0` | When customers' Telegram usernames are re-checked (`-1` turns it off) |
| `MIN_MARGIN_PCT` | `10` | The review screen warns when profit ÷ amount charged is below this % |
| `DEFAULT_COUNTRY_CODE` | `91` | Added to 10-digit phone numbers for WhatsApp links |
| `WHATSAPP_MESSAGE` | *(a friendly default)* | Text pre-filled in the WhatsApp button. Placeholders: `{customer}` `{item}` `{end_date}` |

## 4. Run locally (optional, for testing)

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Then message your bot on Telegram and send `/start` — this registers your
chat as the one that receives reminders.

## 5. Deploy to a cloud host

### Railway
1. Push this folder to a GitHub repo
2. On [railway.app](https://railway.app) → New Project → Deploy from GitHub repo
3. Add environment variables `BOT_TOKEN` and `DATABASE_URL` (Railway → Variables tab). If you added Railway's Postgres plugin to the same project, it gives you a `DATABASE_URL` automatically — just reference it.
4. Railway auto-detects the `Procfile` and runs `python main.py` as a worker
5. No disk/volume needed — your data lives in Postgres, not on the bot's filesystem.

### Render
1. Push to GitHub, then on [render.com](https://render.com) → New → **Background Worker** (not "Web Service" — this bot uses polling, not a web port)
2. Build command: `pip install -r requirements.txt`
3. Start command: `python main.py`
4. Add `BOT_TOKEN` and `DATABASE_URL` under Environment
5. No Render Disk needed — same reason as above.

### Any VPS (Ubuntu, etc.)
```bash
git clone <your-repo>
cd telegram_business_bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then edit BOT_TOKEN and DATABASE_URL
# run permanently with systemd or:
nohup python main.py &
```

## Expenses and month-end profit (owner only)

Log what you spend, and at month-end see how much profit you actually kept.

- **`/expense`** — amount → category (tap one, or type your own, e.g. *Packaging*) → optional note → date (Today / Yesterday / type a past date) → **repeat every month?** → review → save. A repeat of the same amount + category + date is flagged as a likely duplicate first.
- **Every month automatically:** choose *Every month* for rent, salaries, tool subscriptions… and the bot adds it on the same day each month (on the last day in shorter months; if the bot was down that day it catches up). **`/recurring`** lists them with a 🛑 Stop button — past months stay as they are.
- **`/month`** — the report. Also `/month last`, `/month 2026-10`, `/month oct`, or `/monthly 2026-10`. It shows revenue, cost of what you sold, **gross profit**, expenses by category, the cost of free trials, and the bottom line — **NET PROFIT (what you keep)** or a **NET LOSS** — plus how it compares with the month before, and how much was actually collected vs. still owed. ⬅️ / ➡️ buttons flip between months.
- **Automatic:** on the 1st of every month you get *last month's result* without asking (once — and if the bot was down that day, the next day). The morning summary adds a **"This month so far"** line (revenue, expenses, net). `/monthly` shows net profit per month.
- **`/expenses [month]`** lists a month's expenses with a 🗑 delete button (asks first); **`/editexpense <id>`** changes the amount, category, note or date; `/delexpense <id>` deletes directly.
- Included in `/export` (expenses CSV) and `/backup`.

**How the numbers are worked out:** *gross profit* is exactly what `/stats` and `/monthly` already showed (sales counted on their sale date, subscriptions on their start date; renewals count in the month they're renewed). **Net profit = gross profit − that month's expenses − what free trials cost you.** Expenses count in the month of their *date*.

**Owner only:** all of this — including the expense lines in `/summary` and `/monthly` — is hidden from staff, because expenses include things like salaries. `FINANCE_HOUR`/`FINANCE_MINUTE` (default 07:30) set when recurring expenses are added and the monthly report is sent; `-1` turns that job off.

## Personal spending (owner only)

Kept apart from business expenses, so it never changes net profit.

- `/spend 250 food chai` logs a spend (amount, one-word category, optional note)
- `/budget food 5000` sets a monthly limit, `0` removes it; you are warned from 80%
- `/myspends` or `/myspends last` shows totals and what is left
- `/delspend 12` deletes a wrong entry
- `/spend 250` shows category buttons; with a limit set you also see a safe amount per day
- A reminder at 21:00 if nothing was logged that day (`SPEND_REMINDER_HOUR`)
- `/week` compares the last 7 days with the 7 before; it is also sent on Sundays
- `/goal phone 20000`, `/save phone 500`, `/goals` track savings goals

- `/streak` counts days with no "want" spending; `/wants eatingout shopping` chooses the wants
- `/myreport [month]` sends a chart against the month before (also sent on the 1st)

## Never renewed, backups and deleting

- `/lapsed` lists customers whose subscription ended and was never renewed, with a CSV
- `/backup` is owner-only, and a backup is sent to the owner nightly (`BACKUP_HOUR`, default 23:30)
- `/deletesale` and `/deletesub` are owner-only and ask before deleting; staff use `/undo`

## Ad return — what your ads actually brought in (owner only)

When you log an ad expense, the bot asks **which platform the customers from that ad end up buying on**. It then matches ad spend with the sales on that platform:

- Log it as usual with `/expense` — any category like *Ads, Instagram ads, Marketing, Promotion…* asks for the platform (it suggests the one named in the category, plus the standard three and any platform you already use). Choose **Not for one platform** to skip. A monthly ad budget (*Every month*) keeps its platform each month, and `/editexpense` can add or change the platform later.
- **`/adreturn`** (default: last 3 months) · `/adreturn 1m` · `/adreturn 6m` · `/adreturn last` · `/adreturn 2026-10`. For each platform with ad spend it shows: the ads, the sales on that platform and how many times the ad spend that is (**4.0×**), gross profit **minus the ads** and the return on it, **new customers and the cost per new customer**, and a plain verdict — *✅ Paying for itself* or *🔻 Not paying back yet*. It also lists platforms that sell **with no ad spend**, ad-like spend you forgot to tag, and orders with no platform recorded. `/month` gets a one-line summary.
- **"New customer"** = a named customer whose very first purchase ever (sale or subscription) was in the period, counted under the platform of that purchase.
- **Read it fairly:** ads can take weeks to pay off, so judge over 2–3 months, and the bot flags when there are fewer than 3 new customers ("too early to be sure"). The match assumes ad spend on a platform brings customers who buy on that same platform — if your Facebook ads send people to buy on WhatsApp, tag the ad *WhatsApp*.

## Cost-creep alerts — when your supplier raises prices (owner gets the alert)

Every time you save a sale or subscription, the bot compares what you paid with the last time you bought the **same thing**. If it's gone up by 10% or more, the owner gets a message right after the confirmation, whoever saved it:

> 📈 **Cost went up:** Netflix (1 month, SupA)
> Cost: 120.00 → **150.00** (+25%) — last bought at 120.00 on 2026-11-20
> On this subscription (sold at 199.00) your margin falls from **40%** to **25%**.
> To keep a 40% margin you'd need to charge about **249.00**.
> [📝 Update saved cost to 150.00]

- **"Same thing"** = same product + same supplier + same plan length (1-month, 3-month and 12-month plans are never compared with each other; neither are two suppliers; one-time sales are compared with each other).
- It compares only with the **most recent** entry, so you hear about a rise once (the next entry at the new cost matches), and back-dating an old entry never raises a false alarm. A cost drop isn't pushed — it shows in `/costs`. A jump of 5× or more also says *double-check it isn't a typo*.
- The **📝 Update saved cost** button changes the product's default cost (the one `/addproduct` saved), so new entries start from the new price.
- **`/costs [days]`** (default 90) lists every product whose cost changed recently: what went **up**, what came **down**, since when, and the margin before → after at your latest selling price.
- Change the sensitivity with `COST_ALERT_PCT` (default `10`; `0` turns the alerts off).

## Free trials

For customers who try before they pay.

- `/newtrial` — customer, where they came from (and their contact), product, trial length (1/3/7/14 days or type it) and what the trial costs you. Review, confirm.
- **Reminders** — the day before a trial ends, and on the last day, you get a message with **🔁 Convert to paid** and **🙅 Not interested** buttons plus tap-to-message buttons (WhatsApp with the text already written, Telegram, Instagram).
- **🔁 Convert to paid** opens a new-subscription form with customer, platform, contact, product and seller already filled in (and price/cost/duration too if the product is saved with `/addproduct`). When you confirm, the trial is marked converted.
- Logging a normal `/newsub` for the same customer and product also marks their trial converted automatically.
- `/trials` — running trials, ended ones waiting for a decision, and the numbers for the last 90 days (started / converted / lost, **conversion rate**, total trial cost). Trials nobody decided on for 14 days after they ended count as lost. The morning summary mentions trials that need attention.
- `/deltrial <id>` removes one logged by mistake. Trials are included in `/backup`.

## Outage compensation (owner)

A product was down for 2 days → add 2 days to everyone who has it, in one go.

- `/compensate` (guided) or `/compensate 2 Netflix` (days + product up front; `/compensate Netflix 2` and partial names like `netf` work too). Then an optional **reason** and whether to **notify** customers.
- It extends every subscription of that product that is **running right now** — not ones that already ended, haven't started, were replaced by a renewal, or are lifetime. Reminders are re-armed for the new end dates, and the Google Sheet is refreshed.
- **Notifying**: customers with a saved Telegram ID who have started your bot are messaged automatically ("Hi Ann! Netflix had a service outage, so we've added 2 days… your new end date is …"). For everyone else you get a row of buttons that open WhatsApp / Telegram / Instagram **with that message already written** — one tap each. People with no contact saved are listed by name.
- Every compensation is saved and gets an **↩️ Undo** button (owner only, works once; it takes the days back off from each subscription's *current* end date, so edits you made later are kept). `/compensations` lists recent ones. The change is all-or-nothing: if anything fails half-way, nothing is changed.

## Duplicate warning

When you tap **Confirm & Save** and the entry looks like one already saved, the bot stops and shows it first:

- **Customer given:** same customer + product + date as an existing sale/subscription (capital letters ignored). Also checked for new trials (a customer with a running trial of the same product).
- **Walk-in sale (no customer):** same product, date and price, logged by the same person in the last 10 minutes — the classic double-tap.
- Buttons: **✅ Save anyway**, **📝 Back to review**, **❌ Cancel**. It never blocks you for good, and if the check itself fails the entry just saves.

## Alerts when something breaks

The bot messages **you** (the owner) when something goes wrong, so you find out in minutes instead of when a customer complains:

- an error while handling any command or button — with *what was being done* (e.g. `sent: /editsub 5`, by whom), the error and the file/line;
- a failed save, a failed Google Sheets sync, a failed daily job (reminders, summary, username check);
- the database becoming unreachable — and a 🟢 message when it's back;
- a second copy of the bot running (Telegram "409 Conflict" — the cause of commands randomly doing nothing). It's only reported if it lasts over a minute, because a few seconds of overlap while a new version deploys is normal. To find the stray copy fast: in @BotFather send `/revoke`, pick the bot, and put the new token in `BOT_TOKEN` — every other copy stops at once;
- an unstable connection to Telegram (only after several errors in a few minutes — one-off timeouts are normal);
- the bot crashing on start-up or while running.

It won't flood you: the same error is reported once per 15 minutes (with a "+N more" count), and there's a cap of 12 alerts an hour. Passwords and tokens are stripped from every alert.

- `/testalert` sends a test alert through the real path so you know it will reach you. `/health` shows database status, uptime and recent errors.
- **When the whole bot is down** it can't tell you itself. For that, make a free check at [healthchecks.io](https://healthchecks.io) (period 10 min, grace 10 min), put its ping URL in `HEALTHCHECK_URL`, and add your email/Telegram as the alert channel. The bot pings it every 5 minutes (and pings the `/fail` address when the database is down); if the pings stop, healthchecks.io alerts you.
- Optional `OWNER_CHAT_ID` (your ID from `/myid`) lets the bot alert you even if the database is the thing that's down.

## Where the customer bought from (platform + contact)

`/newsale` and `/newsub` ask **which platform** the customer bought from, then ask for the matching contact:

| Platform | What the bot asks for | What you get |
|---|---|---|
| 📱 **WhatsApp** | their phone number | one-tap WhatsApp button (pre-filled renewal message) on reminders |
| ✈️ **Telegram** | numeric ID (best) or @username | button that opens their Telegram chat; username kept up to date (see below) |
| 📸 **Instagram** | their Instagram username | button that opens their Instagram profile |
| 🌐 **Other** | just a name you type (Facebook, Website, Walk-in…) | recorded for your reports, no contact step |

Everything is optional — tap **Skip** at any step. If the customer has bought before, you get a **✅ Same as before** button and a **✅ Use saved…** button, so repeat customers take two taps.

The platform and contact show on the review screen, in `/dues`, `/expiring`, `/customer`, the CSV exports and the Google Sheet. Reminders show the button for the platform they bought from **first**, then any other contact you have for them. Fix or add anything later with `/editsale` / `/editsub` — choosing a platform there jumps straight to the matching contact field. Entries logged before this feature simply have no platform until you set one.

## Customers' Telegram (@username ⇄ numeric ID, kept up to date)

Give the bot **either** the customer's @username **or** their numeric ID — it finds the other one and keeps the username current if they ever change it.

- In `/newsale` / `/newsub` / `/newtrial` (or `/editsale` / `/editsub` → Telegram) send `@alice` **or** `123456789`. The bot answers right away: `✅ Found them: ID 123456789 (@alice)` or `✅ Found them: @alice`.
- **How it knows:** Telegram only reveals who someone is when *they* contact the bot. So the bot remembers the ID + username of everyone who opens it (presses **Start** or sends any message). That memory is what turns a username into an ID and back. For a username it has never seen, it also asks Telegram directly.
- **Not found yet?** The contact is saved as you typed it, you're told to ask the customer to open the bot (the message includes the bot's link) and press Start — and **the missing half is filled in automatically the moment they do**. You get one short message when that happens. A customer can also send `/myid` to get their numeric ID.
- **Changes are caught instantly**, not just daily: if a customer changes or removes their username and then messages the bot, every one of their entries is updated and you're told (`@old → @new`). Changing only capital letters is updated silently.
- **Every day** (at `TG_SYNC_HOUR`, default 3 AM) the bot also re-checks every saved ID, and tries again for usernames still waiting for an ID. `/syncusernames` does the same check on demand and says how many IDs it found / usernames it updated / contacts it can't see yet.
- Adding an ID to one entry also links the customer's other entries (matched by name) that have no ID yet.
- Reminders and `/expiring` get a **✈️ Message on Telegram** button using the current username. If someone has no public username, the ID is kept and the button is hidden until they set one.

**What the bot remembers about people who message it:** their numeric Telegram ID, current username and first name (table `tg_seen`) — nothing else, and never message contents. It's used only for the matching above.

## Google Sheets sync (optional)

Every sale and subscription can automatically appear in a Google Sheet the moment you log it — good for sharing with an accountant, or just viewing your data outside Telegram.

**1. Create a Google Cloud service account**
- [console.cloud.google.com](https://console.cloud.google.com) → create a project → **APIs & Services → Library** → enable **Google Sheets API**
- **APIs & Services → Credentials → Create Credentials → Service Account** → give it any name
- Open the service account → **Keys** tab → **Add Key → Create new key → JSON** → downloads a `.json` file
- Copy the service account's email (shown on its page, looks like `xxx@your-project.iam.gserviceaccount.com`)

**2. Share your Sheet**
- Create or open a Google Sheet
- **Share** → paste in the service account email → give it **Editor** access
- Copy the spreadsheet ID from the URL: `docs.google.com/spreadsheets/d/`**`THIS_PART`**`/edit`

**3. Encode the credentials file**

The bot reads credentials from one environment variable, so the JSON key needs to become a single base64 string:
```bash
# Mac/Linux
base64 -i your-key-file.json | tr -d '\n'
```
```powershell
# Windows PowerShell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("your-key-file.json"))
```

**4. Set the environment variables**

Add to your `.env` (or your host's Variables tab):
- `GOOGLE_SHEETS_CREDENTIALS_B64` = the base64 string from step 3
- `GOOGLE_SHEETS_SPREADSHEET_ID` = the ID from step 2

Restart the bot. It rewrites the Sheet tabs on every startup, so the columns always match the database. (Run `/syncsheets` any time to force it.) From then on, every `/newsale` and `/newsub` pushes to the Sheet automatically — two tabs are created for you, "Sales" and "Subscriptions."

If Sheets sync ever fails (bad credentials, API quota, etc.), it fails silently in the background and never blocks saving your data to the bot's own database — check the bot's logs if entries stop showing up in the Sheet, and re-run `/syncsheets` to catch up once fixed.

Tabs created: **Sales**, **Subscriptions** (with Seller, Supplier, Amount Paid and Balance Due columns) and **Monthly Summary**. After an edit, delete, `/undo`, `/receive` or `/renew`, the tabs are refreshed in the background so a deleted entry doesn't linger in the Sheet. Because the tabs are regenerated from the database, **don't type notes into them** — they will be overwritten. Put your own analysis in a separate tab.

## Notes / things you may want to extend later

- Reminder time uses the **server's** local time zone, not yours — set `REMINDER_HOUR` accordingly, or set the `TZ` environment variable on your host (e.g. `TZ=Asia/Kolkata`).
- To edit/delete a logged sale or subscription directly at the database level (bypassing `/editsale` etc.), connect with `psql "$DATABASE_URL"` or a GUI tool like TablePlus/pgAdmin.
- `/backup` gives you an application-level JSON export. For database-level backups/point-in-time recovery, check what your Postgres host offers — Neon, Supabase, and Railway all include automated backups on their free/paid tiers.

## Tests

`tests/` runs the real bot code against a throw-away embedded PostgreSQL with Telegram faked — see `tests/README.md`. Run `python -m tests.run_all` before deploying.

## Updating the bot safely

Each release changes several files that depend on each other (for example `flow.py` calls functions in `tgsync.py`). **Always copy the whole release, not just some files** — the easiest way is to replace the entire folder with the release zip. If files from different releases get mixed, the bot notices at start-up (`selfcheck.py` reads the files and checks that everything one file uses really exists in the other), logs exactly which file is out of date, messages the owner, and refuses to start instead of failing later in front of a customer. `SKIP_SELFCHECK=1` bypasses it.
