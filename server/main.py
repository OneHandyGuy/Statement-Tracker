import hashlib
import hmac
import logging
import os
import secrets
import shutil
import tempfile
import time
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import BaseModel

from . import calc, db, parsers, service, users

log = logging.getLogger("budget")
logging.basicConfig(level=logging.INFO)
STATIC = Path(__file__).resolve().parent.parent / "static"
MAX_UPLOAD = 25 * 1024 * 1024
SESSION_DAYS = 30

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(a):
    Path(db.DATA_DIR).mkdir(parents=True, exist_ok=True)
    users.ensure_defaults()
    a.state.signer = URLSafeTimedSerializer(_secret(), salt="session")
    a.state.setup_code = _password()
    a.state.fails = {}
    _clean_pending()
    yield


app = FastAPI(title="Clear Money", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


# ------------------------------------------------------------------ auth
def _secret():
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    p = Path(db.DATA_DIR) / "secret.key"
    if not p.exists():
        p.write_text(secrets.token_hex(32))
        p.chmod(0o600)
    return p.read_text().strip()


def _password():
    pw = os.environ.get("APP_PASSWORD")
    if pw:
        return pw
    p = Path(db.DATA_DIR) / "initial_password.txt"
    if not p.exists():
        p.write_text(secrets.token_urlsafe(12))
        p.chmod(0o600)
        log.warning("APP_PASSWORD is not set. A random password was saved to %s and is: %s", p, p.read_text())
    return p.read_text().strip()


def current_user(request: Request):
    tok = request.cookies.get("session")
    try:
        data = app.state.signer.loads(tok, max_age=SESSION_DAYS * 86400)
        u = users.get(data["u"])
    except Exception:
        u = None
    if not u:
        raise HTTPException(401, "Please sign in.")
    request.state.user = u
    return u


def require_login(request: Request):
    u = current_user(request)
    if u["must_change"] and request.url.path != "/api/password":
        raise HTTPException(403, "Choose your own password first.")
    if u.get("share_of") and not u.get("can_edit", 1) and request.method not in ("GET", "HEAD", "OPTIONS") \
            and request.url.path not in ("/api/password", "/api/logout"):
        raise HTTPException(403, "You can look at these books but not change them.")
    return u


def require_admin(request: Request):
    u = require_login(request)
    if not u["is_admin"]:
        raise HTTPException(403, "Only the administrator can do that.")
    return u


class Login(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    now = time.time()
    fails = [t for t in app.state.fails.get(ip, []) if now - t < 300]
    if len(fails) >= 5:
        raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.")
    u = users.get(body.username)
    if u and u["pw_hash"]:
        ok = users.check_pw(body.password, u["pw_hash"])
    elif u:                                   # nobody has chosen a password yet: the setup code from the server is accepted once
        ok = hmac.compare_digest(body.password.encode(), app.state.setup_code.encode())
    else:
        users.check_pw(body.password, "scrypt$00$00")   # spend the same time either way
        ok = False
    if not ok:
        fails.append(now)
        app.state.fails[ip] = fails
        raise HTTPException(401, "That username or password isn't right.")
    app.state.fails.pop(ip, None)
    response.set_cookie("session", app.state.signer.dumps({"u": u["username"]}), max_age=SESSION_DAYS * 86400, httponly=True,
                        samesite="strict", secure=request.url.scheme == "https")
    return {"ok": True, "must_change": bool(u["must_change"])}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("session")
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    try:
        u = current_user(request)
        o = users.owner(u)
        return {"signed_in": True, "user": u["display"], "username": u["username"], "admin": bool(u["is_admin"]),
                "must_change": bool(u["must_change"]),
                "books": o["display"] if o["username"] != u["username"] else None, "can_edit": bool(u.get("can_edit", 1)) if o["username"] != u["username"] else True}
    except HTTPException:
        return {"signed_in": False}


class PasswordIn(BaseModel):
    password: str
    current: Optional[str] = None


@app.post("/api/password")
def change_password(body: PasswordIn, request: Request):
    u = current_user(request)
    if len(body.password) < 8:
        raise HTTPException(400, "Use at least 8 characters.")
    if not u["must_change"]:
        if not u["pw_hash"] or not users.check_pw(body.current or "", u["pw_hash"]):
            raise HTTPException(400, "Your current password isn't right.")
    elif u["pw_hash"] and users.check_pw(body.password, u["pw_hash"]):
        raise HTTPException(400, "Choose a different password from the temporary one.")
    users.set_password(u["username"], body.password, 0)
    return {"ok": True}


def conn(request: Request):
    u = current_user(request)
    with db.tx(users.data_path(u)) as c:
        c.execute("PRAGMA busy_timeout=30000")
        yield c


auth = [Depends(require_login)]
admin = [Depends(require_admin)]


class NewUser(BaseModel):
    username: str
    password: str
    admin: bool = False
    share_with: Optional[str] = None
    can_edit: bool = True


class ShareIn(BaseModel):
    share_with: Optional[str] = None
    can_edit: bool = True


@app.get("/api/users", dependencies=admin)
def list_users():
    return users.all_users()


@app.post("/api/users", dependencies=admin)
def add_user(body: NewUser):
    try:
        users.add(body.username, body.password, body.admin, body.share_with or None, body.can_edit)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.put("/api/users/{name}/share", dependencies=admin)
def share_user(name: str, body: ShareIn):
    if not users.get(name):
        raise HTTPException(404, "No such user.")
    try:
        users.set_share(name.lower(), body.share_with or None, body.can_edit)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/users/{name}/reset", dependencies=admin)
def reset_user(name: str, body: PasswordIn):
    if not users.get(name):
        raise HTTPException(404, "No such user.")
    try:
        users.reset(name.lower(), body.password)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.delete("/api/users/{name}", dependencies=admin)
def delete_user(name: str, request: Request):
    if name.lower() == request.state.user["username"]:
        raise HTTPException(400, "You can't remove yourself.")
    try:
        users.remove(name.lower())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


def lookups(c):
    sections = [dict(r) for r in c.execute("SELECT * FROM sections ORDER BY sort")]
    items = [dict(r) for r in c.execute("SELECT i.*, s.name AS section FROM items i JOIN sections s ON s.id=i.section_id ORDER BY s.sort, i.sort, i.name")]
    cards = [dict(r) for r in c.execute("SELECT * FROM cards WHERE active=1 ORDER BY id")]
    return dict(sections=sections, items=items, cards=cards, accounts=db.accounts(c))


@app.get("/api/lookups", dependencies=auth)
def api_lookups(c=Depends(conn)):
    return lookups(c)


# ------------------------------------------------------------------ import statements
@app.post("/api/import/parse", dependencies=auth)
async def import_parse(files: list[UploadFile] = File(...), c=Depends(conn)):
    if len(files) > 12:
        raise HTTPException(400, "Upload 12 statements or fewer at a time.")
    results = []
    tmp = tempfile.mkdtemp(prefix="stmt-")
    try:
        for f in files:
            data = await f.read(MAX_UPLOAD + 1)
            if len(data) > MAX_UPLOAD:
                results.append(dict(filename=f.filename, error="This file is larger than 25 MB."))
                continue
            if not data.startswith(b"%PDF"):
                results.append(dict(filename=f.filename, error="This isn't a PDF file."))
                continue
            path = os.path.join(tmp, "in.pdf")
            with open(path, "wb") as fh:
                fh.write(data)
            try:
                res = service.enrich_parsed(c, parsers.parse_pdf(path))
                res["filename"] = f.filename
                res["pdf_token"] = _keep_pending(path)
                results.append(res)
            except parsers.ParseError as e:
                results.append(dict(filename=f.filename, error=str(e)))
            except Exception:
                log.exception("parse failed")
                results.append(dict(filename=f.filename, error="Something went wrong reading this statement."))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dict(results=results, **lookups(c))


class CommitIn(BaseModel):
    statement: dict
    replace: bool = False
    remember: list[dict] = []


@app.post("/api/import/commit", dependencies=auth)
def import_commit(body: CommitIn, request: Request, c=Depends(conn)):
    try:
        sid, removed = service.commit_statement(c, body.statement, body.replace, body.statement.get("filename"))
        _store_pdf(c, users.owner(request.state.user), sid, body.statement.get("pdf_token"))
    except FileExistsError as e:
        raise HTTPException(409, "This statement is already saved. Replace it?")
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))
    n = service.remember_rules(c, body.remember)
    return dict(statement_id=sid, replaced_spreadsheet_rows=removed, new_rules=n)


@app.post("/api/import/bills", dependencies=auth)
async def import_bills(file: UploadFile = File(...), commit: bool = Query(False), c=Depends(conn)):
    """Bills from a simple CSV (date, biller, amount, and optionally category and account). Nothing is saved until commit."""
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(400, "That file is too large.")
    try:
        rows = service.read_bills_csv(data.decode("utf-8-sig", errors="replace"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if len(rows) > 500:
        raise HTTPException(400, "Upload 500 bills or fewer at a time.")
    report = service.import_bills(c, rows, commit=False)
    if commit:
        if not all(r["ok"] for r in report):
            raise HTTPException(400, "Fix the lines marked in the preview first.")
        report = service.import_bills(c, rows, commit=True)
        c.commit()
    return dict(report=report, committed=commit)


@app.post("/api/import/workbook", dependencies=auth)
async def import_workbook(file: UploadFile = File(...), commit: bool = Query(False), c=Depends(conn)):
    data = await file.read(MAX_UPLOAD * 2 + 1)
    if len(data) > MAX_UPLOAD * 2 or not data.startswith(b"PK"):
        raise HTTPException(400, "Upload an .xlsx workbook (under 50 MB).")
    tmp = tempfile.mkdtemp(prefix="wb-")
    try:
        p = os.path.join(tmp, "in.xlsx")
        open(p, "wb").write(data)
        try:
            parsed = service.read_workbook(p)
        except Exception:
            log.exception("workbook read failed")
            raise HTTPException(400, "Couldn't read that workbook.")
        if not parsed:
            raise HTTPException(400, "No month tabs like 'November 2026' were found in that workbook.")
        report, new_items = service.import_workbook(c, parsed, commit=commit)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dict(report=report, new_items=new_items, committed=commit)


# ------------------------------------------------------------------ dashboard, months
@app.get("/api/dashboard", dependencies=auth)
def api_dashboard(c=Depends(conn)):
    return calc.dashboard(c, db.settings(c))


@app.get("/api/months", dependencies=auth)
def api_months(c=Depends(conn)):
    service.ensure_recurring(c)
    out = []
    months = calc.months_with_data(c)
    now = service.current_month()
    if now not in months:     # the new month is always there, ready to fill in, even when nothing is in it yet
        months.append(now)
    for m in months:
        f = calc.month_figures(c, m)
        out.append(dict(month=m, needs=f["needs"], wants=f["wants"], savings=f["savings"], income=f["income"], unused=f["unused"],
                        legacy=f["legacy"], flags=calc.month_flags(c, m), wheels=calc.month_wheels(f), paid=calc.month_paid_state(c, m)))
    return out


@app.get("/api/months/{month}", dependencies=auth)
def api_month(month: str, c=Depends(conn)):
    s = calc.month_summary(c, month, service.current_month())
    s["statements"] = [dict(r) for r in c.execute(
        "SELECT s.*, k.name AS card FROM statements s JOIN cards k ON k.id=s.card_id WHERE s.month=? ORDER BY s.period_end", (month,))]
    s["flags"] = calc.month_flags(c, month)
    return s


@app.get("/api/transactions", dependencies=auth)
def api_transactions(month: str, item_id: Optional[int] = None, c=Depends(conn)):
    service.ensure_recurring(c)
    q = """SELECT t.id,t.txn_date,t.description,t.amount,t.kind,t.one_off,t.source,t.item_id,k.name AS card,
                  t.statement_id,t.raw_line,t.page,COALESCE(t.freq,'once') AS freq,(SELECT a.name FROM accounts a WHERE a.key=t.paid_from) AS acct,t.card_id,t.paid_from,t.anchor,(SELECT s.pdf_file IS NOT NULL FROM statements s WHERE s.id=t.statement_id) AS has_pdf
           FROM transactions t LEFT JOIN cards k ON k.id=t.card_id WHERE t.month=?"""
    args = [month]
    if item_id:
        q += " AND t.item_id=?"; args.append(item_id)
    return [dict(r) for r in c.execute(q + " ORDER BY t.txn_date, t.id", args)]


@app.get("/api/search", dependencies=auth)
def search(q: str = "", c=Depends(conn)):
    """Find charges in any month by vendor text, category, card, or an exact amount."""
    q = q.strip()
    if len(q) < 2:
        return {"q": q, "total": 0, "count": 0, "months": [], "rows": []}
    like = "%" + q.replace("%", "").replace("_", "") + "%"
    clauses = ["t.description LIKE ? COLLATE NOCASE", "i.name LIKE ? COLLATE NOCASE", "k.name LIKE ? COLLATE NOCASE"]
    args = [like, like, like]
    try:
        cents = round(float(q.replace("$", "").replace(",", "")) * 100)
        clauses.append("ABS(t.amount)=?"); args.append(cents)
    except ValueError:
        pass
    rows = [dict(r) for r in c.execute(f"""SELECT t.id,t.month,t.txn_date,t.description,t.amount,t.kind,t.source,
            i.name AS item, s.name AS section, s.bucket, k.name AS card FROM transactions t
            LEFT JOIN items i ON i.id=t.item_id LEFT JOIN sections s ON s.id=i.section_id LEFT JOIN cards k ON k.id=t.card_id
            WHERE t.kind IN ('purchase','refund','fee','interest') AND ({' OR '.join(clauses)})
            ORDER BY t.month DESC, t.txn_date DESC, t.id DESC LIMIT 300""", args)]
    months = {}
    for r in rows:
        m = months.setdefault(r["month"], {"month": r["month"], "count": 0, "total": 0})
        m["count"] += 1; m["total"] += r["amount"]
    return {"q": q, "count": len(rows), "total": sum(r["amount"] for r in rows), "months": list(months.values()), "rows": rows, "capped": len(rows) >= 300}


class ManualTxn(BaseModel):
    month: str
    item_id: int
    amount: int
    description: str = ""
    card_id: Optional[int] = None
    paid_from: Optional[str] = None
    freq: str = "once"
    day: Optional[int] = None
    start: Optional[str] = None            # a date: counts weekly, biweekly and semi-monthly from it


FREQS = ("once", "weekly", "biweekly", "semimonthly", "monthly", "yearly")


@app.post("/api/transactions", dependencies=auth)
def add_manual_txn(body: ManualTxn, c=Depends(conn)):
    """An entry you type in yourself (a transfer to savings, cash, anything not on a card statement)."""
    import re
    if not re.fullmatch(r"\d{4}-\d{2}", body.month):
        raise HTTPException(400, "Month must look like 2026-11.")
    if not c.execute("SELECT 1 FROM items WHERE id=?", (body.item_id,)).fetchone():
        raise HTTPException(400, "Choose a category.")
    if body.amount == 0 or abs(body.amount) > 10**10:
        raise HTTPException(400, "Enter an amount.")
    desc = body.description.strip() or (c.execute("SELECT name FROM items WHERE id=?", (body.item_id,)).fetchone()[0])
    pf = body.paid_from or None
    if pf and not c.execute("SELECT 1 FROM accounts WHERE key=?", (pf,)).fetchone():
        raise HTTPException(400, "That bank account is not in your list.")
    if body.freq not in FREQS:
        raise HTTPException(400, "Choose how often: once, weekly, biweekly, semi-monthly, monthly or yearly.")
    if body.day is not None and not 1 <= body.day <= 31:
        raise HTTPException(400, "The day must be between 1 and 31.")
    anchor = None
    if body.start:
        try:
            anchor = date.fromisoformat(body.start).isoformat()
        except ValueError:
            raise HTTPException(400, "That date does not look right.")
    month = body.month
    dates = [month + "-01"]
    if anchor:
        if body.freq == "once":
            month, dates = anchor[:7], [anchor]
        else:
            dates = service.pay_dates(body.freq, anchor, month)
            if not dates:   # the date picked is after this month: start in its own month
                month = anchor[:7]; dates = service.pay_dates(body.freq, anchor, month)
    sid = None
    for d in dates:
        c.execute("""INSERT INTO transactions(month,txn_date,description,amount,item_id,card_id,kind,source,paid_from,freq,day,anchor,series_id) VALUES(?,?,?,?,?,?,'purchase','manual',?,?,?,?,?)""",
                  (month, d, desc[:120], body.amount, body.item_id, None if pf else body.card_id, pf, body.freq, body.day, anchor, sid))
        if sid is None:
            sid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
            c.execute("UPDATE transactions SET series_id=id WHERE id=?", (sid,))
    c.commit()
    return {"ok": True}


class TxnPatch(BaseModel):
    item_id: Optional[int] = None
    one_off: Optional[bool] = None
    remember: bool = False
    amount: Optional[int] = None          # entries typed in by hand can be corrected
    description: Optional[str] = None
    paid: Optional[bool] = None
    paid_from: Optional[str] = None
    start: Optional[str] = None           # new date: counts the payments from here
    pay: Optional[str] = None             # "" none, "c:ID" a credit card, "a:KEY" a bank account
    freq: Optional[str] = None
    day: Optional[int] = None             # 0 clears it


@app.patch("/api/transactions/{tid}", dependencies=auth)
def patch_txn(tid: int, body: TxnPatch, c=Depends(conn)):
    t = c.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone()
    if not t:
        raise HTTPException(404, "Transaction not found.")
    if body.one_off is not None:
        c.execute("UPDATE transactions SET one_off=? WHERE id=?", (1 if body.one_off else 0, tid))
    repeating = t["source"] == "manual" and t["series_id"] and (t["freq"] or "once") != "once"
    W, WA = (("series_id=? AND month>=?", (t["series_id"], t["month"])) if repeating else ("id=?", (tid,)))   # a repeating entry changes from this month on
    if body.item_id is not None:
        if not c.execute("SELECT 1 FROM items WHERE id=?", (body.item_id,)).fetchone():
            raise HTTPException(400, "Choose a category.")
        c.execute(f"UPDATE transactions SET item_id=? WHERE {W}", (body.item_id, *WA))
        if body.remember:
            service.remember_rules(c, [dict(description=t["description"], item_id=body.item_id)])
    if body.paid is not None or body.paid_from is not None or body.pay is not None or body.freq is not None or body.day is not None or body.start is not None:
        if t["source"] != "manual":
            raise HTTPException(400, "Only entries you typed in can be changed this way.")
        if body.paid is not None:
            c.execute("UPDATE transactions SET paid_on=? WHERE id=?", (time.strftime("%Y-%m-%d") if body.paid else None, tid))
        if body.paid_from is not None:
            if not c.execute("SELECT 1 FROM accounts WHERE key=?", (body.paid_from,)).fetchone():
                raise HTTPException(400, "That bank account is not in your list.")
            c.execute(f"UPDATE transactions SET paid_from=?, card_id=NULL WHERE {W}", (body.paid_from, *WA))
        if body.pay is not None:
            if body.pay == "":
                c.execute(f"UPDATE transactions SET card_id=NULL, paid_from=NULL WHERE {W}", WA)
            elif body.pay.startswith("c:") and body.pay[2:].isdigit() and c.execute("SELECT 1 FROM cards WHERE id=?", (int(body.pay[2:]),)).fetchone():
                c.execute(f"UPDATE transactions SET card_id=?, paid_from=NULL WHERE {W}", (int(body.pay[2:]), *WA))
            elif body.pay.startswith("a:") and c.execute("SELECT 1 FROM accounts WHERE key=?", (body.pay[2:],)).fetchone():
                c.execute(f"UPDATE transactions SET paid_from=?, card_id=NULL WHERE {W}", (body.pay[2:], *WA))
            else:
                raise HTTPException(400, "Choose a card or a bank account from the list.")
        if body.freq is not None and body.freq not in FREQS:
            raise HTTPException(400, "Choose how often.")
        if body.start:
            try:
                date.fromisoformat(body.start)
            except ValueError:
                raise HTTPException(400, "That date does not look right.")
        if body.day is not None:
            if not 0 <= body.day <= 31:
                raise HTTPException(400, "The day must be between 1 and 31.")
            c.execute("UPDATE transactions SET day=? WHERE id=?", (body.day or None, tid))
    if body.amount is not None or body.description is not None:
        if t["source"] != "manual":
            raise HTTPException(400, "Lines from a statement can't be changed. Fix them by re-importing, or file them under another category.")
        if body.amount is not None:
            if body.amount == 0 or abs(body.amount) > 10**10:
                raise HTTPException(400, "Enter an amount.")
            c.execute(f"UPDATE transactions SET amount=? WHERE {W}", (body.amount, *WA))
        if body.description is not None:
            c.execute(f"UPDATE transactions SET description=? WHERE {W}", ((body.description.strip() or "Entered by hand")[:120], *WA))
    if t["source"] == "manual" and (body.freq or body.start):
        _redo_schedule(c, tid, body.freq, body.start)
    return {"ok": True}


def _redo_schedule(c, tid, freq, start):
    """A changed how-often or date applies from this entry's month on: its later lines are rebuilt, earlier months stay."""
    t = c.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone()
    freq = freq or t["freq"] or "once"
    anchor = start or t["anchor"] or (t["txn_date"] if freq == "once" else None)
    sid = t["series_id"] or t["id"]
    paid = {r["txn_date"]: r["paid_on"] for r in c.execute("SELECT txn_date, paid_on FROM transactions WHERE series_id=? AND month=? AND paid_on IS NOT NULL", (sid, t["month"]))}
    if (t["freq"] or "once") != "once":
        c.execute("DELETE FROM transactions WHERE series_id=? AND month>=?", (sid, t["month"]))
        c.execute("DELETE FROM series_stop WHERE series_id=?", (sid,))
    else:
        c.execute("DELETE FROM transactions WHERE id=?", (tid,))
    month = t["month"]
    if freq == "once":
        month = anchor[:7] if anchor else month
        dates = [anchor or month + "-01"]
    else:
        dates = service.pay_dates(freq, anchor, month)
        if not dates and anchor:
            month = anchor[:7]; dates = service.pay_dates(freq, anchor, month)
    for d in dates:
        c.execute("""INSERT INTO transactions(month,txn_date,description,amount,item_id,card_id,kind,source,paid_from,freq,day,series_id,anchor,paid_on)
                     VALUES(?,?,?,?,?,?,'purchase','manual',?,?,?,?,?,?)""",
                  (month, d, t["description"], t["amount"], t["item_id"], t["card_id"], t["paid_from"], freq, t["day"], sid, anchor, paid.get(d)))


@app.delete("/api/transactions/{tid}", dependencies=auth)
def delete_txn(tid: int, c=Depends(conn)):
    t = c.execute("SELECT source, month, txn_date, series_id, freq FROM transactions WHERE id=?", (tid,)).fetchone()
    if t and t["source"] == "statement":
        raise HTTPException(400, "Statement lines can't be deleted one by one. Delete the whole statement instead.")
    if t and t["source"] == "manual" and t["series_id"] and (t["freq"] or "once") != "once":   # a repeating entry goes from this date on
        c.execute("DELETE FROM transactions WHERE series_id=? AND (month>? OR (month=? AND (txn_date>? OR (txn_date=? AND id>=?))))",
                  (t["series_id"], t["month"], t["month"], t["txn_date"], t["txn_date"], tid))
        left = c.execute("SELECT 1 FROM transactions WHERE series_id=? AND month=?", (t["series_id"], t["month"])).fetchone()
        c.execute("INSERT OR REPLACE INTO series_stop(series_id,from_month) VALUES(?,?)",
                  (t["series_id"], service._add_months(t["month"], 1) if left else t["month"]))
    c.execute("DELETE FROM transactions WHERE id=?", (tid,))
    return {"ok": True}


class StmtPatch(BaseModel):
    paid: Optional[bool] = None
    month: Optional[str] = None


@app.patch("/api/statements/{sid}", dependencies=auth)
def patch_stmt(sid: int, body: StmtPatch, c=Depends(conn)):
    if body.paid is not None:
        c.execute("UPDATE statements SET paid=?, paid_date=? WHERE id=?",
                  (1 if body.paid else 0, time.strftime("%Y-%m-%d") if body.paid else None, sid))
    if body.month:
        c.execute("UPDATE statements SET month=? WHERE id=?", (body.month, sid))
        c.execute("UPDATE transactions SET month=? WHERE statement_id=?", (body.month, sid))
    return {"ok": True}


@app.delete("/api/statements/{sid}", dependencies=auth)
def delete_stmt(sid: int, c=Depends(conn)):
    c.execute("DELETE FROM statements WHERE id=?", (sid,))
    return {"ok": True}


@app.put("/api/months/{month}/income", dependencies=auth)
def put_income(month: str, body: dict, c=Depends(conn)):
    for who in list(body):
        if who not in ("Kirk", "Steph", "Dividends", "Other", "Refunds") and not (who.startswith("ET:") and 0 < len(who) <= 43):
            continue
        v = body[who]
        if v in (None, ""):
            c.execute("DELETE FROM incomes WHERE month=? AND name=?", (month, who))
        elif isinstance(v, int) and v >= 0:
            c.execute("INSERT OR REPLACE INTO incomes(month,name,amount) VALUES(?,?,?)", (month, who, v))
        else:
            raise HTTPException(400, "Income must be a dollar amount.")
    return {"ok": True}


@app.post("/api/months/{month}/post-bank-debits", dependencies=auth)
def post_debits(month: str, c=Depends(conn)):
    return dict(posted=service.post_bank_debits(c, month))


# ------------------------------------------------------------------ setup: categories, rules, bank debits, settings
class SectionIn(BaseModel):
    name: str
    bucket: str


@app.post("/api/sections", dependencies=auth)
def add_section(body: SectionIn, c=Depends(conn)):
    if body.bucket not in ("needs", "wants", "savings", "moneyback", "none"):
        raise HTTPException(400, "Bucket must be needs, wants, savings, moneyback or none.")
    try:
        cur = c.execute("INSERT INTO sections(name,bucket,sort) VALUES(?,?,(SELECT COALESCE(MAX(sort),0)+1 FROM sections))", (body.name.strip(), body.bucket))
    except Exception:
        raise HTTPException(400, "A section with that name already exists.")
    return {"ok": True, "id": cur.lastrowid}


@app.patch("/api/sections/{sid}", dependencies=auth)
def patch_section(sid: int, body: SectionIn, c=Depends(conn)):
    if body.bucket not in ("needs", "wants", "savings", "moneyback", "none") or not body.name.strip():
        raise HTTPException(400, "Give the section a name and a type.")
    try:
        c.execute("UPDATE sections SET name=?, bucket=? WHERE id=?", (body.name.strip(), body.bucket, sid))
    except Exception:
        raise HTTPException(400, "A section with that name already exists.")
    return {"ok": True}


@app.delete("/api/sections/{sid}", dependencies=auth)
def delete_section(sid: int, c=Depends(conn)):
    if c.execute("SELECT 1 FROM items WHERE section_id=? LIMIT 1", (sid,)).fetchone():
        raise HTTPException(400, "This section still has categories. Remove or move them first.")
    c.execute("DELETE FROM sections WHERE id=?", (sid,))
    return {"ok": True}


class ItemIn(BaseModel):
    section_id: int
    name: str
    offsets: str = "none"
    income: int = 0


@app.post("/api/items", dependencies=auth)
def add_item(body: ItemIn, c=Depends(conn)):
    try:
        cur = c.execute("INSERT INTO items(section_id,name,offsets,sort,income) VALUES(?,?,?,99,?)", (body.section_id, body.name.strip(), body.offsets, body.income))
    except Exception:
        raise HTTPException(400, "That category already exists in this section.")
    return {"id": cur.lastrowid}


@app.patch("/api/items/{iid}", dependencies=auth)
def patch_item(iid: int, body: ItemIn, c=Depends(conn)):
    try:
        c.execute("UPDATE items SET section_id=?, name=?, offsets=?, income=? WHERE id=?", (body.section_id, body.name.strip(), body.offsets, body.income, iid))
    except Exception:
        raise HTTPException(400, "That category already exists in this section.")
    return {"ok": True}


@app.delete("/api/items/{iid}", dependencies=auth)
def delete_item(iid: int, c=Depends(conn)):
    n = c.execute("SELECT COUNT(*) FROM transactions WHERE item_id=?", (iid,)).fetchone()[0]
    if n:
        raise HTTPException(400, f"This category has {n} charge{'s' if n != 1 else ''}. Move them to another category first.")
    if c.execute("SELECT 1 FROM bank_debits WHERE item_id=? AND ended_from IS NULL LIMIT 1", (iid,)).fetchone():
        raise HTTPException(400, "A bank debit files under this category. Change that first.")
    c.execute("UPDATE bank_debits SET item_id=NULL WHERE item_id=?", (iid,))   # only deleted ones are left here
    c.execute("DELETE FROM items WHERE id=?", (iid,))
    return {"ok": True}


@app.get("/api/rules", dependencies=auth)
def get_rules(c=Depends(conn)):
    return [dict(r) for r in c.execute("""SELECT r.id,r.pattern,r.amount,r.item_id,i.name AS item,s.name AS section
        FROM rules r JOIN items i ON i.id=r.item_id JOIN sections s ON s.id=i.section_id ORDER BY s.sort,i.name,r.pattern""")]


class RuleIn(BaseModel):
    pattern: str
    item_id: int
    amount: Optional[int] = None


@app.post("/api/rules", dependencies=auth)
def add_rule(body: RuleIn, c=Depends(conn)):
    pat = service.norm_desc(body.pattern)
    if len(pat) < 3:
        raise HTTPException(400, "A rule needs at least 3 characters to match.")
    c.execute("INSERT OR REPLACE INTO rules(pattern,item_id,amount) VALUES(?,?,?)", (pat, body.item_id, body.amount))
    return {"ok": True}


@app.put("/api/rules/{rid}", dependencies=auth)
def edit_rule(rid: int, body: RuleIn, c=Depends(conn)):
    pat = service.norm_desc(body.pattern)
    if len(pat) < 3:
        raise HTTPException(400, "A rule needs at least 3 characters to match.")
    if not c.execute("SELECT 1 FROM rules WHERE id=?", (rid,)).fetchone():
        raise HTTPException(404, "No such rule.")
    try:
        c.execute("UPDATE rules SET pattern=?, item_id=?, amount=? WHERE id=?", (pat, body.item_id, body.amount, rid))
    except Exception:
        raise HTTPException(400, "Another rule already uses that text.")
    return {"ok": True}


@app.delete("/api/rules/{rid}", dependencies=auth)
def delete_rule(rid: int, c=Depends(conn)):
    c.execute("DELETE FROM rules WHERE id=?", (rid,))
    return {"ok": True}


@app.get("/api/bank-debits", dependencies=auth)
def get_debits(c=Depends(conn)):
    return [dict(r) for r in c.execute("SELECT * FROM bank_debits WHERE ended_from IS NULL ORDER BY COALESCE(day_of_month,99), name")]


def _clean_account(v, c):
    if v in (None, ""):
        return None
    keys = {a["key"] for a in db.accounts(c)}
    if v in keys:
        return v
    if v == "Bank Account":
        return v
    legacy = {"Joint": "joint", "Personal": "kirk_chequing"}.get(v)
    if legacy and legacy in keys:
        return legacy
    raise HTTPException(400, "Unknown account.")


class DebitIn(BaseModel):
    name: str
    amount: int
    day_of_month: Optional[int] = None
    account: Optional[str] = None
    item_id: Optional[int] = None
    active: bool = True
    note: Optional[str] = None


@app.post("/api/bank-debits", dependencies=auth)
def add_debit(body: DebitIn, c=Depends(conn)):
    cur = c.execute("INSERT INTO bank_debits(name,amount,day_of_month,account,item_id,active,note) VALUES(?,?,?,?,?,?,?)",
                    (body.name.strip(), body.amount, body.day_of_month, _clean_account(body.account, c), body.item_id, int(body.active), body.note))
    return {"id": cur.lastrowid}


@app.put("/api/bank-debits/{did}", dependencies=auth)
def put_debit(did: int, body: DebitIn, c=Depends(conn)):
    c.execute("UPDATE bank_debits SET name=?,amount=?,day_of_month=?,account=?,item_id=?,active=?,note=? WHERE id=?",
              (body.name.strip(), body.amount, body.day_of_month, _clean_account(body.account, c), body.item_id, int(body.active), body.note, did))
    return {"ok": True}


class DebitAccount(BaseModel):
    account: str


@app.patch("/api/bank-debits/{did}/account", dependencies=auth)
def patch_debit_account(did: int, body: DebitAccount, c=Depends(conn)):
    c.execute("UPDATE bank_debits SET account=? WHERE id=?", (_clean_account(body.account, c), did))
    return {"ok": True}


class DebitItem(BaseModel):
    item_id: int
    month: str


@app.patch("/api/bank-debits/{did}/item", dependencies=auth)
def patch_debit_item(did: int, body: DebitItem, c=Depends(conn)):
    """File a bank debit under a category, from the month being looked at on."""
    d = c.execute("SELECT * FROM bank_debits WHERE id=?", (did,)).fetchone()
    if not d:
        raise HTTPException(404, "Bank debit not found.")
    if not c.execute("SELECT 1 FROM items WHERE id=?", (body.item_id,)).fetchone():
        raise HTTPException(400, "Choose a category.")
    c.execute("UPDATE bank_debits SET item_id=? WHERE id=?", (body.item_id, did))
    if d["item_id"]:   # months where it is already recorded move with it
        c.execute("UPDATE transactions SET item_id=? WHERE month>=? AND item_id=? AND source='bank' AND description=?",
                  (body.item_id, body.month, d["item_id"], d["name"] + " (pre-authorized)"))
    elif c.execute("SELECT 1 FROM transactions WHERE month=? AND source='bank' LIMIT 1", (body.month,)).fetchone():
        service.post_bank_debits(c, body.month, only=did)   # the other debits are recorded already, so there is no button left to press
    return {"ok": True}


@app.delete("/api/bank-debits/{did}", dependencies=auth)
def del_debit(did: int, c=Depends(conn)):
    c.execute("DELETE FROM bank_debits WHERE id=?", (did,))
    return {"ok": True}


class AccountIn(BaseModel):
    name: Optional[str] = None
    float: Optional[int] = None


def _acct_name(v):
    v = (v or "").strip()
    if not (1 <= len(v) <= 30):
        raise HTTPException(400, "Give the account a short name.")
    return v


@app.get("/api/accounts", dependencies=auth)
def get_accounts(c=Depends(conn)):
    return db.accounts(c)


@app.post("/api/accounts", dependencies=auth)
def add_account(body: AccountIn, c=Depends(conn)):
    name = _acct_name(body.name)
    flt = body.float or 0
    if flt < 0:
        raise HTTPException(400, "The float can't be negative.")
    if c.execute("SELECT 1 FROM accounts WHERE active=1 AND lower(name)=lower(?)", (name,)).fetchone():
        raise HTTPException(400, "You already have an account with that name.")
    key = "a" + secrets.token_hex(4)
    nxt = (c.execute("SELECT COALESCE(MAX(sort),-1)+1 FROM accounts").fetchone()[0])
    c.execute("INSERT INTO accounts(key,name,float,sort) VALUES(?,?,?,?)", (key, name, flt, nxt))
    return {"key": key}


class AccountOrder(BaseModel):
    keys: list[str]


@app.put("/api/accounts/order", dependencies=auth)
def order_accounts(body: AccountOrder, c=Depends(conn)):
    """The order you want your accounts in. Every list of accounts follows it."""
    if sorted(body.keys) != sorted(a["key"] for a in db.accounts(c)):
        raise HTTPException(400, "Your accounts have changed. Reload the page and try again.")
    for n, key in enumerate(body.keys):
        c.execute("UPDATE accounts SET sort=? WHERE key=?", (n, key))
    return {"ok": True}


@app.patch("/api/accounts/{key}", dependencies=auth)
def edit_account(key: str, body: AccountIn, c=Depends(conn)):
    if not c.execute("SELECT 1 FROM accounts WHERE key=? AND active=1", (key,)).fetchone():
        raise HTTPException(404, "No such account.")
    if body.name is not None:
        name = _acct_name(body.name)
        if c.execute("SELECT 1 FROM accounts WHERE active=1 AND key<>? AND lower(name)=lower(?)", (key, name)).fetchone():
            raise HTTPException(400, "You already have an account with that name.")
        c.execute("UPDATE accounts SET name=? WHERE key=?", (name, key))
    if body.float is not None:
        if body.float < 0:
            raise HTTPException(400, "The float can't be negative.")
        c.execute("UPDATE accounts SET float=? WHERE key=?", (body.float, key))
    return {"ok": True}


@app.delete("/api/accounts/{key}", dependencies=auth)
def delete_account(key: str, c=Depends(conn)):
    """Hide the account from now on. Past balances stay in the history. Bank debits that left from it move to the account the cards are paid from."""
    left = [a["key"] for a in db.accounts(c) if a["key"] != key]
    if key not in {a["key"] for a in db.accounts(c)}:
        raise HTTPException(404, "No such account.")
    if not left:
        raise HTTPException(400, "Keep at least one account.")
    cards_acct = db.settings(c).get("cards_account")
    if cards_acct == key or cards_acct not in left:
        cards_acct = left[0]
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('cards_account',?)", (cards_acct,))
    c.execute("UPDATE bank_debits SET account=? WHERE account=?", (cards_acct, key))
    c.execute("UPDATE accounts SET active=0 WHERE key=?", (key,))
    return {"ok": True, "moved_to": cards_acct}


class PersonIn(BaseModel):
    name: str
    new_name: Optional[str] = None


def _people(c):
    import json
    try:
        return list(json.loads(db.settings(c).get("etransfer_people") or "[]"))
    except Exception:
        return []


def _save_people(c, people):
    import json
    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('etransfer_people',?)", (json.dumps(people),))


def _person(v):
    v = (v or "").strip()
    if not (1 <= len(v) <= 40) or "," in v:
        raise HTTPException(400, "Give the person a short name, without commas.")
    return v


@app.post("/api/etransfer-people", dependencies=auth)
def add_person(body: PersonIn, c=Depends(conn)):
    name, people = _person(body.name), _people(c)
    if name.lower() in [p.lower() for p in people]:
        raise HTTPException(400, "That person is already in the list.")
    if len(people) >= 30:
        raise HTTPException(400, "That's plenty of people. Remove one first.")
    _save_people(c, people + [name])
    return {"people": people + [name]}


@app.patch("/api/etransfer-people", dependencies=auth)
def rename_person(body: PersonIn, c=Depends(conn)):
    old, new, people = body.name, _person(body.new_name), _people(c)
    if old not in people:
        raise HTTPException(404, "No such person.")
    if new.lower() != old.lower() and new.lower() in [p.lower() for p in people]:
        raise HTTPException(400, "That person is already in the list.")
    people = [new if p == old else p for p in people]
    _save_people(c, people)
    # earlier months keep their amounts under the new name
    c.execute("UPDATE OR REPLACE incomes SET name=? WHERE name=?", ("ET:" + new, "ET:" + old))
    return {"people": people}


@app.delete("/api/etransfer-people", dependencies=auth)
def remove_person(body: PersonIn, c=Depends(conn)):
    """Hide the person from the Income tab. Amounts already entered stay in the totals."""
    people = _people(c)
    if body.name not in people:
        raise HTTPException(404, "No such person.")
    people = [p for p in people if p != body.name]
    _save_people(c, people)
    return {"people": people}


@app.get("/api/settings", dependencies=auth)
def get_settings(c=Depends(conn)):
    return db.settings(c)


@app.put("/api/settings", dependencies=auth)
def put_settings(body: dict, c=Depends(conn)):
    for k, v in body.items():
        if k not in db.DEFAULT_SETTINGS or k == "fund_balance_date":
            continue
        if k == "theme":
            if v not in ("blue", "purple", "teal", "green", "orange", "rose", "slate", "white", "forest", "ocean", "plum", "sunset"):
                raise HTTPException(400, "Unknown colour palette.")
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v)); continue
        if k == "mode":
            if v not in ("auto", "light", "dark"):
                raise HTTPException(400, "Mode must be auto, light or dark.")
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v)); continue
        if k == "nav":
            if v not in ("left", "top"):
                raise HTTPException(400, "Menu position must be left or top.")
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v)); continue
        if k.startswith("name_") or k.startswith("pay_label_"):
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, str(v).strip()[:30] or db.DEFAULT_SETTINGS[k])); continue
        if k == "cards_account":
            if v not in {a["key"] for a in db.accounts(c)}:
                raise HTTPException(400, "Pick one of your accounts.")
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, v)); continue
        if k == "etransfer_people":
            import json
            try:
                people = json.loads(v) if isinstance(v, str) else v
                assert isinstance(people, list) and len(people) <= 30 and all(isinstance(x, str) and 0 < len(x.strip()) <= 40 for x in people)
            except Exception:
                raise HTTPException(400, "People must be a list of names.")
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, json.dumps([x.strip() for x in people]))); continue
        if k == "avg_basis" and v not in ("needs", "needs_wants"):
            raise HTTPException(400, "Basis must be needs or needs_wants.")
        blank_ok = k in ("fund_atb", "fund_scotia", "fund_ws") and str(v) == ""
        if k != "avg_basis" and not blank_ok and not str(v).isdigit():
            raise HTTPException(400, "Enter a whole number.")
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, str(v)))
        if k in ("fund_balance", "fund_atb", "fund_scotia", "fund_ws"):
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('fund_balance_date',?)", (time.strftime("%Y-%m-%d"),))
    return db.settings(c)


@app.post("/api/rules/reapply", dependencies=auth)
def reapply_rules(c=Depends(conn)):
    """Run the rules and merchant guesses again over transactions filed under Uncategorized."""
    unc = c.execute("SELECT id FROM items WHERE name='Uncategorized'").fetchone()
    if not unc:
        return {"moved": 0}
    rules = service.load_rules(c)
    moved = 0
    for t in c.execute("SELECT id, description, amount FROM transactions WHERE item_id=? AND kind IN ('purchase','refund')", (unc[0],)).fetchall():
        iid = service.suggest_item(rules, t["description"], t["amount"]) or service.merchants.guess(c, t["description"])
        if iid and iid != unc[0]:
            c.execute("UPDATE transactions SET item_id=? WHERE id=?", (iid, t["id"])); moved += 1
    c.commit()
    return {"moved": moved}


@app.get("/api/backup", dependencies=auth)
def backup(request: Request):
    import sqlite3
    tmp = tempfile.mkdtemp(prefix="bk-")
    dst = os.path.join(tmp, "budget-backup.db")
    src = sqlite3.connect(users.data_path(request.state.user))
    out = sqlite3.connect(dst)
    src.backup(out)
    out.close(); src.close()
    return FileResponse(dst, filename="budget-backup.db", media_type="application/octet-stream")


@app.post("/api/restore", dependencies=auth)
async def restore(request: Request, file: UploadFile = File(...)):
    """Replace everything with a backup made by /api/backup (for a new container or a new computer)."""
    import sqlite3
    tmp = tempfile.mkdtemp(prefix="rs-")
    path = os.path.join(tmp, "upload.db")
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        ok = src.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.DatabaseError:
        raise HTTPException(400, "That file is not a backup from this app.")
    if not ok or not {"sections", "items", "statements", "transactions", "settings"} <= names:
        src.close()
        raise HTTPException(400, "That file is not a backup from this app.")
    # keep a safety copy of what is there now, then copy the backup over it
    mine = users.data_path(request.state.user)
    keep = os.path.join(os.path.dirname(mine), "before-restore-" + os.path.basename(mine))
    cur = sqlite3.connect(mine); safe = sqlite3.connect(keep); cur.backup(safe); safe.close(); cur.close()
    dst = sqlite3.connect(mine); src.backup(dst); dst.close(); src.close()
    db.init(mine)                               # bring an older backup up to date
    shutil.rmtree(tmp, ignore_errors=True)
    return {"ok": True}


@app.get("/api/export.csv", dependencies=auth)
def export_csv(c=Depends(conn)):
    import csv, io
    out = io.StringIO(); w = csv.writer(out)
    w.writerow(["Month", "Date", "Card", "Section", "Category", "Description", "Amount", "Kind"])
    for r in c.execute("""SELECT t.month, COALESCE(t.txn_date, t.post_date, ''), COALESCE(cd.name,''), COALESCE(s.name,''), COALESCE(i.name,''), t.description, t.amount, t.kind
                          FROM transactions t LEFT JOIN items i ON i.id=t.item_id LEFT JOIN sections s ON s.id=i.section_id
                          LEFT JOIN cards cd ON cd.id=t.card_id ORDER BY t.month, t.txn_date"""):
        w.writerow([r[0], r[1], r[2], r[3], r[4], r[5], f"{r[6] / 100:.2f}", r[7]])
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=transactions.csv"})

# ------------------------------------------------------------------ saved statement PDFs
def _pending_dir():
    d = Path(db.DATA_DIR) / "pending"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clean_pending():
    cutoff = time.time() - 2 * 86400
    for f in _pending_dir().glob("*.pdf"):
        if f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)


def _keep_pending(path):
    tok = secrets.token_hex(16)
    shutil.copyfile(path, _pending_dir() / f"{tok}.pdf")
    return tok


def _store_pdf(c, user, sid, token):
    import re
    if not token or not re.fullmatch(r"[0-9a-f]{32}", token):
        return
    src = _pending_dir() / f"{token}.pdf"
    if not src.exists():
        return
    d = Path(db.DATA_DIR) / "files" / user["username"]
    d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, d / f"{sid}.pdf")
    c.execute("UPDATE statements SET pdf_file=? WHERE id=?", (f"files/{user['username']}/{sid}.pdf", sid))


@app.get("/api/statements/{sid}/pdf", dependencies=auth)
def statement_pdf(sid: int, request: Request, c=Depends(conn)):
    r = c.execute("SELECT pdf_file FROM statements WHERE id=?", (sid,)).fetchone()
    if not r or not r["pdf_file"] or not r["pdf_file"].startswith("files/" + users.owner(request.state.user)["username"] + "/"):
        raise HTTPException(404, "The PDF for this statement wasn't saved.")
    p = Path(db.DATA_DIR) / r["pdf_file"]
    if not p.exists():
        raise HTTPException(404, "The PDF file is missing from the data folder.")
    return FileResponse(p, media_type="application/pdf", headers={"Content-Disposition": "inline"})


# ------------------------------------------------------------------ cards
class CardIn(BaseModel):
    name: str


@app.post("/api/cards", dependencies=auth)
def add_card(body: CardIn, c=Depends(conn)):
    name = body.name.strip()
    if not (1 <= len(name) <= 40):
        raise HTTPException(400, "Give the card a short name.")
    r = c.execute("SELECT id FROM cards WHERE lower(name)=lower(?)", (name,)).fetchone()
    if r:
        c.execute("UPDATE cards SET active=1 WHERE id=?", (r[0],))
        return {"id": r[0]}
    return {"id": c.execute("INSERT INTO cards(name,kind,active) VALUES(?,'credit',1)", (name,)).lastrowid}


@app.patch("/api/cards/{cid}", dependencies=auth)
def rename_card(cid: int, body: CardIn, c=Depends(conn)):
    name = body.name.strip()
    if not (1 <= len(name) <= 40):
        raise HTTPException(400, "Give the card a short name.")
    if c.execute("SELECT 1 FROM cards WHERE lower(name)=lower(?) AND id<>?", (name, cid)).fetchone():
        raise HTTPException(400, "You already have a card with that name.")
    c.execute("UPDATE cards SET name=? WHERE id=? AND kind='credit'", (name, cid))
    return {"ok": True}


@app.delete("/api/cards/{cid}", dependencies=auth)
def remove_card(cid: int, c=Depends(conn)):
    """Hide the card from now on. Its statements and charges stay, so past months and averages don't change."""
    c.execute("UPDATE cards SET active=0 WHERE id=? AND kind='credit'", (cid,))
    return {"ok": True}


# ------------------------------------------------------------------ the Home page, month by month
@app.get("/api/months/{month}/overview", dependencies=auth)
def month_overview(month: str, c=Depends(conn)):
    service.ensure_recurring(c)
    o = calc.month_overview(c, db.settings(c), month)
    o["by_account"] = [dict(r) for r in c.execute(
        """SELECT a.name AS name, SUM(t.amount) AS total, COUNT(*) AS n FROM transactions t JOIN accounts a ON a.key=t.paid_from
           WHERE t.month=? AND t.paid_from IS NOT NULL GROUP BY a.key ORDER BY a.sort""", (month,))]
    o["by_account_entries"] = [dict(r) for r in c.execute(
        """SELECT t.id, t.description, t.amount, t.paid_from AS account_key, a.name AS account, i.name AS item, t.item_id,
                  COALESCE(t.freq,'once') AS freq, t.day, t.txn_date AS date, t.anchor IS NOT NULL AS dated, t.paid_on IS NOT NULL AS paid
           FROM transactions t JOIN accounts a ON a.key=t.paid_from LEFT JOIN items i ON i.id=t.item_id
           WHERE t.month=? AND t.paid_from IS NOT NULL ORDER BY t.txn_date, t.id""", (month,))]
    return o


@app.put("/api/months/{month}/balances", dependencies=auth)
def put_balances(month: str, body: dict, c=Depends(conn)):
    for k, v in body.items():
        if k not in {a["key"] for a in db.accounts(c)}:
            continue
        if v in (None, ""):
            c.execute("DELETE FROM balances WHERE month=? AND account=?", (month, k))
        elif isinstance(v, int):
            c.execute("INSERT OR REPLACE INTO balances(month,account,amount) VALUES(?,?,?)", (month, k, v))
        else:
            raise HTTPException(400, "A balance must be a dollar amount.")
    return {"ok": True}


@app.delete("/api/months/{month}/debits/{did}", dependencies=auth)
def end_debit(month: str, did: int, c=Depends(conn)):
    """Delete a bank debit from this month on. Earlier months keep it, so their history does not change."""
    import re
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise HTTPException(400, "Month must look like 2026-11.")
    d = c.execute("SELECT * FROM bank_debits WHERE id=?", (did,)).fetchone()
    if not d:
        raise HTTPException(404, "Bank debit not found.")
    c.execute("UPDATE bank_debits SET ended_from=? WHERE id=?", (month, did))
    if d["item_id"]:
        c.execute("DELETE FROM transactions WHERE month>=? AND item_id=? AND source='bank' AND description=?",
                  (month, d["item_id"], d["name"] + " (pre-authorized)"))
    for t in ("debit_paid", "debit_month"):
        c.execute(f"DELETE FROM {t} WHERE month>=? AND debit_id=?", (month, did))
    return {"ok": True}


class PaidIn(BaseModel):
    paid: bool


@app.put("/api/months/{month}/debits/{did}", dependencies=auth)
def put_debit_paid(month: str, did: int, body: PaidIn, c=Depends(conn)):
    if body.paid:
        c.execute("INSERT OR REPLACE INTO debit_paid(month,debit_id,paid_date) VALUES(?,?,?)", (month, did, time.strftime("%Y-%m-%d")))
    else:
        c.execute("DELETE FROM debit_paid WHERE month=? AND debit_id=?", (month, did))
    return {"ok": True}



class DebitDay(BaseModel):
    day: Optional[int] = None


@app.patch("/api/bank-debits/{did}/day", dependencies=auth)
def patch_debit_day(did: int, body: DebitDay, c=Depends(conn)):
    if body.day is not None and not 1 <= body.day <= 31:
        raise HTTPException(400, "The day must be between 1 and 31.")
    c.execute("UPDATE bank_debits SET day_of_month=? WHERE id=?", (body.day, did))
    return {"ok": True}


class DebitAmt(BaseModel):
    amount: Optional[int] = None


@app.put("/api/months/{month}/debits/{did}/amount", dependencies=auth)
def put_debit_amount(month: str, did: int, body: DebitAmt, c=Depends(conn)):
    """This month's amount for a regular bank debit (it can vary a little). Empty goes back to the usual amount."""
    d = c.execute("SELECT * FROM bank_debits WHERE id=?", (did,)).fetchone()
    if not d:
        raise HTTPException(404, "Bank debit not found.")
    if body.amount is None or body.amount == d["amount"]:
        c.execute("DELETE FROM debit_month WHERE month=? AND debit_id=?", (month, did))
        new = d["amount"]
    else:
        if body.amount <= 0 or body.amount > 10**10:
            raise HTTPException(400, "Enter an amount.")
        c.execute("INSERT OR REPLACE INTO debit_month(month,debit_id,amount) VALUES(?,?,?)", (month, did, body.amount))
        new = body.amount
    if d["item_id"]:   # already recorded for this month? keep the spending list in step
        c.execute("UPDATE transactions SET amount=? WHERE month=? AND item_id=? AND source='bank' AND description=?",
                  (new, month, d["item_id"], d["name"] + " (pre-authorized)"))
    return {"ok": True}


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.middleware("http")
async def no_stale_pages(request: Request, call_next):
    r = await call_next(request)
    if request.url.path in ("/app.js", "/style.css", "/index.html", "/manifest.webmanifest"):
        r.headers["Cache-Control"] = "no-cache"
    return r


app.mount("/", StaticFiles(directory=STATIC), name="static")
