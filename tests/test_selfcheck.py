"""The start-up check that catches files copied from different releases."""
from tests.harness import *
import glob
import re

import selfcheck


def real_sources():
    out = {}
    for path in glob.glob(os.path.join(ROOT, "*.py")):
        out[os.path.basename(path)] = open(path, encoding="utf-8").read()
    return out


async def run():
    # ---------------------------------------------------------------- the real project
    check("the project's own files are consistent", selfcheck.check() == [])

    # ---------------------------------------------------------------- the exact mistake from the screenshot:
    # new flow.py / editentry.py / main.py next to an old tgsync.py that lacks the new functions
    src = real_sources()
    old_tgsync = src["tgsync.py"]
    for fn in ("resolve_contact", "track_user"):
        old_tgsync = re.sub(rf"async def {fn}\(.*?(?=\nasync def |\ndef |\n_seen_cache|\Z)", "", old_tgsync, flags=re.S)
    src["tgsync.py"] = old_tgsync
    problems = selfcheck.check_sources(src)
    text = " ".join(problems)
    check("detects the old tgsync.py", len(problems) == 1 and problems[0].startswith("tgsync.py is out of date"))
    check("names the missing functions and which files need them", "`resolve_contact`" in text and "`track_user`" in text and "flow.py" in text and "main.py" in text and "editentry.py" in text)
    check("...and does not blame files that are fine", "db.py is out" not in text and "flow.py is out" not in text)
    msg = selfcheck.explain(problems)
    check("the explanation tells you what to do", "Copy the latest version of every file" in msg and "tgsync.py" in msg)

    # other mismatches are caught too (any file, any module)
    src = real_sources(); src["finance.py"] = re.sub(r"async def adreturn_cmd\(.*?(?=\n\n\n)", "", src["finance.py"], flags=re.S)
    check("a missing command handler in finance.py is caught (main.py needs it)", any("finance.py is out" in p and "adreturn_cmd" in p for p in selfcheck.check_sources(src)))
    src = real_sources(); src["db.py"] = src["db.py"].replace("def note_tg_seen(", "def _renamed(")
    check("a missing database function is caught", any("db.py is out" in p and "note_tg_seen" in p for p in selfcheck.check_sources(src)))
    src = real_sources(); src["flow.py"] += "\nasync def half_copied(update, context):\n    x = (1 +\n"
    check("a half-copied file (cut off mid-code) is reported as such", len(selfcheck.check_sources(src)) == 1 and selfcheck.check_sources(src)[0].startswith("flow.py has a syntax error") and "partly copied" in selfcheck.check_sources(src)[0])

    # ---------------------------------------------------------------- no false alarms
    ok = lambda **files: selfcheck.check_sources({k + ".py": v for k, v in files.items()})
    check("a name defined by def / async def / class / assignment / tuple / import / try / if all count",
          ok(a="import b\nb.f(); b.g(); b.K; b.V; b.W; b.T1; b.imp; b.t; b.cond; b.Cls",
             b="import json as imp\ndef f(): pass\nasync def g(): pass\nK = 1\nV: int = 2\nW, (T1, T2) = 1, (2, 3)\ntry:\n    t = 1\nexcept Exception:\n    t = 2\nif True:\n    cond = 1\nclass Cls: pass\n") == [])
    check("`from x import y` isn't treated as a module reference", ok(a="from b import f\nf()", b="def f(): pass") == [])
    check("a local variable named like a module is not mistaken for the module",
          ok(a="import b\ndef g():\n    b = {'x': 1}\n    return b.items()", b="def f(): pass") == [])
    check("a function parameter named like a module is not mistaken for the module", ok(a="import b\ndef g(b):\n    return b.anything", b="x = 1") == [])
    check("assigning to a module attribute (monkey-patching) isn't a use", ok(a="import b\nb.reply = 1", b="x = 1") == [])
    check("`import b as c` is followed", selfcheck.check_sources({"a.py": "import b as c\nc.nope()", "b.py": "def f(): pass"}) != [])
    check("a file's use of itself or of non-project modules is ignored", ok(a="import os, json\nos.getcwd(); json.dumps({})\n", b="x = 1") == [])

    # ---------------------------------------------------------------- what happens at start-up
    real_check = selfcheck.check
    selfcheck.check = lambda: ["tgsync.py is out of date or from a different release — flow.py need `resolve_contact`."]
    ALERTS.clear(); polled = []
    real_run = db.init_db; db.init_db = lambda: polled.append("init_db")
    try:
        main.main(); exited = None
    except SystemExit as e:
        exited = e.code
    finally:
        selfcheck.check = real_check; db.init_db = real_run
    check("mismatched files -> the bot refuses to start (exit code 1)", exited == 1)
    check("...before touching the database or Telegram", polled == [])
    check("...and the owner is alerted with the file to replace", len(ALERTS) == 1 and "tgsync.py" in ALERTS[0] and "different releases" in ALERTS[0])
    os.environ["SKIP_SELFCHECK"] = "1"
    selfcheck.check = lambda: ["pretend problem"]
    started = []
    real_build, real_run = main.build_app, db.init_db
    main.build_app = lambda: (_ for _ in ()).throw(KeyboardInterrupt()) if started.append("build") is None else None
    db.init_db = lambda: None
    try:
        main.main()
    except KeyboardInterrupt:
        pass
    finally:
        selfcheck.check = real_check; main.build_app = real_build; db.init_db = real_run; os.environ.pop("SKIP_SELFCHECK")
    check("SKIP_SELFCHECK=1 bypasses it", started == ["build"])


finish(run)
