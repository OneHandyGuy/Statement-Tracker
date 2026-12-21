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
    if re.search(r"CIBC Costco|CIBC\s+Costco", t):
        return "cibc"
    if re.search(r"\bATB\b", t) and re.search(r"Mastercard|MONTHLY STATEMENT", t, re.I):
        return "atb"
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


def parse_simplii(text, issuer="Simplii"):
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
    new_bal = grab(r"(?:New|Total) balance\s+=\s+(\$[\d,]+\.\d{2})")
    minpay = grab(r"[Mm]inimum [Pp]ayment\s*\d?\s+(\$[\d,]+\.\d{2})")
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
    return dict(issuer=issuer, account_last4=acct, period_start=start.isoformat(), period_end=end.isoformat(),
                statement_date=end.isoformat(), due_date=_mdy(due.group(1)).isoformat() if due else None,
                min_payment=cents(minpay) if minpay else None, previous_balance=prev_c, payments=pay_c + oc_c,
                purchases=pur_c + adv_c + fee_c, interest=int_c, new_balance=new_c, transactions=txns, checks=checks)


# ----------------------------------------------------------------------------- ATB
ATB_TXN = re.compile(r"^\s*([A-Z][a-z]{2}\s+\d{1,2})\s+(?:([A-Z][a-z]{2}\s+\d{1,2})\s+)?(\S.*?)\s+(-?[\d,]+\.\d{2})(?:\s{2,}\S.*)?\s*$")


def parse_atb(text):
    per = re.search(r"([A-Z]{3}) (\d{1,2}) to ([A-Z]{3}) (\d{1,2}), (\d{4})", text)
    if not per:
        raise ParseError("Could not find the statement period.")
    end = date(int(per.group(5)), MONTHS[per.group(3).title()], int(per.group(4)))
    start = _infer(f"{per.group(1).title()} {per.group(2)}", end)
    acct = (re.search(r"Account Number:\s+\d{4} x+ x+ (\d{4})", text, re.I) or [None, None])[1]

    def grab(pat):
        m = re.search(pat, text)
        return m.group(1) if m else None
    prev = grab(r"Your previous balance\s+(-?\$[\d,]+\.\d{2})")
    pays = grab(r"Total payments and credits\s+(-?\$[\d,]+\.\d{2})")
    pur = grab(r"Purchases and returns\s+(-?\$[\d,]+\.\d{2})")
    adv = grab(r"Cash advances and cheques\s+(\$[\d,]+\.\d{2})")
    fees = grab(r"Fees and adjustments\s+(-?\$[\d,]+\.\d{2})")
    intr = grab(r"Interest charges\s+(\$[\d,]+\.\d{2})")
    new_bal = grab(r"Your new balance\s+(-?\$[\d,]+\.\d{2})")
    minpay = grab(r"Minimum payment due\s+(\$[\d,]+\.\d{2})")
    due = re.search(r"Payment due date\s+([A-Z][a-z]+ \d{1,2}, \d{4})", text)
    if not (prev and new_bal):
        raise ParseError("Could not find the account summary (balances) on page 1.")

    txns, sub_card, section, totals, last = [], None, None, {}, None
    for line in text.splitlines():
        if re.match(r"^\s*PAYMENTS AND CREDITS", line):
            section, last = "pay", None; continue
        if re.match(r"^\s*PURCHASES AND RETURNS", line):
            section, last = "new", None; continue
        if re.match(r"^\s*INTEREST CHARGES", line):
            section, last = None, None; continue
        if section is None:
            continue
        hm = re.match(r"^\s*[A-Z][A-Z .'-]+ \d{4} x+ x+ (\d{4})(?:\s{3,}\S.*)?\s*$", line, re.I)
        if hm and "Total for" not in line:
            sub_card, last = hm.group(1), None; continue
        tm = re.match(r"^\s*Total for .*?(\$[\d,]+\.\d{2})", line)
        if tm:
            if section == "new" and sub_card:
                totals[sub_card] = cents(tm.group(1))
            last = None; continue
        if re.match(r"^\s*Total ", line):
            last = None; continue
        m = ATB_TXN.match(line)
        if m and not re.match(r"^\s*Date ", line):
            d1, d2, desc, amt = m.group(1), m.group(2), m.group(3), cents(m.group(4))
            if section == "pay":
                amt = -abs(amt)
            last = dict(txn_date=_infer(d1, end).isoformat(), post_date=_infer(d2 or d1, end).isoformat(),
                        description=re.sub(r"\s+", " ", desc).strip(), amount=amt,
                        sub_card=sub_card if section == "new" else None, category_hint=None)
            txns.append(last); continue
        # A wrapped description line: indented, no date, no amount (e.g. the province code on its own line).
        cont = re.match(r"^\s{10,}([A-Z][A-Za-z0-9 #&'.,/-]{0,40}?)(?:\s{3,}\S.*)?\s*$", line)
        if cont and last is not None and not re.search(r"[\d,]+\.\d{2}\s*$", line.split("   ")[0]):
            last["description"] = (last["description"] + " " + cont.group(1).strip()).strip()
    for t in txns:
        t["kind"] = classify(t["description"], t["amount"])

    prev_c, new_c = cents(prev), cents(new_bal)
    pay_c = -cents(pays) if pays else 0          # shown as a negative amount on the statement
    pur_c = cents(pur) if pur else 0
    adv_c = cents(adv) if adv else 0
    int_c = cents(intr) if intr else 0
    fee_c = cents(fees) if fees else 0
    checks = [dict(name="Previous balance - credits + charges = new balance", expected=new_c,
                   actual=prev_c - pay_c + pur_c + adv_c + int_c + fee_c)]
    charges = sum(t["amount"] for t in txns if t["amount"] > 0)
    credits = -sum(t["amount"] for t in txns if t["amount"] < 0)
    checks.append(dict(name="Every charge line adds up to the statement's purchases + fees + interest",
                       expected=pur_c + adv_c + int_c + fee_c, actual=charges))
    checks.append(dict(name="Every credit line adds up to the statement's payments and credits",
                       expected=pay_c, actual=credits))
    for sc, tot in sorted(totals.items()):
        got = sum(t["amount"] for t in txns if t["sub_card"] == sc)
        checks.append(dict(name=f"Card ending {sc}: lines match the card total", expected=tot, actual=got))
    for c in checks:
        c["ok"] = c["expected"] == c["actual"]
    return dict(issuer="ATB Mastercard", account_last4=acct, period_start=start.isoformat(), period_end=end.isoformat(),
                statement_date=end.isoformat(), due_date=_mdy(due.group(1)).isoformat() if due else None,
                min_payment=cents(minpay) if minpay else None, previous_balance=prev_c, payments=pay_c,
                purchases=pur_c + adv_c + fee_c, interest=int_c, new_balance=new_c, transactions=txns, checks=checks)


# ----------------------------------------------------------------------------- General reader (any other bank)
_MON = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_DATE = (rf"(?:{_MON}\.?\s+\d{{1,2}}(?:,?\s+\d{{4}})?|\d{{1,2}}\s+{_MON}\.?(?:,?\s+\d{{4}})?|\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?)")
_AMT = r"(\(?-?\$?\s?[\d,]*\d\.\d{2}\)?(?:\s?(?:CR|DR|-))?)"
GEN_TXN = re.compile(rf"^\s*(?:\d{{1,4}}\s{{2,}})?({_DATE})\s+(?:({_DATE})\s+)?(\S.*?)\s{{1,}}{_AMT}\s*$", re.I)
GEN_SKIP = re.compile(r"\b(previous|new|opening|closing|statement|total|minimum|last)\b.*\bbalance\b|^\s*total\b|\bminimum payment\b|\bcredit limit\b|\binterest rate\b|\bpage \d", re.I)
BRANDS = [("TD", "TD"), ("RBC", "RBC"), ("Royal Bank", "RBC"), ("BMO", "BMO"), ("Bank of Montreal", "BMO"), ("National Bank", "National Bank"),
          ("Tangerine", "Tangerine"), ("PC Financial", "PC Financial"), ("Canadian Tire", "Canadian Tire"), ("MBNA", "MBNA"),
          ("Capital One", "Capital One"), ("Rogers", "Rogers"), ("Walmart", "Walmart"), ("Home Trust", "Home Trust"),
          ("Desjardins", "Desjardins"), ("American Express", "Amex"), ("Amex", "Amex"), ("Brim", "Brim"), ("Neo Financial", "Neo"),
          ("Wealthsimple", "Wealthsimple"), ("Costco", "Costco"), ("Chase", "Chase"), ("Citi", "Citi"), ("Discover", "Discover"),
          ("Wells Fargo", "Wells Fargo"), ("Bank of America", "Bank of America"), ("Alberta Treasury", "ATB"), ("Servus", "Servus"),
          ("Meridian", "Meridian"), ("Coast Capital", "Coast Capital"), ("Vancity", "Vancity"), ("HSBC", "HSBC"), ("Triangle", "Triangle")]


def _gen_date(tok, end_year_hint, end=None):
    """Turn a printed date into a date. Dates without a year take the statement's year (or the year before if that would be after the end)."""
    tok = tok.strip().rstrip(".")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})$", tok)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.match(rf"({_MON})\.?\s+(\d{{1,2}})(?:,?\s+(\d{{4}}))?$", tok, re.I)
    if m:
        mo, d, y = MONTHS[m[1][:3].title()], int(m[2]), m[3]
    else:
        m = re.match(rf"(\d{{1,2}})\s+({_MON})\.?(?:,?\s+(\d{{4}}))?$", tok, re.I)
        if m:
            mo, d, y = MONTHS[m[2][:3].title()], int(m[1]), m[3]
        else:
            m = re.match(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$", tok)
            if not m:
                return None
            a, b, y = int(m[1]), int(m[2]), m[3]
            mo, d = (a, b) if a <= 12 else (b, a)
            if mo > 12:
                return None
    try:
        if y:
            y = int(y)
            return date(y + 2000 if y < 100 else y, mo, d)
        base = end.year if end else end_year_hint
        dt = date(base, mo, d)
        if end and dt > end:
            dt = date(base - 1, mo, d)
        return dt
    except ValueError:
        return None


def _gen_amount(tok):
    t = tok.strip()
    neg = t.startswith("(") or t.startswith("-") or t.endswith("-") or t.upper().endswith("CR") or "-$" in t or "- $" in t
    t = re.sub(r"[()$\s,-]|CR|DR", "", t, flags=re.I)
    try:
        v = round(float(t) * 100)
    except ValueError:
        return None
    return -v if neg else v


_AMT_RE = re.compile(_AMT)


def _txn_part(line):
    """Some statements (TD's, for one) print a summary box beside the transactions, so one text line can read
    "NOV 18  NOV 19  AMAZON.CA  $64.99   Purchases & Debits  $1,058.29". Keep only the transaction: the line up to
    the first amount that reads as a whole transaction line, so the box's figures never land on a purchase."""
    for a in _AMT_RE.finditer(line):
        rest = line[a.end():]
        if not rest.strip():
            break
        if re.match(r"\s{2,}\S", rest):
            head = line[:a.end()]
            m = GEN_TXN.match(head)
            if m and re.search(r"[A-Za-z]", m[3]):
                return head
    return line


def parse_generic(text):
    """Best-effort reader for a statement layout the app doesn't know. It reads dated lines that end in an amount, then
    checks them against the statement's own balances. The result is always flagged `generic` so the review screen can say so."""
    # Statement dates with a year anywhere in the text: used to place lines that print no year.
    full = re.findall(rf"({_MON}\.?\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}\s+{_MON}\.?,?\s+\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})", text, re.I)
    full_dates = [d for d in (_gen_date(x, 0) for x in full) if d]
    end = None
    m = re.search(rf"(?:statement (?:closing )?date|closing date|statement closing|statement period (?:ending|end))\D{{0,12}}({_DATE})", text, re.I)
    if m:
        end = _gen_date(m[1], (max(full_dates).year if full_dates else date.today().year))
    rng = re.search(rf"({_DATE})\s*(?:to|-|–|through)\s*({_DATE})", text, re.I)
    start = None
    if rng:
        e2 = _gen_date(rng[2], max(full_dates).year if full_dates else date.today().year)
        if e2 and (end is None or abs((e2 - end).days) < 10 or not m):
            end = end or e2
            start = _gen_date(rng[1], e2.year, e2)
    if end is None and full_dates:
        end = max(full_dates)
    if end is None:
        raise ParseError("I couldn't find the statement date in this PDF.")

    txns, last = [], None
    for line in text.splitlines():
        line = _txn_part(line)
        if GEN_SKIP.search(line):
            last = None; continue
        m = GEN_TXN.match(line)
        if m:
            d1 = _gen_date(m[1], end.year, end)
            d2 = _gen_date(m[2], end.year, end) if m[2] else d1
            amt = _gen_amount(m[4])
            desc = re.sub(r"\s+", " ", m[3]).strip()
            if d1 and amt is not None and desc and re.search(r"[A-Za-z]", desc):
                last = dict(txn_date=d1.isoformat(), post_date=(d2 or d1).isoformat(), description=desc, amount=amt,
                            sub_card=None, category_hint=None)
                txns.append(last)
                continue
        last = None
    if not txns:
        raise ParseError("I couldn't find any transaction lines in this PDF. Add the card and type its charges in by hand with \"Add an entry\".")
    for t in txns:
        # Payments are often printed as positive numbers; they are still money paid to the card.
        if re.match(r"(PAYMENT\b|PAYMENT FROM|PAIEMENT|ONLINE PAYMENT|AUTOPAY)", t["description"].upper()) and t["amount"] > 0:
            t["amount"] = -t["amount"]
        t["kind"] = classify(t["description"], t["amount"])
    # Lines that look like duplicates of the summary section are rare; a plain duplicate pair is kept (people do buy twice).
    start = start or min(date.fromisoformat(t["txn_date"]) for t in txns)
    if start > end:
        start = min(date.fromisoformat(t["txn_date"]) for t in txns)

    def money_after(label_pat):
        mm = re.search("(?:" + label_pat + r")[^\d$\n-]{0,60}(-?\$?\s?-?[\d,]*\d\.\d{2})", text, re.I)
        return _gen_amount(mm.group(1)) if mm else None
    prev = money_after(r"(?:previous|opening|last statement|prior)\s+(?:statement\s+|total\s+)?balance")
    if prev is None:       # BMO: "Previous total balance, Nov. 12, 2026   $1,402.18"
        pm = re.search(rf"(?:previous|opening|prior)\s+(?:statement\s+|total\s+)?balance,?\s*(?:as of\s+)?{_DATE}\s+(-?\$?\s?[\d,]*\d\.\d{{2}})", text, re.I)
        prev = _gen_amount(pm[1]) if pm else None
    new = next((v for v in (money_after(r"\bnew\s+balance"), money_after(r"(?:closing|ending|(?<!previous )statement)\s+balance|total\s+(?:new\s+)?balance|balance\s+(?:owing|due)")) if v is not None), None)
    if prev is not None:
        prev = abs(prev) if prev is not None else None
    minpay = money_after(r"minimum\s+payment(?:\s+due)?")
    dm = (re.search(rf"(?:payment due(?: date)?|due date|pay (?:this amount )?by|due by)[^\d\n]{{0,70}}({_DATE})", text, re.I)
          or re.search(rf"due date:?\s*-?\$?[\d,]+\.\d{{2}}\s+(?:by|on)\s+({_DATE})", text, re.I))
    due = _gen_date(dm[1], end.year) if dm else None
    if due and due < end:
        due = _gen_date(dm[1], end.year + 1) if not re.search(r"\d{4}", dm[1]) else due
    am = re.search(r"(?:[Xx*•\u2022]{2,}[\s-]*){1,4}(\d{4})\b", text[:6000])
    acct = am[1] if am else None
    lines = text.splitlines()
    first = next((i for i, ln in enumerate(lines) if GEN_TXN.match(ln) and not GEN_SKIP.search(ln)), len(lines))
    head = "\n".join(lines[:min(first, 40)])          # only the top of the statement, before any purchases
    issuer = "Other card"
    kind = next((k for k in ("Visa", "Mastercard", "Amex") if re.search(k, head, re.I)), "")
    for needle, name in BRANDS:
        if re.search(r"\b" + re.escape(needle) + r"\b", head, re.I):
            issuer = f"{name} {kind}".strip() if kind and name != kind else name
            break
    else:
        title = next((ln.strip() for ln in lines[:15] if ln.strip()), "")
        if 3 <= len(title) <= 40 and not re.search(r"\d", title) and re.search(r"[A-Za-z]{3}", title):
            issuer = title.title().replace("Mastercard", "Mastercard")
        elif kind:
            issuer = f"Other {kind}"

    charges = sum(t["amount"] for t in txns if t["amount"] > 0)
    credits = -sum(t["amount"] for t in txns if t["amount"] < 0)
    pays = -sum(t["amount"] for t in txns if t["kind"] == "payment")
    interest = sum(t["amount"] for t in txns if t["kind"] == "interest")
    checks = []
    if prev is not None and new is not None:
        checks.append(dict(name="Previous balance + the lines I read = new balance", expected=new, actual=prev + charges - credits))
    elif new is not None:
        checks.append(dict(name="I couldn't find the previous balance, so I could only compare the new balance", expected=new, actual=new))
    else:
        checks.append(dict(name="I couldn't find the statement's balances, so these lines are NOT verified", expected=1, actual=0))
    for c in checks:
        c["ok"] = c["expected"] == c["actual"]
    # A "Total  $debits  $credits" line (TD's online activity page prints one) checks every line on its own.
    tot = re.search(r"^\s*Total\s+(\$[\d,]+\.\d{2})\s+(\$[\d,]+\.\d{2})\s*$", text, re.I | re.M)
    totals_ok = False
    if tot:
        exp_ch, exp_cr = _gen_amount(tot[1]), _gen_amount(tot[2])
        totals_ok = (exp_ch, exp_cr) == (charges, credits)
        checks.append(dict(name="Every charge adds up to the statement's total debits", expected=exp_ch, actual=charges, ok=exp_ch == charges))
        checks.append(dict(name="Every credit adds up to the statement's total credits", expected=exp_cr, actual=credits, ok=exp_cr == credits))
    if prev is None and new is not None and totals_ok:
        prev = new - charges + credits         # the lines are verified, so the opening balance follows from them
        checks[0] = dict(name="Opening balance (worked out) + the lines I read = new balance", expected=new, actual=new, ok=True)
    elif prev is None and new is not None:
        checks[0]["ok"] = False
        checks[0]["expected"], checks[0]["actual"] = new, charges - credits
    return dict(issuer=issuer, account_last4=acct, period_start=start.isoformat(), period_end=end.isoformat(),
                statement_date=end.isoformat(), due_date=due.isoformat() if due else None, min_payment=minpay,
                previous_balance=prev if prev is not None else 0, payments=pays, purchases=charges, interest=interest,
                new_balance=new if new is not None else (prev or 0) + charges - credits, transactions=txns, checks=checks, generic=True)


PARSERS = {"scotia": parse_scotia, "simplii": parse_simplii, "atb": parse_atb,
           "cibc": lambda text: parse_simplii(text, issuer="CIBC Costco")}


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
    res = None
    if kind:
        try:
            res = PARSERS[kind](text)
        except ParseError:
            res = None          # the exact reader couldn't cope (a changed layout): try the general reader
    if res is None:
        res = parse_generic(text)
    res["all_ok"] = all(c["ok"] for c in res["checks"]) and len(res["transactions"]) > 0
    return res
