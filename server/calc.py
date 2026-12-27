"""Monthly totals, income/unused, averages and the emergency-fund target."""
from datetime import date

from . import db

SPEND_SQL = "t.kind NOT IN ('payment','cashback')"


def month_rows(c, month):
    return c.execute(f"""
        SELECT t.id, t.amount, t.one_off, t.description, t.txn_date, t.source, COALESCE(t.freq,'once') AS freq, k.name AS card, i.id AS item_id, i.name AS item,
               i.offsets, i.bump, i.income, s.name AS section, s.bucket, s.id AS section_id
        FROM transactions t LEFT JOIN items i ON i.id=t.item_id LEFT JOIN sections s ON s.id=i.section_id
        LEFT JOIN cards k ON k.id=t.card_id
        WHERE t.month=? AND {SPEND_SQL}""", (month,)).fetchall()


def bucket_totals(rows, skip_one_off=False):
    b = {"needs": 0, "wants": 0, "savings": 0}
    for r in rows:
        if skip_one_off and r["one_off"]:
            continue
        if r["bucket"] in b:
            b[r["bucket"]] += r["amount"]
        elif r["offsets"] in ("needs", "wants"):          # money back / spread: comes off that bucket
            b[r["offsets"]] -= r["amount"]
    return b


def month_figures(c, month, skip_one_off=False, rows=None):
    """Income, needs, wants, savings and unused for a month.

    A month that only holds figures loaded from the spreadsheet uses the spreadsheet's own numbers, exactly as its tab shows.
    Once a statement is imported for the month the app works everything out itself."""
    rows = month_rows(c, month) if rows is None else rows
    legacy = c.execute("SELECT * FROM month_summaries WHERE month=?", (month,)).fetchone()
    app_made = c.execute("SELECT 1 FROM transactions WHERE month=? AND source IN ('statement','bank') LIMIT 1", (month,)).fetchone()
    if legacy and not app_made:
        extra = c.execute("SELECT COALESCE(SUM(amount),0) FROM incomes WHERE month=? AND name NOT IN ('Kirk','Steph')", (month,)).fetchone()[0]
        li = legacy["income"] + extra if legacy["income"] is not None else None
        lu = legacy["unused"] + extra if legacy["unused"] is not None else None
        return dict(income=li, needs=legacy["needs"], wants=legacy["wants"], savings=legacy["savings"], unused=lu, legacy=True)
    b = bucket_totals(rows, skip_one_off)
    inc = c.execute("SELECT SUM(amount), COUNT(*) FROM incomes WHERE month=?", (month,)).fetchone()
    income = None
    if inc[1]:
        income = inc[0] + sum(r["amount"] * r["income"] for r in rows if r["income"])
    unused = None if income is None else income - b["needs"] - b["wants"] - b["savings"]
    return dict(income=income, needs=b["needs"], wants=b["wants"], savings=b["savings"], unused=unused, legacy=False)


def month_summary(c, month, current_month=""):
    rows = month_rows(c, month)
    secs = {}
    for s in c.execute("SELECT id,name,bucket,sort FROM sections ORDER BY sort"):
        secs[s["id"]] = dict(id=s["id"], name=s["name"], bucket=s["bucket"], total=0, items={})
    cards = {}
    for r in rows:
        card = r["card"]
        if card and r["bucket"] != "moneyback":
            cards[card] = cards.get(card, 0) + r["amount"]
        if r["section_id"] is None:
            continue
        sec = secs[r["section_id"]]
        sec["total"] += r["amount"]
        it = sec["items"].setdefault(r["item_id"], dict(id=r["item_id"], name=r["item"], total=0, cards={}, count=0))
        it["total"] += r["amount"]
        it["count"] += 1
        if card:
            it["cards"][card] = it["cards"].get(card, 0) + r["amount"]
    out = []
    for s in secs.values():
        if s["items"]:
            s["items"] = sorted(s["items"].values(), key=lambda x: -abs(x["total"]))
            out.append(s)
    figs = month_figures(c, month, rows=rows)
    incomes = {r["name"]: r["amount"] for r in c.execute("SELECT name,amount FROM incomes WHERE month=?", (month,))}
    loose = [dict(id=r["id"], description=r["description"], amount=r["amount"], date=r["txn_date"], source=r["source"], freq=r["freq"])
             for r in rows if r["section_id"] is None]
    loose_debits = [dict(r) for r in c.execute("""SELECT d.id, d.name, COALESCE(m.amount, d.amount) AS amount FROM bank_debits d
        LEFT JOIN debit_month m ON m.debit_id=d.id AND m.month=? WHERE d.active=1 AND (d.ended_from IS NULL OR d.ended_from>?) AND d.item_id IS NULL ORDER BY d.name""", (month, month))]
    # A bank debit added after the month's debits were recorded is on Payments due but not yet in Spending.
    unrecorded = []
    if month >= current_month and any(r["source"] == "bank" for r in rows):
        unrecorded = [dict(r) for r in c.execute("""SELECT d.id, d.name, COALESCE(m.amount, d.amount) AS amount FROM bank_debits d
            LEFT JOIN debit_month m ON m.debit_id=d.id AND m.month=? WHERE d.active=1 AND (d.ended_from IS NULL OR d.ended_from>?) AND d.item_id IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM transactions t JOIN cards k ON k.id=t.card_id WHERE t.month=? AND k.kind='bank'
                            AND t.item_id=d.item_id AND t.source IN ('bank','sheet')) ORDER BY d.name""", (month, month, month))]
    return dict(month=month, unrecorded_debits=unrecorded, uncategorized=loose, uncategorized_debits=loose_debits, sections=out, cards=cards, buckets={k: figs[k] for k in ("needs", "wants", "savings")},
                figures=figs, incomes=incomes)


def months_with_data(c):
    return [r[0] for r in c.execute(f"SELECT DISTINCT t.month FROM transactions t WHERE {SPEND_SQL} ORDER BY t.month")]


def month_flags(c, month):
    """Warnings that make a month's total unreliable."""
    flags = []
    has_debits = c.execute("SELECT COUNT(*) FROM bank_debits d WHERE d.active=1 AND (d.ended_from IS NULL OR d.ended_from>?)", (month,)).fetchone()[0]
    if has_debits and not c.execute("""SELECT 1 FROM transactions t JOIN cards k ON k.id=t.card_id
                                       WHERE t.month=? AND k.kind='bank'""", (month,)).fetchone():
        flags.append("No bank debits recorded for this month")
    for k in c.execute("SELECT id,name FROM cards WHERE kind='credit' AND active=1").fetchall():
        used_ever = c.execute("SELECT 1 FROM transactions WHERE card_id=? AND kind NOT IN ('payment','cashback') LIMIT 1", (k["id"],)).fetchone()
        has_now = c.execute("SELECT 1 FROM transactions WHERE card_id=? AND month=? AND kind NOT IN ('payment','cashback') LIMIT 1", (k["id"], month)).fetchone()
        if used_ever and not has_now and k["name"] in ("Scotia", "Simplii"):
            flags.append(f"No {k['name']} charges for this month")
    n = c.execute(f"SELECT COUNT(*) FROM transactions t WHERE t.month=? AND {SPEND_SQL}", (month,)).fetchone()[0]
    if n < 15:
        flags.append(f"Only {n} entries, so it looks unfinished")
    return flags


def insurance_estimates(c, bump):
    """Next year's insurance: each policy's latest payment plus the yearly increase."""
    out = []
    for it in c.execute("SELECT id,name FROM items WHERE bump=1 ORDER BY sort,id").fetchall():
        r = c.execute(f"""SELECT t.month, SUM(t.amount) AS amt FROM transactions t WHERE t.item_id=? AND {SPEND_SQL}
                          GROUP BY t.month HAVING amt>0 ORDER BY t.month DESC LIMIT 1""", (it["id"],)).fetchone()
        last = r["amt"] if r else 0
        out.append(dict(name=it["name"], last_amount=last, last_month=r["month"] if r else None,
                        next_estimate=(last * (100 + bump) + 50) // 100))
    return out


def averages(c, settings):
    """Emergency-fund target.

    (average monthly needs over the window) x (months to keep aside)
    + (each insurance policy's latest yearly payment, plus the yearly increase).

    Insurance is billed once a year, so it is added as a full year rather than being averaged into the months, the same
    way the spreadsheet's Summary tab does it."""
    n = max(1, int(settings.get("avg_months", 12)))
    mult = max(1, int(settings.get("fund_multiple", 6)))
    bump = max(0, int(settings.get("insurance_bump", 10)))
    basis = settings.get("avg_basis", "needs")
    skip = settings.get("exclude_one_offs", "0") == "1"
    months = months_with_data(c)[-n:]
    per_month, sec_tot, unused_vals = [], {}, []
    for m in months:
        rows = month_rows(c, m)
        f = month_figures(c, m, skip, rows)
        # Insurance comes out of whichever bucket it sits in (the spreadsheet's own months always kept it in Wants).
        ins = {"needs": 0, "wants": 0}
        for r in rows:
            if r["bump"] and not (skip and r["one_off"]):
                ins["wants" if f["legacy"] or r["bucket"] != "needs" else "needs"] += r["amount"]
        per_month.append(dict(month=m, needs=f["needs"] - ins["needs"], wants=f["wants"] - ins["wants"], savings=f["savings"], income=f["income"],
                              unused=f["unused"], legacy=f["legacy"], flags=month_flags(c, m)))
        if f["unused"] is not None:
            unused_vals.append(f["unused"])
        for r in rows:
            if r["bucket"] in ("needs", "wants") and not r["bump"] and not (skip and r["one_off"]):
                key = (r["bucket"], r["section"])
                sec_tot[key] = sec_tot.get(key, 0) + r["amount"]
    cnt = max(1, len(months))

    def avg(k):
        return round(sum(p[k] for p in per_month) / cnt) if per_month else 0
    base = avg("needs") + (avg("wants") if basis == "needs_wants" else 0)
    exact = sum(p["needs"] + (p["wants"] if basis == "needs_wants" else 0) for p in per_month) / cnt if per_month else 0
    ins_list = insurance_estimates(c, bump)
    ins_total = sum(i["next_estimate"] for i in ins_list)
    return dict(months=per_month, window=n, months_used=len(months), multiple=mult, basis=basis, insurance_bump=bump,
                avg_needs=avg("needs"), avg_wants=avg("wants"), monthly_base=base, insurance=ins_list, insurance_total=ins_total,
                fund_target=round(exact * mult) + ins_total,
                unused_avg=round(sum(unused_vals) / len(unused_vals)) if unused_vals else None, unused_months=len(unused_vals),
                sections=sorted([dict(section=k[1], bucket=k[0], avg=round(v / cnt)) for k, v in sec_tot.items()], key=lambda x: -x["avg"]))


def glance(c, n=12):
    """Average income, spending (needs + wants), savings and what is left over, across the latest months that have data."""
    months = months_with_data(c)[-n:]
    figs = [month_figures(c, m) for m in months]
    def avg(vals):
        vals = [v for v in vals if v is not None]
        return (round(sum(vals) / len(vals)) if vals else None), len(vals)
    inc, inc_n = avg([f["income"] for f in figs])
    spend, _ = avg([(f["needs"] or 0) + (f["wants"] or 0) for f in figs])
    sav, _ = avg([f["savings"] or 0 for f in figs])
    left, left_n = avg([f["unused"] for f in figs])
    return dict(months=len(months), income_months=inc_n, income=inc, spending=spend if months else None,
                savings=sav if months else None, left=left)


def dashboard(c, settings, today=None):
    today = today or date.today()
    cards = []
    for k in c.execute("SELECT id,name FROM cards WHERE kind='credit' AND active=1 ORDER BY id").fetchall():
        s = c.execute("SELECT * FROM statements WHERE card_id=? ORDER BY period_end DESC LIMIT 1", (k["id"],)).fetchone()
        if not s:
            continue
        days = (date.fromisoformat(s["due_date"]) - today).days if s["due_date"] else None
        cards.append(dict(card=k["name"], statement_id=s["id"], period_end=s["period_end"], new_balance=s["new_balance"],
                          min_payment=s["min_payment"], due_date=s["due_date"], days_left=days, paid=bool(s["paid"]),
                          account_last4=s["account_last4"], checks_ok=bool(s["checks_ok"])))
    debits = [dict(r) for r in c.execute("""SELECT d.*, i.name AS item FROM bank_debits d LEFT JOIN items i ON i.id=d.item_id
                                            WHERE d.active=1 AND d.ended_from IS NULL ORDER BY COALESCE(d.day_of_month,99), d.name""")]
    keys = {a["key"] for a in db.accounts(c)}
    ck = cards_key(settings, keys)
    for d in debits:
        key = _acct(d, keys, ck)
        d["account_key"] = key
        d["account"] = key
    unpaid = sum(x["new_balance"] for x in cards if not x["paid"])
    e = averages(c, settings)
    accounts = [dict(key=k, name=n, amount=int(settings[k]) if str(settings.get(k, "")).isdigit() else None)
                for k, n in ((("fund_atb", "Emergency savings"),) if settings.get("generic_v") else
                             (("fund_atb", "ATB bank account"), ("fund_scotia", "Scotia bank account"), ("fund_ws", "Wealthsimple")))]
    entered = [a["amount"] for a in accounts if a["amount"] is not None]
    if entered:
        bal = sum(entered)
    else:
        bal = int(settings["fund_balance"]) if str(settings.get("fund_balance", "")).isdigit() else None
    fund = dict(balance=bal, balance_date=settings.get("fund_balance_date") or None, accounts=accounts)
    if bal is not None and e["fund_target"]:
        fund.update(pct=round(bal / e["fund_target"] * 100, 1), gap=e["fund_target"] - bal,
                    months_covered=round(bal / e["monthly_base"], 1) if e["monthly_base"] else None)
    joint_debits = sum(d["amount"] for d in debits if d["account_key"] == ck)
    personal_debits = sum(d["amount"] for d in debits if d["account_key"] != ck)
    months = max(1, int(settings.get("fund_months") or 12))
    gap = fund.get("gap")
    moves = dict(joint=unpaid + joint_debits, joint_cards=unpaid, joint_debits=joint_debits, personal=personal_debits,
                 fund_gap=gap if gap is not None and gap > 0 else (0 if gap is not None else None), fund_months=months,
                 fund_monthly=-(-gap // months) if gap is not None and gap > 0 else (0 if gap is not None else None))
    return dict(moves=moves, cards=cards, cards_unpaid_total=unpaid, bank_debits=debits, bank_total=sum(d["amount"] for d in debits),
                emergency=e, fund=fund, glance=glance(c))


def month_wheels(f):
    """Share of income (or of spending, when no income is entered yet) that went to needs, wants and savings."""
    spend = (f["needs"] or 0) + (f["wants"] or 0) + (f["savings"] or 0)
    base = f["income"] if f["income"] else spend
    out = {"base": "income" if f["income"] else "spending"}
    for k in ("needs", "wants", "savings"):
        out[k] = round((f[k] or 0) / base * 100, 1) if base else 0
    return out


def month_paid_state(c, month):
    """Everything for the month paid? Card statements closing in the month, and the standing bank debits."""
    sts = c.execute("SELECT s.paid FROM statements s JOIN cards k ON k.id=s.card_id WHERE s.month=? AND k.active=1", (month,)).fetchall()
    debits = c.execute("SELECT d.id, (SELECT 1 FROM debit_paid p WHERE p.month=? AND p.debit_id=d.id) AS paid FROM bank_debits d WHERE d.active=1 AND (d.ended_from IS NULL OR d.ended_from>?)", (month, month)).fetchall()
    total = len(sts) + len(debits)
    done = sum(1 for r in sts if r["paid"]) + sum(1 for r in debits if r["paid"])
    return dict(total=total, done=done, complete=bool(total) and done == total)


def cards_key(settings, keys):
    k = settings.get("cards_account") or "joint"
    return k if k in keys else (sorted(keys)[0] if keys else "joint")


def _acct(d, keys=None, fallback="joint"):
    """Which account a bank debit leaves from. Old values (Joint, Personal, Bank Account) are mapped; anything unknown or
    hidden falls back to the account the cards are paid from."""
    keys = set(keys) if keys is not None else set(db.ACCOUNT_KEYS)
    if d["account"] in keys:
        return d["account"]
    personal = d["account"] == "Personal" or (d["account"] in (None, "", "Bank Account") and "solar" in d["name"].lower())
    legacy = "kirk_chequing" if personal else "joint"
    return legacy if legacy in keys else fallback


def month_overview(c, settings, month):
    f = month_figures(c, month)
    cards = [dict(r) for r in c.execute("""SELECT s.id, k.name AS card, s.new_balance, s.due_date, s.paid, s.account_last4, s.period_end, s.pdf_file IS NOT NULL AS has_pdf
        FROM statements s JOIN cards k ON k.id=s.card_id WHERE s.month=? AND k.active=1 ORDER BY k.id""", (month,))]
    paid_debits = {r[0]: r[1] for r in c.execute("SELECT debit_id, paid_date FROM debit_paid WHERE month=?", (month,))}
    accts = db.accounts(c)
    keys = {a["key"] for a in accts}
    ck = cards_key(settings, keys)
    debits = []
    for d in c.execute("""SELECT d.id, d.name, d.amount, d.day_of_month, d.account, d.item_id FROM bank_debits d WHERE d.active=1 AND (d.ended_from IS NULL OR d.ended_from>?)
                          ORDER BY COALESCE(d.day_of_month,99), d.name""", (month,)).fetchall():
        d = dict(d)
        d["base_amount"] = d["amount"]
        ov = c.execute("SELECT amount FROM debit_month WHERE month=? AND debit_id=?", (month, d["id"])).fetchone()
        if ov:
            d["amount"] = ov[0]
        d["changed"] = bool(ov)
        d["account_key"] = _acct(d, keys, ck)
        d["paid"] = d["id"] in paid_debits
        debits.append(d)
    bal = {r["account"]: r["amount"] for r in c.execute("SELECT account, amount FROM balances WHERE month=?", (month,))}
    out_by = {k: 0 for k in keys}
    out_by[ck] = out_by.get(ck, 0) + sum(x["new_balance"] for x in cards if not x["paid"] and x["new_balance"] > 0)
    for d in debits:
        if not d["paid"]:
            out_by[d["account_key"]] += d["amount"]
    # Entries typed in under Spending with a bank account chosen leave that account too, until they are ticked as paid.
    for t in c.execute("""SELECT paid_from, SUM(amount) AS amt FROM transactions WHERE month=? AND paid_from IS NOT NULL AND paid_on IS NULL
                          AND amount>0 GROUP BY paid_from""", (month,)).fetchall():
        k = t["paid_from"] if t["paid_from"] in keys else ck
        out_by[k] = out_by.get(k, 0) + t["amt"]
    accounts = []
    for a in accts:
        k, flt = a["key"], int(a["float"] or 0)
        b = bal.get(k)
        need = out_by[k] + flt
        accounts.append(dict(key=k, name=a["name"], balance=b, float=flt, outflow=out_by[k],
                             move_in=max(0, need - b) if b is not None else None,
                             spare=max(0, b - need) if b is not None else None))
    known = [a for a in accounts if a["balance"] is not None]
    return dict(month=month, figures=f, wheels=month_wheels(f), cards=cards, debits=debits, accounts=accounts,
                move_total=sum(a["move_in"] for a in known), spare_total=sum(a["spare"] for a in known),
                missing_balances=len(known) < len(accounts), paid=month_paid_state(c, month))
