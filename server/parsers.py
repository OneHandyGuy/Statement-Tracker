"""Statement parsers. Work on `pdftotext -layout` output.

Every parser returns a dict:
  issuer, account_last4, period_start, period_end, statement_date, due_date,
  min_payment, previous_balance, payments, purchases, interest, new_balance (all money in cents),
  transactions: [{txn_date, post_date, description, amount, kind, sub_card, category_hint}],
  checks: [{name, ok, expected, actual}]
Money is integer cents. amount > 0 is a charge, amount < 0 is a credit.
"""
import re
import subprocess
from datetime import date

MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
FULL = {m: i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"])}


class ParseError(Exception):
    pass


def cents(s):
    s = s.replace("$", "").replace(",", "").strip()
    neg = s.startswith("-") or s.endswith("-")
    s = s.strip("-").strip()
    v = round(float(s) * 100)
    return -v if neg else v


def pdf_text(path):
    out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise ParseError("Could not read this PDF (is it a scanned image or password protected?)")
    if len(out.stdout.strip()) < 200:
        raise ParseError("This PDF has no readable text. Scanned statements are not supported yet.")
    return out.stdout


def _mdy(s):
    m = re.match(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})", s.strip())
    if not m:
        raise ParseError(f"Unrecognised date: {s}")
    return date(int(m.group(3)), MONTHS[m.group(1)[:3].title()], int(m.group(2)))


def _infer(md, end):
    """'Oct 8' + period end -> full date (latest date not after the period end)."""
    m = re.match(r"([A-Za-z]{3})\w*\s+(\d{1,2})", md.strip())
    d = date(end.year, MONTHS[m.group(1).title()], int(m.group(2)))
    return date(end.year - 1, d.month, d.day) if d > end else d


def classify(desc, amount):
    d = desc.upper()
    if re.match(r"(PAYMENT\b|PAYMENT FROM|PAYMENT THANK YOU|PAIEMENT)", d) and amount < 0:
        return "payment"
    if d.startswith("CASH BACK"):
        return "cashback"
    if re.match(r"(PURCHASE )?INTEREST|INTEREST CHARGE", d):
        return "interest"
    if re.search(r"\b(ANNUAL FEE|CARD FEE|FEE)\b", d) and amount > 0 and "FEEDBACK" not in d:
        return "fee"
    return "refund" if amount < 0 else "purchase"


def detect(text):
    t = text[:6000]
    if "Simplii" in t:
        return "simplii"
    if "Scotia" in t or "Scotiabank" in t:
        return "scotia"
    return None


# ----------------------------------------------------------------------------- Scotia
SCOTIA_TXN = re.compile(
    r"^\s*(\d{3})\s+([A-Z][a-z]{2}\s+\d{1,2})\s+([A-Z][a-z]{2}\s+\d{1,2})\s+(.*?)\s+(-?[\d,]+\.\d{2})\s*(-)?\s*$")


def parse_scotia(text):
    def grab(pat, flags=0, group=1):
        m = re.search(pat, text, flags)
        return m.group(group) if m else None

    per = re.search(r"Statement Period\s+([A-Za-z]{3} \d{1,2}, \d{4})\s*-\s*([A-Za-z]{3} \d{1,2}, \d{4})", text)
    if not per:
        raise ParseError("Could not find the statement period.")
    start, end = _mdy(per.group(1)), _mdy(per.group(2))
    stmt_date = _mdy(grab(r"Statement Date\s+([A-Za-z]{3} \d{1,2}, \d{4})") or per.group(2))
    due = grab(r"Payment Due Date\s+([A-Za-z]{3} \d{1,2}, \d{4})")
    acct = grab(r"Account #\s+\d{4} X+ X+ (\d{4})")
    new_bal = grab(r"New Balance\S{0,2}\s+=\s+(\$[\d,]+\.\d{2})") or grab(r"Account Balance\S{0,2}\s+=\s+(\$[\d,]+\.\d{2})")
    prev = grab(r"Previous balance,[^\n$]*?(\$[\d,]+\.\d{2})")
    pay = grab(r"Payments/credits\s+-\s+(\$[\d,]+\.\d{2})")
    pur = grab(r"Purchases/charges\s+\+\s+(\$[\d,]+\.\d{2})")
    intr = grab(r"Interest\s+\+\s+(\$[\d,]+\.\d{2})")
    minpay = grab(r"Total Minimum Payment\s+(\$[\d,]+\.\d{2})")
    if not (new_bal and prev and pay and pur):
        raise ParseError("Could not find the account summary (balances) on page 1.")

    txns, sub_card, sub_totals = [], None, {}
    in_txns = False
    last_idx = -99
    for idx, line in enumerate(text.splitlines()):
        if "Transactions since your last statement" in line or re.match(r"\s*Transactions - continued", line):
            in_txns = True
            continue
        if not in_txns:
            continue
        hdr = re.match(r"^\s*([A-Z][A-Z .'\-]+?)\s+-\s+(\d{4} X+ X+ (\d{4}))\s*$", line)
        if hdr:
            sub_card = hdr.group(3)
            continue
        st = re.match(r"^\s*SUB-TOTAL (CREDITS|DEBITS) - \d{4} X+ X+ (\d{4})\s+(\$[\d,]+\.\d{2})\s*(-)?", line)
        if st:
            sub_totals[(st.group(2), st.group(1))] = cents(st.group(3))
            continue
        m = SCOTIA_TXN.match(line)
        if m:
            amt = cents(m.group(5))
            if m.group(6) == "-" or m.group(5).startswith("-"):
                amt = -abs(amt)
            desc = re.sub(r"\s{2,}", " ", m.group(4)).strip()
            txns.append(dict(txn_date=_infer(m.group(2), end).isoformat(), post_date=_infer(m.group(3), end).isoformat(),
                             description=desc, amount=amt, sub_card=sub_card, category_hint=None))
            last_idx = idx
            continue
        # continuation line of the previous transaction (e.g. "AMT 3.00 USD", "AB")
        if txns and idx - last_idx <= 2 and line.strip() and re.match(r"^\s{15,}\S", line) \
                and not re.search(r"Continued on page|Statement|Page \d|SUB-TOTAL", line) \
                and len(line.strip()) < 40 and not SCOTIA_TXN.match(line):
            txns[-1]["description"] += " " + line.strip()
            last_idx = idx

    for t in txns:
        t["kind"] = classify(t["description"], t["amount"])

    prev_c, pay_c, pur_c, new_c = cents(prev), cents(pay), cents(pur), cents(new_bal)
    int_c = cents(intr) if intr else 0
    checks = [dict(name="Previous balance - payments/credits + purchases/charges + interest = new balance",
                   expected=new_c, actual=prev_c - pay_c + pur_c + int_c)]
    debits = sum(t["amount"] for t in txns if t["amount"] > 0)
    credits = -sum(t["amount"] for t in txns if t["amount"] < 0)
    checks.append(dict(name="Every charge line adds up to the statement's purchases/charges", expected=pur_c, actual=debits))
    checks.append(dict(name="Every credit line adds up to the statement's payments/credits", expected=pay_c, actual=credits))
    for (sc, kind), tot in sorted(sub_totals.items()):
        mine = [t for t in txns if t["sub_card"] == sc]
        got = sum(t["amount"] for t in mine if t["amount"] > 0) if kind == "DEBITS" else -sum(t["amount"] for t in mine if t["amount"] < 0)
        checks.append(dict(name=f"Card ending {sc}: {kind.lower()} match the statement sub-total", expected=tot, actual=got))
    for c in checks:
        c["ok"] = c["expected"] == c["actual"]
    return dict(issuer="Scotia", account_last4=acct, period_start=start.isoformat(), period_end=end.isoformat(),
                statement_date=stmt_date.isoformat(), due_date=_mdy(due).isoformat() if due else None,
                min_payment=cents(minpay) if minpay else None, previous_balance=prev_c, payments=pay_c, purchases=pur_c,
                interest=int_c, new_balance=new_c, transactions=txns, checks=checks)


# ----------------------------------------------------------------------------- Simplii
SIMPLII_CATS = ["Restaurants", "Health and Education", "Retail and Grocery", "Transportation",
                "Hotel, Entertainment and Recreation", "Personal and Household Expenses",
                "Home and Office Improvement", "Other Transactions"]
SIMPLII_TXN = re.compile(r"^\s*([A-Z][a-z]{2}\s+\d{1,2})\s+([A-Z][a-z]{2}\s+\d{1,2})\s+(.*?)\s+(-?[\d,]+\.\d{2})(-|\s*CR)?\s*$")


def parse_simplii(text):
    per = re.search(r"statement period\s+([A-Za-z]+) (\d{1,2}) to ([A-Za-z]+) (\d{1,2}), (\d{4})", text, re.I)
    if not per:
        raise ParseError("Could not find the statement period.")
    ey = int(per.group(5))
    end = date(ey, FULL[per.group(3).title()], int(per.group(4)))
    sm = FULL[per.group(1).title()]
    start = date(ey if sm <= end.month else ey - 1, sm, int(per.group(2)))
    acct = (re.search(r"Account number\s+\d{4} X+ X+ (\d{4})", text) or [None, None])[1]

    def grab(pat):
        m = re.search(pat, text)
        return m.group(1) if m else None
    prev = grab(r"Previous balance\s+(\$[\d,]+\.\d{2})")
    pay = grab(r"\n\s*Payments\s+\$?([\d,]+\.\d{2})")
    oc = grab(r"Other credits\s+([\d,]+\.\d{2})")
    pur = grab(r"\n\s*Purchases\s+([\d,]+\.\d{2})")
    adv = grab(r"Cash advances\s+([\d,]+\.\d{2})")
    intr = grab(r"\n\s*Interest\s+([\d,]+\.\d{2})")
    fees = grab(r"\n\s*Fees\s+([\d,]+\.\d{2})")
    new_bal = grab(r"New balance\s+=\s+(\$[\d,]+\.\d{2})")
    minpay = grab(r"[Mm]inimum payment\s+(\$[\d,]+\.\d{2})")
    due = re.search(r"by ([A-Z][a-z]{2} \d{2}, \d{4})", text)
    if not (prev and new_bal):
        raise ParseError("Could not find the account summary (balances) on page 1.")

    txns, sub_card, section, totals = [], None, None, {}
    for line in text.splitlines():
        if re.search(r"Your payments\s*$", line):
            section = "pay"; continue
        if re.search(r"Your new charges and credits", line):
            section = "new"; continue
        if section is None:
            continue
        cm = re.match(r"^\s*Card number \d{4} X+ X+ (\d{4})", line)
        if cm:
            sub_card = cm.group(1); continue
        tm = re.match(r"^\s*Total for \d{4} X+ X+ (\d{4})\s+(\$[\d,]+\.\d{2})", line)
        if tm:
            totals[tm.group(1)] = cents(tm.group(2)); continue
        m = SIMPLII_TXN.match(line)
        if not m:
            continue
        rest = re.sub(r"^[^\x00-\x7f]\s+", "", m.group(3).strip())     # drop the cash-back multiplier marker glyph
        parts = re.split(r"\s{2,}", rest)
        cat = None
        if len(parts) > 1 and parts[-1].strip() in SIMPLII_CATS:
            cat = parts[-1].strip(); parts = parts[:-1]
        desc = re.sub(r"\s+", " ", " ".join(parts)).strip()
        amt = cents(m.group(4))
        if m.group(5) and m.group(5).strip() in ("-", "CR"):
            amt = -abs(amt)
        if section == "pay":
            amt = -abs(amt)
        txns.append(dict(txn_date=_infer(m.group(1), end).isoformat(), post_date=_infer(m.group(2), end).isoformat(),
                         description=desc, amount=amt, sub_card=sub_card if section == "new" else None, category_hint=cat))
    for t in txns:
        t["kind"] = classify(t["description"], t["amount"])

    prev_c, new_c = cents(prev), cents(new_bal)
    pay_c = cents(pay) if pay else 0
    oc_c = cents(oc) if oc else 0
    pur_c = cents(pur) if pur else 0
    adv_c = cents(adv) if adv else 0
    int_c = cents(intr) if intr else 0
    fee_c = cents(fees) if fees else 0
    checks = [dict(name="Previous balance - credits + charges = new balance", expected=new_c,
                   actual=prev_c - pay_c - oc_c + pur_c + adv_c + int_c + fee_c)]
    charges = sum(t["amount"] for t in txns if t["amount"] > 0)
    credits = -sum(t["amount"] for t in txns if t["amount"] < 0)
    checks.append(dict(name="Every charge line adds up to the statement's purchases + fees + interest",
                       expected=pur_c + adv_c + int_c + fee_c, actual=charges))
    checks.append(dict(name="Every credit line adds up to the statement's payments + other credits",
                       expected=pay_c + oc_c, actual=credits))
    for sc, tot in sorted(totals.items()):
        got = sum(t["amount"] for t in txns if t["sub_card"] == sc)
        checks.append(dict(name=f"Card ending {sc}: lines match the card total", expected=tot, actual=got))
    for c in checks:
        c["ok"] = c["expected"] == c["actual"]
    return dict(issuer="Simplii", account_last4=acct, period_start=start.isoformat(), period_end=end.isoformat(),
                statement_date=end.isoformat(), due_date=_mdy(due.group(1)).isoformat() if due else None,
                min_payment=cents(minpay) if minpay else None, previous_balance=prev_c, payments=pay_c + oc_c,
                purchases=pur_c + adv_c + fee_c, interest=int_c, new_balance=new_c, transactions=txns, checks=checks)


PARSERS = {"scotia": parse_scotia, "simplii": parse_simplii}


def locate_lines(text, txns):
    """Find each transaction's original line in the PDF text, with its page number (for the 'see the statement line' view)."""
    pages = [[re.sub(r"\s+", " ", ln).strip() for ln in pg.split("\n")] for pg in text.split("\f")]
    used = set()
    for t in txns:
        want = re.sub(r"\s+", " ", t["description"]).strip()[:14].upper()
        amt = f"{abs(t['amount']) / 100:,.2f}"
        for pn, lines in enumerate(pages, 1):
            for ln_i, ln in enumerate(lines):
                if (pn, ln_i) in used or amt not in ln or want not in ln.upper():
                    continue
                used.add((pn, ln_i))
                t["raw_line"], t["page"] = ln, pn
                break
            if "raw_line" in t:
                break
    return txns


def parse_pdf(path):
    text = pdf_text(path)
    res = parse_text(text)
    locate_lines(text, res["transactions"])
    return res


def parse_text(text):
    kind = detect(text)
    if not kind:
        raise ParseError("This doesn't look like a Scotia or Simplii statement. Other banks aren't supported yet.")
    res = PARSERS[kind](text)
    res["all_ok"] = all(c["ok"] for c in res["checks"]) and len(res["transactions"]) > 0
    return res
