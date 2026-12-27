"""Business logic: rules, committing statements, bank debits, spreadsheet import."""
import ast
import operator
import re
from datetime import date

from . import merchants

SPEND_KINDS = ("purchase", "refund", "fee", "interest")


def norm_desc(d):
    return re.sub(r"\s+", " ", d.upper()).strip()


def load_rules(c):
    rows = c.execute("""SELECT r.id, r.pattern, r.amount, r.item_id FROM rules r""").fetchall()
    return sorted(rows, key=lambda r: (r["amount"] is None, -len(r["pattern"])))


def suggest_item(rules, description, amount):
    d = norm_desc(description)
    for r in rules:
        if r["pattern"] in d and (r["amount"] is None or r["amount"] == abs(amount)):
            return r["item_id"]
    return None


def merchant_key(description):
    toks = []
    for t in norm_desc(description).split(" "):
        if t.startswith("#") or re.fullmatch(r"[\d\-*]+", t) or re.search(r"\d{4,}", t):
            break
        toks.append(t)
        if len(toks) == 3:
            break
    return " ".join(toks)


def card_id(c, name):
    r = c.execute("SELECT id FROM cards WHERE lower(name)=lower(?)", (name,)).fetchone()
    if not r:        # a card you added by hand under a slightly longer name still counts
        r = c.execute("SELECT id FROM cards WHERE lower(name) LIKE lower(?)||'%' ORDER BY active DESC, id", (name,)).fetchone()
    if r:
        c.execute("UPDATE cards SET active=1 WHERE id=?", (r[0],))       # a new statement brings a removed card back
        return r[0]
    return c.execute("INSERT INTO cards(name,kind,active) VALUES(?,?,1)", (name, "credit")).lastrowid


def find_existing(c, issuer, period_end):
    r = c.execute("""SELECT s.id FROM statements s JOIN cards k ON k.id=s.card_id
                     WHERE lower(k.name) LIKE lower(?)||'%' AND s.period_end=?""", (issuer, period_end)).fetchone()
    return r[0] if r else None


def enrich_parsed(c, parsed):
    """Attach rule suggestions + duplicate info to a parse result (does not save anything)."""
    rules = load_rules(c)
    for t in parsed["transactions"]:
        t["item_id"] = suggest_item(rules, t["description"], t["amount"]) if t["kind"] in SPEND_KINDS else None
        t["guess"] = 0
        if t["item_id"] is None and t["kind"] in SPEND_KINDS:
            g = merchants.guess(c, t["description"])
            if g:
                t["item_id"], t["guess"] = g, 1
        if t["kind"] in ("interest", "fee") and t["item_id"] is None:
            t["item_id"] = c.execute("SELECT id FROM items WHERE name='Interest & Fees'").fetchone()[0]
        t["one_off"] = 0
    parsed["month"] = parsed["period_end"][:7]
    parsed["duplicate_of"] = find_existing(c, parsed["issuer"], parsed["period_end"])
    return parsed


def commit_statement(c, st, replace=False, source_filename=None):
    """Save a reviewed statement. `st` is the (possibly edited) parse result from the browser."""
    if any(t["kind"] in ("purchase", "refund", "fee", "interest") and not t.get("item_id") for t in st["transactions"]):
        raise ValueError("Some transactions still need a category.")
    cid = card_id(c, st["issuer"])
    dup = find_existing(c, st["issuer"], st["period_end"])
    if dup:
        if not replace:
            raise FileExistsError(dup)
        c.execute("DELETE FROM statements WHERE id=?", (dup,))
    month = st.get("month") or st["period_end"][:7]
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError("Month must look like 2026-11.")
    cur = c.execute("""INSERT INTO statements(card_id,account_last4,period_start,period_end,statement_date,due_date,month,min_payment,
        previous_balance,payments,purchases,interest,new_balance,source_filename,checks_ok) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (cid, st.get("account_last4"), st["period_start"], st["period_end"], st.get("statement_date"), st.get("due_date"),
                     month, st.get("min_payment"), st["previous_balance"], st["payments"], st["purchases"], st.get("interest", 0),
                     st["new_balance"], source_filename, 1 if st.get("all_ok") else 0))
    sid = cur.lastrowid
    for t in st["transactions"]:
        c.execute("""INSERT INTO transactions(statement_id,month,txn_date,post_date,description,amount,card_id,sub_card,item_id,kind,one_off,source,raw_line,page)
            VALUES(?,?,?,?,?,?,?,?,?,?,?, 'statement',?,?)""",
                  (sid, month, t["txn_date"], t["post_date"], t["description"], t["amount"], cid, t.get("sub_card"),
                   t.get("item_id") if t["kind"] in SPEND_KINDS else None, t["kind"], 1 if t.get("one_off") else 0,
                   t.get("raw_line"), t.get("page")))
    # A statement replaces the hand-typed spreadsheet figures for the same card and month.
    removed = c.execute("DELETE FROM transactions WHERE source='sheet' AND month=? AND card_id=?", (month, cid)).rowcount
    # Mark earlier statements of this card paid when this one shows a payment covering them.
    pays = [t for t in st["transactions"] if t["kind"] == "payment"]
    paid_total = -sum(t["amount"] for t in pays)
    last_pay = max((t["txn_date"] for t in pays), default=None)
    for prev in c.execute("SELECT id,new_balance FROM statements WHERE card_id=? AND period_end<? AND paid=0", (cid, st["period_end"])).fetchall():
        if prev["new_balance"] <= 0 or paid_total >= prev["new_balance"]:
            c.execute("UPDATE statements SET paid=1, paid_date=? WHERE id=?", (last_pay, prev["id"]))
    return sid, removed


def remember_rules(c, remembers):
    """remembers: [{description, item_id}] -> new rules keyed by the merchant name."""
    n = 0
    for r in remembers:
        key = merchant_key(r["description"])
        if len(key) < 4:
            continue
        cur = c.execute("INSERT OR IGNORE INTO rules(pattern,item_id,amount) VALUES(?,?,NULL)", (key, r["item_id"]))
        n += cur.rowcount
    return n


def post_bank_debits(c, month, only=None):
    bank = card_id(c, "Bank Account")
    made = 0
    for d in c.execute("SELECT * FROM bank_debits WHERE active=1 AND (ended_from IS NULL OR ended_from>?)", (month,)).fetchall():
        if not d["item_id"] or (only and d["id"] != only):
            continue
        exists = c.execute("SELECT 1 FROM transactions WHERE month=? AND card_id=? AND item_id=? AND source IN ('bank','sheet')",
                           (month, bank, d["item_id"])).fetchone()
        if exists:
            continue
        c.execute("""INSERT INTO transactions(statement_id,month,txn_date,description,amount,card_id,item_id,kind,source)
                     VALUES(NULL,?,?,?,?,?,?, 'purchase','bank')""",
                  (month, f"{month}-{min(d['day_of_month'] or 1, 28):02d}", d["name"] + " (pre-authorized)",
                   (c.execute("SELECT amount FROM debit_month WHERE month=? AND debit_id=?", (month, d["id"])).fetchone() or [d["amount"]])[0], bank, d["item_id"]))
        made += 1
    return made


# ---------------------------------------------------------------- spreadsheet history import
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def safe_eval(expr):
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return -ev(n.operand) if isinstance(n.op, ast.USub) else ev(n.operand)
        raise ValueError("unsupported")
    return ev(ast.parse(expr.lstrip("="), mode="eval"))


SHEET_SECTIONS = {"house": "House", "utilities": "Utilities", "groceries": "Groceries", "restaurant": "Restaurant",
                  "vehicle": "Vehicle", "health": "Health", "savings": "Savings", "subscription": "Subscription",
                  "cats": "Cats", "miscellenious": "Miscellaneous", "miscellaneous": "Miscellaneous", "money back": "Money Back"}
KNOWN_CARDS = {"scotia": "Scotia", "simplii": "Simplii", "cibc costco": "CIBC Costco", "atb": "ATB Mastercard", "atb mastercard": "ATB Mastercard", "bank account": "Bank Account"}
# Spreadsheet rows that belong under the new Insurance section. The sheet's single "AMA house Insurance" row held both
# policies; per the owner, the Sept 2026 $2,997.00 payment is the car policy and the Oct 2026 $3,721.00 one is the house policy.
ALIASES = {"ama house insurance": ("Insurance", "House Insurance"), "atbsi": ("Money Back", "ATBIS")}
OVERRIDES = {("2026-09", "ama house insurance", 299700): ("Insurance", "Car Insurance")}
MONTH_NAMES = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                              "september", "october", "november", "december"])}


def _num(v, formula_v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(formula_v, str) and formula_v.startswith("="):
        try:
            return float(safe_eval(formula_v))
        except Exception:
            return None
    return None


def read_workbook(path):
    """Return {month: {'rows': [...], 'section_totals': {...}}} from a workbook laid out like the monthly tabs."""
    import openpyxl
    wv = openpyxl.load_workbook(path, data_only=True)
    wf = openpyxl.load_workbook(path, data_only=False)
    out = {}
    for ws in wv.worksheets:
        m = re.fullmatch(r"([A-Za-z]+)\s+(\d{4})", ws.title.strip())
        if not m or m.group(1).lower() not in MONTH_NAMES:
            continue
        month = f"{int(m.group(2))}-{MONTH_NAMES[m.group(1).lower()]:02d}"
        wsf = wf[ws.title]
        section, rows, totals, seen_sections = None, [], {}, []
        sec_sum = {}
        for r in range(1, ws.max_row + 1):
            a, b = ws.cell(r, 1).value, ws.cell(r, 2).value
            if a is None or not str(a).strip():
                continue
            a = str(a).strip()
            low = a.lower()
            if low.endswith(" total"):
                sname = SHEET_SECTIONS.get(low[:-6].strip())
                if sname and ws.cell(r, 3).value is not None:
                    totals[sname] = round(float(ws.cell(r, 3).value or 0) * 100)
                continue
            if low in SHEET_SECTIONS and b is None and ws.cell(r, 3).value is None:
                section = SHEET_SECTIONS[low]
                seen_sections.append(section)
                continue
            if section is None:
                continue
            amt = _num(ws.cell(r, 3).value, wsf.cell(r, 3).value)
            if amt is None or round(amt * 100) == 0:
                continue
            bn = str(b).strip().lower() if b else None
            card = KNOWN_CARDS.get(bn)
            if card is None and section in ("House", "Savings"):
                card = "Bank Account"
            rows.append(dict(section=section, name=a, card=card, amount=round(amt * 100)))
            sec_sum[section] = sec_sum.get(section, 0) + round(amt * 100)
        incomes, summary = {}, {}
        for r in range(1, 16):
            label, val = ws.cell(r, 5).value, ws.cell(r, 6).value
            if not isinstance(val, (int, float)):
                continue
            if label in ("Kirk", "Steph"):
                incomes[label] = round(val * 100)
            elif label in ("Income Total", "Needs", "Wants", "Savings", "Unused"):
                summary[label.lower().split()[0]] = round(val * 100)
        out[month] = dict(rows=rows, section_totals=totals, computed=sec_sum, sheet=ws.title, incomes=incomes,
                          summary=summary if len(summary) == 5 else None)
    return out


def import_workbook(c, data, commit=False):
    """Compare/insert. Returns a report; inserts only when commit=True."""
    report = []
    sections = {r["name"]: r["id"] for r in c.execute("SELECT id,name FROM sections")}
    items = {(r["section_id"], r["name"].lower()): r["id"] for r in c.execute("SELECT id,section_id,name FROM items")}
    new_items = set()
    if commit:
        c.execute("DELETE FROM transactions WHERE source='sheet'")
    bank = card_id(c, "Bank Account") if commit else None
    for month in sorted(data):
        d = data[month]
        warn = []
        for sname, tot in d["section_totals"].items():
            got = d["computed"].get(sname, 0)
            if sname == "Money Back":
                continue
            if tot != got:
                warn.append(f"{sname}: the sheet's own total is {tot/100:,.2f} but its rows add to {got/100:,.2f}")
        total = sum(r["amount"] for r in d["rows"] if r["section"] != "Money Back")
        if len(d["rows"]) < 15:
            warn.append(f"Only {len(d['rows'])} rows have amounts, so this month looks unfinished")
        sm = d.get("summary")
        report.append(dict(month=month, sheet=d["sheet"], rows=len(d["rows"]), spending=total, warnings=warn,
                           unused=sm["unused"] if sm else None))
        if not commit:
            continue
        c.execute("DELETE FROM incomes WHERE month=?", (month,))
        c.execute("DELETE FROM month_summaries WHERE month=?", (month,))
        for who, amt in d.get("incomes", {}).items():
            c.execute("INSERT INTO incomes(month,name,amount) VALUES(?,?,?)", (month, who, amt))
        if sm:
            c.execute("INSERT INTO month_summaries(month,income,needs,wants,savings,unused) VALUES(?,?,?,?,?,?)",
                      (month, sm["income"], sm["needs"], sm["wants"], sm["savings"], sm["unused"]))
        for row in d["rows"]:
            sec = row["section"]
            name = row["name"]
            alias = OVERRIDES.get((month, name.lower(), row["amount"])) or ALIASES.get(name.lower())
            if alias:
                sec, name = alias
            sid = sections[sec]
            iid = items.get((sid, name.lower()))
            if iid is None:
                iid = c.execute("INSERT INTO items(section_id,name,offsets,sort) VALUES(?,?, 'none', 99)", (sid, name)).lastrowid
                items[(sid, name.lower())] = iid
                new_items.add(name)
            cid = card_id(c, row["card"]) if row["card"] else None
            c.execute("""INSERT INTO transactions(statement_id,month,txn_date,description,amount,card_id,item_id,kind,source)
                         VALUES(NULL,?,?,?,?,?,?, 'purchase','sheet')""",
                      (month, f"{month}-01", f"{name} (from spreadsheet)", row["amount"], cid, iid))
    complete = [m for m in sorted(data) if len(data[m]["rows"]) >= 15]
    if commit and complete:
        latest = complete[-1]
        c.execute("DELETE FROM bank_debits")
        for row in data[latest]["rows"]:
            if row["card"] == "Bank Account" and row["section"] not in ("Savings", "Money Back"):
                iid = items[(sections[row["section"]], row["name"].lower())]
                c.execute("INSERT INTO bank_debits(name,amount,item_id,account,active) VALUES(?,?,?,?,1)",
                          (row["name"], row["amount"], iid, "Personal" if "solar" in row["name"].lower() else "Joint"))
    return report, sorted(new_items)


# ---------------------------------------------------------------- entries that repeat
import calendar as _cal
from datetime import timedelta as _td


def current_month():
    """This month on the owner's clock (APP_TZ, default Alberta), so a new month starts at local midnight, not UTC midnight."""
    import os, time as _t
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(os.environ.get("APP_TZ", "America/Edmonton"))).strftime("%Y-%m")
    except Exception:
        return _t.strftime("%Y-%m")


def _add_months(m, n):
    y, mo = int(m[:4]), int(m[5:7])
    t = y * 12 + (mo - 1) + n
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def pay_dates(freq, anchor, month):
    """The dates in `month` (YYYY-MM) that an entry falls on, counted from its starting date. Weekly and biweekly follow
    the calendar, so some months have an extra one. With no starting date there is one line, on the 1st."""
    if not anchor:
        return [month + "-01"]
    a = date.fromisoformat(anchor)
    y, mo = int(month[:4]), int(month[5:7])
    last = _cal.monthrange(y, mo)[1]
    first_day, last_day = date(y, mo, 1), date(y, mo, last)
    out = []
    if freq in ("weekly", "biweekly"):
        step = 7 if freq == "weekly" else 14
        d = a
        if d < first_day:
            d = a + _td(days=((first_day - a).days + step - 1) // step * step)
        while d <= last_day:
            out.append(d); d += _td(days=step)
    elif freq == "semimonthly":
        other = a.day + 15 if a.day <= 15 else a.day - 15
        out = [date(y, mo, min(x, last)) for x in sorted({a.day, other})]
        out = [d for d in out if d >= a]
    elif freq == "yearly":
        d = date(y, mo, min(a.day, last)) if mo == a.month else None
        out = [d] if d and d >= a else []
    else:   # once, monthly
        d = date(y, mo, min(a.day, last))
        out = [d] if d >= a and (freq != "once" or (y, mo) == (a.year, a.month)) else []
    return [d.isoformat() for d in out]


def ensure_recurring(c, upto=None):
    """Hand entries marked weekly, biweekly, semi-monthly, monthly or yearly carry into each later month, up to this
    month (or the latest month that already has a statement or other entry in it), one line per payment date. It carries on only from a month where the entry exists and has not been stopped
    (deleting an entry stops it from then on). Paid ticks do not carry over; edited amounts do."""
    upto = upto or current_month()
    # A later month that already has something in it (a statement that closes next month, a one-time entry) is filled in too
    later = c.execute("SELECT MAX(month) FROM transactions WHERE NOT (source='manual' AND COALESCE(freq,'once')<>'once')").fetchone()[0]
    if later and later > upto:
        upto = later
    first = c.execute("SELECT MIN(month) FROM transactions WHERE source='manual' AND COALESCE(freq,'once')<>'once'").fetchone()[0]
    if not first or first >= upto:
        return 0
    made, m = 0, first
    while m < upto:
        m = _add_months(m, 1)
        src = c.execute("""SELECT * FROM transactions WHERE id IN (
                 SELECT MIN(id) FROM transactions WHERE source='manual' AND COALESCE(freq,'once') NOT IN ('once','yearly') AND month=? GROUP BY COALESCE(series_id,id))""",
                        (_add_months(m, -1),)).fetchall()
        src += c.execute("""SELECT * FROM transactions WHERE id IN (
                 SELECT MIN(id) FROM transactions WHERE source='manual' AND freq='yearly' AND month=? GROUP BY COALESCE(series_id,id))""",
                         (_add_months(m, -12),)).fetchall()
        for r in src:
            sid = r["series_id"] or r["id"]
            if c.execute("SELECT 1 FROM transactions WHERE series_id=? AND month=?", (sid, m)).fetchone():
                continue
            stop = c.execute("SELECT from_month FROM series_stop WHERE series_id=?", (sid,)).fetchone()
            if stop and stop[0] <= m:
                continue
            for d in pay_dates(r["freq"], r["anchor"], m):
                c.execute("""INSERT INTO transactions(month,txn_date,description,amount,item_id,card_id,kind,source,paid_from,freq,day,series_id,anchor)
                             VALUES(?,?,?,?,?,?, 'purchase','manual',?,?,?,?,?)""",
                          (m, d, r["description"], r["amount"], r["item_id"], r["card_id"], r["paid_from"], r["freq"], r["day"], sid, r["anchor"]))
                made += 1
    return made


# ---------------------------------------------------------------- bills from a simple file
BILL_COLS = {"date": ("date", "bill date", "due date", "paid"), "name": ("biller", "name", "company", "payee", "description", "vendor"),
             "amount": ("amount", "total", "amount due"), "category": ("category", "item"), "account": ("account", "paid from", "bank account")}


def _bill_amount(v):
    t = re.sub(r"[$,\s]", "", str(v or ""))
    try:
        return round(float(t) * 100)
    except ValueError:
        return None


def read_bills_csv(text):
    """Rows from a CSV with columns like date, biller, amount and, if you like, category and account."""
    import csv
    import io
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    rows = [r for r in rows if any(x.strip() for x in r)]
    if not rows:
        raise ValueError("That file is empty.")
    head = [h.strip().lower() for h in rows[0]]
    col = {}
    for key, names in BILL_COLS.items():
        for i, h in enumerate(head):
            if h in names and key not in col:
                col[key] = i
    missing = [k for k in ("date", "name", "amount") if k not in col]
    if missing:
        raise ValueError("The first row needs the columns date, biller and amount.")
    out = []
    for n, r in enumerate(rows[1:], start=2):
        g = lambda k: (r[col[k]].strip() if k in col and col[k] < len(r) else "")
        out.append(dict(line=n, date=g("date"), name=g("name"), amount=g("amount"), category=g("category"), account=g("account")))
    return out


def _find_item(c, name):
    if not name:
        return None
    sec, _, it = name.rpartition("/")
    if sec:
        r = c.execute("""SELECT i.id FROM items i JOIN sections s ON s.id=i.section_id
                         WHERE lower(s.name)=lower(?) AND lower(i.name)=lower(?)""", (sec.strip(), it.strip())).fetchone()
    else:
        r = c.execute("SELECT id FROM items WHERE lower(name)=lower(?) ORDER BY id", (name.strip(),)).fetchone()
    return r[0] if r else None


def import_bills(c, rows, commit=False):
    """Each bill either sets this month's amount for a regular bank debit with the same name, or becomes a one-time entry
    (the same as one typed in with "Add an entry"). A bill already entered with the same date, name and amount is skipped."""
    debits = c.execute("SELECT * FROM bank_debits WHERE active=1 AND ended_from IS NULL").fetchall()
    accounts = {a["key"]: a["key"] for a in c.execute("SELECT key FROM accounts").fetchall()}
    accounts.update({a["name"].lower(): a["key"] for a in c.execute("SELECT key, name FROM accounts").fetchall()})
    rules = load_rules(c)
    report = []
    for r in rows:
        res = dict(line=r["line"], date=r["date"], name=r["name"], amount=None, action=None, detail="", ok=False)
        report.append(res)
        try:
            d = date.fromisoformat(r["date"])
        except ValueError:
            res["detail"] = "The date should look like 2026-12-17."; continue
        amt = _bill_amount(r["amount"])
        if not amt or amt <= 0 or amt > 10**10:
            res["detail"] = "Enter an amount, like 129.72."; continue
        if not r["name"]:
            res["detail"] = "Add who the bill is from."; continue
        res["amount"] = amt
        month = d.isoformat()[:7]
        low = r["name"].lower()
        deb = next((x for x in debits if x["name"].lower() in low or low in x["name"].lower()), None)
        if deb:
            res.update(action="debit", ok=True, detail=f"Sets this month's amount for your bank debit \"{deb['name']}\".")
            if commit:
                if amt == deb["amount"]:
                    c.execute("DELETE FROM debit_month WHERE month=? AND debit_id=?", (month, deb["id"]))
                else:
                    c.execute("INSERT OR REPLACE INTO debit_month(month,debit_id,amount) VALUES(?,?,?)", (month, deb["id"], amt))
                if deb["item_id"]:
                    c.execute("UPDATE transactions SET amount=? WHERE month=? AND item_id=? AND source='bank' AND description=?",
                              (amt, month, deb["item_id"], deb["name"] + " (pre-authorized)"))
            continue
        item = _find_item(c, r["category"]) or suggest_item(rules, r["name"], amt)
        if not item:
            res["detail"] = ("No category called \"" + r["category"] + "\"." if r["category"] else
                             "Add a category column (for example Utilities/Gas) so I know where it goes."); continue
        acct = None
        if r["account"]:
            acct = accounts.get(r["account"]) or accounts.get(r["account"].lower())
            if not acct:
                res["detail"] = f"No bank account called \"{r['account']}\"."; continue
        desc = r["name"][:120]
        if c.execute("""SELECT 1 FROM transactions WHERE source='manual' AND txn_date=? AND lower(description)=lower(?) AND amount=?""",
                     (d.isoformat(), desc, amt)).fetchone():
            res.update(action="skip", ok=True, detail="Already entered."); continue
        iname = c.execute("SELECT name FROM items WHERE id=?", (item,)).fetchone()[0]
        res.update(action="entry", ok=True, detail=f"Adds an entry under {iname}.")
        if commit:
            cur = c.execute("""INSERT INTO transactions(month,txn_date,description,amount,item_id,card_id,kind,source,paid_from,freq,day,anchor,series_id)
                               VALUES(?,?,?,?,?,NULL,'purchase','manual',?,'once',NULL,?,NULL)""",
                            (month, d.isoformat(), desc, amt, item, acct, d.isoformat()))
            c.execute("UPDATE transactions SET series_id=id WHERE id=?", (cur.lastrowid,))
    return report
