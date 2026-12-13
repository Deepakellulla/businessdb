"""
Test harness: runs the REAL bot code (handlers, flows, database queries) against a throw-away embedded
PostgreSQL, with Telegram replaced by a fake -- so nothing is sent anywhere and no token is needed.

    pip install pgserver          # embedded PostgreSQL, used only by the tests
    python -m tests.run_all       # run everything   (or: python -m tests.test_telegram_two_way)

Each test file does:  from tests.harness import *   then writes `async def run(): ... check(name, condition)`
and ends with `finish(run)`.
"""
import asyncio
import datetime
import logging
import os
import shutil
import sys
import tempfile
import types
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

try:
    import pgserver
except ImportError:
    sys.exit("The tests need an embedded PostgreSQL:  pip install pgserver")

_PGDIR = tempfile.mkdtemp(prefix="bizbot_test_pg_")
_server = pgserver.get_server(_PGDIR, cleanup_mode="stop")
os.environ["BOT_TOKEN"] = "123:TESTTOKEN"
os.environ["DATABASE_URL"] = _server.get_uri()
os.environ.pop("HEALTHCHECK_URL", None)
logging.disable(logging.CRITICAL)

import telegram                      # noqa: E402
import telegram.ext as te            # noqa: E402
from telegram import CallbackQuery, Chat, Message, MessageEntity, Update, User   # noqa: E402
from telegram.error import BadRequest, Forbidden, TelegramError                   # noqa: E402

import alerts, assign, compensation, costs, db, editentry, finance, flow, helpers, main, sheets, tgsync, trials   # noqa: E402,F401

# ----------------------------------------------------------------- fake Telegram
async def _noinit(self):
    self._initialized = True
te.ExtBot.initialize = _noinit
telegram.Bot.initialize = _noinit

PEOPLE = {}            # numeric id -> username (None = has no username): people Telegram "knows" for getChat(id)
API_USERNAMES = {}     # lower-case username -> numeric id: what getChat("@name") can resolve
CHANNELS = set()       # usernames that belong to channels/groups, not people
NET_DOWN = set()       # ids / usernames whose lookup fails with a network error
GET_CHAT_CALLS = []
SENT = []              # (chat_id, text, kwargs) for every message the bot sends
SEND_FAIL = {}         # chat_id -> exception to raise ("user never started the bot")
OUT = []               # replies to the person talking to the bot: (text, reply_markup)
ALERTS = []            # texts of owner alerts
RESYNCS = []


async def _fake_get_chat(self, chat_id, *a, **k):
    GET_CHAT_CALLS.append(chat_id)
    if isinstance(chat_id, str) and chat_id.startswith("@"):
        name = chat_id[1:].lower()
        if name in NET_DOWN:
            raise TelegramError("network down")
        if name in CHANNELS:
            return types.SimpleNamespace(id=-1001, type="channel", username=name)
        tid = API_USERNAMES.get(name)
        if tid is None:
            raise BadRequest("Chat not found")
        return types.SimpleNamespace(id=tid, type="private", username=PEOPLE.get(tid) or name)
    cid = int(chat_id)
    if cid in NET_DOWN:
        raise TelegramError("network down")
    if cid not in PEOPLE:
        raise BadRequest("Chat not found")
    return types.SimpleNamespace(id=cid, type="private", username=PEOPLE[cid])


async def _fake_send_message(self, chat_id, text, **k):
    if chat_id in SEND_FAIL:
        raise SEND_FAIL[chat_id]
    SENT.append((chat_id, text, k))


async def _fake_reply(update, text, **kw):
    OUT.append((text, kw.get("reply_markup")))


async def _fake_ack(update, text=None, alert=False):
    return None


async def _fake_reply_text(self, text, **kw):
    OUT.append((text, kw.get("reply_markup")))


te.ExtBot.get_chat = _fake_get_chat
te.ExtBot.send_message = _fake_send_message
telegram.Message.reply_text = _fake_reply_text
for _m in (editentry, helpers, main, flow, compensation, trials, assign, finance, costs):
    if hasattr(_m, "reply_to"):
        _m.reply_to = _fake_reply
    if hasattr(_m, "ack"):
        _m.ack = _fake_ack
for _m in (editentry, main, flow, tgsync, compensation, helpers):
    if hasattr(_m, "resync_sheets_in_background"):
        _m.resync_sheets_in_background = lambda *a, **k: RESYNCS.append(1)
flow.push_new_to_sheets = lambda *a, **k: None
alerts._post = lambda method, payload: ALERTS.append(payload["text"]) or True
db.is_authorized = lambda uid: True          # everyone who talks to the test bot counts as staff...

db.init_db()
db.set_setting("owner_chat_id", "1")         # ...and user 1 is the owner

app = main.build_app()
app.bot._bot_user = User(999, "bot", True, username="mybizbot")
app.bot._initialized = True
app._initialized = True
ctx = types.SimpleNamespace(bot=app.bot)     # what the scheduled jobs receive

OWNER = User(1, "Owner", False, username="the_owner")
STAFF = User(2, "Staffer", False, username="staffer")
_chat = Chat(1, "private")
_mid = [0]
TODAY = datetime.date.today()


def person(uid: int, name: str, username=None) -> User:
    """A Telegram user (e.g. a customer) for send()/tap()."""
    return User(uid, name, False, username=username)


def _msg(text, cmd=True, u=OWNER):
    _mid[0] += 1
    ents = [MessageEntity("bot_command", 0, len(text.split()[0]))] if cmd else None
    m = Message(_mid[0], datetime.datetime.now(datetime.timezone.utc), _chat, from_user=u, text=text, entities=ents)
    m.set_bot(app.bot)
    return m


make_message = _msg      # for tests that need to build an Update by hand


async def send(text: str, u=OWNER):
    """The person types `text`. Returns the bot's replies as [(text, markup), ...]."""
    OUT.clear()
    await app.process_update(Update(_mid[0] + 1, message=_msg(text, text.startswith("/"), u)))
    return list(OUT)


async def tap(data: str, u=OWNER):
    """The person taps an inline button with this callback data."""
    OUT.clear()
    _mid[0] += 1
    cq = CallbackQuery("id1", u, "ci", data=data, message=_msg("x", False, u))
    cq.set_bot(app.bot)
    await app.process_update(Update(_mid[0] + 1000, callback_query=cq))
    return list(OUT)


def alltext(replies) -> str:
    return " || ".join(t for t, _ in replies)


def buttons(replies) -> list:
    return [b.text for row in replies[-1][1].inline_keyboard for b in row] if replies and replies[-1][1] else []


def urls(replies) -> list:
    return [b.url for row in replies[-1][1].inline_keyboard for b in row if b.url] if replies and replies[-1][1] else []


def subs() -> list:
    return [dict(x) for x in db.all_subscriptions()]


def sales() -> list:
    return [dict(x) for x in db.all_sales()]


def sub_of(customer: str) -> dict:
    return [x for x in subs() if x["customer"] == customer][-1]


# ----------------------------------------------------------------- tiny test runner
_results = {"pass": 0, "fail": []}


def check(name: str, condition) -> None:
    ok = bool(condition)
    print(("PASS  " if ok else "FAIL  ") + name)
    if ok:
        _results["pass"] += 1
    else:
        _results["fail"].append(name)


def finish(run) -> None:
    try:
        asyncio.run(run())
    finally:
        shutil.rmtree(_PGDIR, ignore_errors=True)
    failed = _results["fail"]
    print(f"\n{_results['pass']} passed, {len(failed)} failed")
    for name in failed:
        print("  ✗", name)
    sys.exit(1 if failed else 0)


# ----------------------------------------------------------------- common scripted actions
async def log_sub(customer, item="Netflix", platform="skip", contact=None, price="100", u=OWNER):
    """Run /newsub to the end. platform: wa | tg | ig | skip. contact: what to answer to the contact question."""
    T = lambda d: tap(d, u)
    await send("/newsub", u)
    await send(customer, u)
    await T(f"f:platform:{platform}")
    if contact is not None:
        await send(contact, u)
    await send(item, u)
    await T("f:seller:skip")
    await T("f:date:today")
    await send(price, u)
    await T("f:discount:none")
    await send("50", u)
    await T("f:supplier:skip")
    await T("f:payment_method:UPI")
    await T("f:pstatus:paid")
    review = await T("f:duration:d30")
    saved = await T("cf:sub:save")
    return review, saved
