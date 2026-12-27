import glob
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
FIX = ROOT / "tests" / "fixtures"

from server import parsers  # noqa: E402


def test_scotia_sample_reconciles_and_handles_year_boundary():
    r = parsers.parse_text((FIX / "scotia_sample.txt").read_text())
    assert r["all_ok"], r["checks"]
    assert r["issuer"] == "Scotia" and r["account_last4"] == "1111"
    assert r["new_balance"] == 15000 and r["due_date"] == "2026-01-30"
    dates = [t["txn_date"] for t in r["transactions"]]
    assert dates == ["2025-12-12", "2025-12-20", "2026-01-02"]
    assert [t["kind"] for t in r["transactions"]] == ["purchase", "payment", "purchase"]
    assert r["transactions"][2]["description"].endswith("AMT 3.00 USD")


def test_simplii_sample_reconciles():
    r = parsers.parse_text((FIX / "simplii_sample.txt").read_text())
    assert r["all_ok"], r["checks"]
    assert r["issuer"] == "Simplii" and r["period_end"] == "2026-01-10" and r["period_start"] == "2025-12-11"
    assert [t["amount"] for t in r["transactions"]] == [-3000, 4500, 1500]
    assert r["transactions"][1]["description"] == "DAIRY QUEEN #1 AIRDRIE AB"


def test_a_wrong_total_is_caught():
    txt = (FIX / "scotia_sample.txt").read_text().replace("Purchases/charges            +      $150.00", "Purchases/charges            +      $151.00")
    r = parsers.parse_text(txt)
    assert not r["all_ok"]


def test_unknown_bank_is_rejected():
    with pytest.raises(parsers.ParseError):
        parsers.parse_text("Some Other Bank statement " * 40)


PDF_DIR = os.environ.get("TEST_PDF_DIR")


@pytest.mark.skipif(not PDF_DIR, reason="set TEST_PDF_DIR to a folder of real statements to run this")
def test_real_statements_all_reconcile():
    pdfs = glob.glob(os.path.join(PDF_DIR, "*.pdf"))
    assert pdfs
    for p in pdfs:
        r = parsers.parse_pdf(p)
        assert r["all_ok"], (p, [c for c in r["checks"] if not c["ok"]])


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_PASSWORD", "pw")
    for m in [m for m in sys.modules if m.startswith("server")]:
        del sys.modules[m]
    from fastapi.testclient import TestClient
    from server.main import app
    with TestClient(app) as c:
        yield c


def login(c, user="Kirk", password="pw", new="kirk-long-password"):
    r = c.post("/api/login", json={"username": user, "password": password})
    assert r.status_code == 200
    if r.json()["must_change"]:
        assert c.post("/api/password", json={"password": new}).status_code == 200


def test_requires_login(client):
    assert client.get("/api/dashboard").status_code == 401
    assert client.post("/api/login", json={"username": "Kirk", "password": "nope"}).status_code == 401
    login(client)
    assert client.get("/api/dashboard").status_code == 200


def parse_sample(c, name):
    from server import service, parsers as p
    from server import db
    with db.tx() as conn:
        return service.enrich_parsed(conn, p.parse_text((FIX / name).read_text()))


def test_commit_flow_rules_duplicates_and_paid(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    by = {t["description"].split()[0]: t for t in s["transactions"]}
    assert by["SAVE"]["item_id"] and by["NOTIFIARR.COM"]["item_id"]       # seeded rules matched
    assert by["PAYMENT"]["item_id"] is None
    r = client.post("/api/import/commit", json={"statement": s})
    assert r.status_code == 200
    assert client.post("/api/import/commit", json={"statement": s}).status_code == 409
    assert client.post("/api/import/commit", json={"statement": s, "replace": True}).status_code == 200
    m = client.get("/api/months/2026-01").json()
    assert m["cards"] == {"Scotia": 15000}          # the payment line is not spending
    d = client.get("/api/dashboard").json()
    assert d["cards"][0]["new_balance"] == 15000 and not d["cards"][0]["paid"]


def test_uncategorized_lines_block_saving(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    s["transactions"][0]["item_id"] = None
    assert client.post("/api/import/commit", json={"statement": s}).status_code == 400


def test_next_statement_marks_previous_paid(client):
    login(client)
    first = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": first})
    second = parse_sample(client, "scotia_sample.txt")
    second.update(period_start="2026-01-10", period_end="2026-02-09", month="2026-02", previous_balance=15000, payments=15000,
                  purchases=0, new_balance=0)
    second["transactions"] = [dict(txn_date="2026-01-25", post_date="2026-01-25", description="PAYMENT FROM - X", amount=-15000,
                                   kind="payment", sub_card=None, item_id=None)]
    assert client.post("/api/import/commit", json={"statement": second}).status_code == 200
    stm = client.get("/api/months/2026-01").json()["statements"][0]
    assert stm["paid"] == 1


def test_workbook_import_and_statement_replaces_sheet_rows(client, tmp_path):
    from make_replica_workbook import build
    login(client)
    wb = tmp_path / "w.xlsx"
    build(str(wb))
    # the replica has no cached values until recalculated, so formulas are evaluated by the importer
    prev = client.post("/api/import/workbook", files={"file": ("w.xlsx", wb.read_bytes())})
    assert prev.status_code == 200, prev.text
    assert len(prev.json()["report"]) == 2
    ok = client.post("/api/import/workbook?commit=true", files={"file": ("w.xlsx", wb.read_bytes())})
    assert ok.status_code == 200
    m = client.get("/api/months/2026-10").json()
    scotia_before = m["cards"]["Scotia"]
    assert scotia_before > 0
    debits = client.get("/api/bank-debits").json()
    assert {d["name"] for d in debits} >= {"Mortgage", "Gas", "Telus Mobility"}
    # a real statement for the same card + month removes the hand-typed Scotia rows
    s = parse_sample(client, "scotia_sample.txt")
    s["month"] = "2026-10"
    r = client.post("/api/import/commit", json={"statement": s})
    assert r.json()["replaced_spreadsheet_rows"] > 0
    assert client.get("/api/months/2026-10").json()["cards"]["Scotia"] == 15000


def test_one_off_setting_controls_the_average(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    from server import db
    with db.tx() as c:
        vet = c.execute("SELECT id FROM items WHERE name='Vet'").fetchone()[0]
    s["transactions"][0]["item_id"] = vet          # a Needs item
    client.post("/api/import/commit", json={"statement": s})
    e = client.get("/api/dashboard").json()["emergency"]
    assert e["monthly_base"] == 10000 and e["fund_target"] == 60000      # default: count everything, 6 months
    tid = client.get("/api/transactions?month=2026-01").json()[0]["id"]
    client.patch(f"/api/transactions/{tid}", json={"one_off": True})
    assert client.get("/api/dashboard").json()["emergency"]["fund_target"] == 60000   # still counted by default
    client.put("/api/settings", json={"exclude_one_offs": "1"})
    assert client.get("/api/dashboard").json()["emergency"]["monthly_base"] == 0


def test_insurance_is_added_as_a_full_year_with_the_increase(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    from server import db
    with db.tx() as c:
        ins = c.execute("SELECT id FROM items WHERE name='House Insurance'").fetchone()[0]
    s["transactions"][0]["item_id"] = ins           # the $100.00 line
    client.post("/api/import/commit", json={"statement": s})
    e = client.get("/api/dashboard").json()["emergency"]
    # insurance is not averaged into needs; the last payment plus 10% is added once: 100.00 x 1.10 = 110.00
    assert (e["monthly_base"], e["insurance_total"], e["fund_target"]) == (0, 11000, 11000)
    client.put("/api/settings", json={"insurance_bump": "0"})
    assert client.get("/api/dashboard").json()["emergency"]["fund_target"] == 10000


def test_unused_is_income_minus_spending(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")                  # $100 groceries + $50 subscription, month 2026-01
    client.post("/api/import/commit", json={"statement": s})
    assert client.get("/api/months/2026-01").json()["figures"]["unused"] is None   # no income entered yet
    assert client.put("/api/months/2026-01/income", json={"Kirk": 100000, "Steph": 50000}).status_code == 200
    f = client.get("/api/months/2026-01").json()["figures"]
    assert (f["income"], f["needs"], f["wants"], f["unused"]) == (150000, 10000, 5000, 135000)
    e = client.get("/api/dashboard").json()["emergency"]
    assert e["unused_avg"] == 135000


def test_workbook_months_keep_the_sheets_own_figures(client, tmp_path):
    import openpyxl
    login(client)
    wb = openpyxl.Workbook(); wb.active.title = "Summary"
    ws = wb.create_sheet("March 2026")
    ws["A1"], ws["A2"], ws["B2"], ws["C2"], ws["A3"], ws["C3"] = "Groceries", "Save-on", "Scotia", 100, "Groceries Total", "=SUM(C2:C2)"
    for r, (k, v) in enumerate([("Kirk", 5000), ("Steph", 2000), ("Income Total", 7000), ("Needs", 4000), ("Wants", 1000), ("Savings", 500), ("Unused", 1500)], start=4):
        ws.cell(r, 5, k); ws.cell(r, 6, v)
    path = tmp_path / "s.xlsx"; wb.save(path)
    assert client.post("/api/import/workbook?commit=true", files={"file": ("s.xlsx", path.read_bytes())}).status_code == 200
    f = client.get("/api/months/2026-03").json()["figures"]
    assert f["legacy"] and (f["income"], f["needs"], f["unused"]) == (700000, 400000, 150000)
    # once a real statement lands in that month, the app works it out from the lines instead
    s = parse_sample(client, "scotia_sample.txt"); s["month"] = "2026-03"
    client.post("/api/import/commit", json={"statement": s})
    assert client.get("/api/months/2026-03").json()["figures"]["legacy"] is False


REAL_WB = os.environ.get("TEST_WORKBOOK")


@pytest.mark.skipif(not REAL_WB, reason="set TEST_WORKBOOK to your monthly workbook to run this")
def test_real_workbook_matches_its_summary_tab(client):
    login(client)
    data = open(REAL_WB, "rb").read()
    assert client.post("/api/import/workbook?commit=true", files={"file": ("w.xlsx", data)}).status_code == 200
    e = client.get("/api/dashboard").json()["emergency"]
    import openpyxl
    sv = openpyxl.load_workbook(REAL_WB, data_only=True)["Summary"]
    assert abs(e["monthly_base"] - round(sv["P2"].value * 100)) <= 1       # average needs
    assert abs(e["unused_avg"] - round(sv["P5"].value * 100)) <= 1         # average unused


def test_alberta_motor_is_never_guessed(client):
    login(client)
    from server import db, service
    with db.tx() as c:
        assert service.suggest_item(service.load_rules(c), "ALBERTA MOTOR ASSOC EDMONTON AB", 372100) is None


def test_sheet_import_splits_the_two_ama_policies(client, tmp_path):
    import openpyxl
    login(client)
    wb = openpyxl.Workbook(); wb.active.title = "Summary"
    for name, amt in (("September 2026", 2997), ("October 2026", 3721)):
        ws = wb.create_sheet(name)
        for i, row in enumerate([("Miscellenious", None, None), ("AMA house Insurance", "Scotia", amt), ("Miscellenious Total", None, f"=SUM(C2:C2)")], 1):
            for j, v in enumerate(row, 1):
                if v is not None:
                    ws.cell(i, j, v)
    path = tmp_path / "ama.xlsx"; wb.save(path)
    r = client.post("/api/import/workbook?commit=true", files={"file": ("ama.xlsx", path.read_bytes())})
    assert r.status_code == 200, r.text
    sep = client.get("/api/months/2026-09").json()
    octo = client.get("/api/months/2026-10").json()
    names = lambda m: {i["name"]: i["total"] for sec in m["sections"] for i in sec["items"]}
    assert names(sep) == {"Car Insurance": 299700} and names(octo) == {"House Insurance": 372100}


def test_emergency_fund_balance_is_compared_with_the_target(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    from server import db
    with db.tx() as c:
        s["transactions"][0]["item_id"] = c.execute("SELECT id FROM items WHERE name='Vet'").fetchone()[0]
    client.post("/api/import/commit", json={"statement": s})
    assert client.get("/api/dashboard").json()["fund"]["balance"] is None
    client.put("/api/settings", json={"fund_balance": "30000"})            # $300.00 against a $600.00 target
    f = client.get("/api/dashboard").json()["fund"]
    assert (f["balance"], f["pct"], f["gap"], f["months_covered"]) == (30000, 50.0, 30000, 3.0) and f["balance_date"]


def legacy_accounts():
    """A sheet that started before accounts were editable has these four."""
    from server import db
    with db.tx() as c:
        for i, (k, n, f) in enumerate([("kirk_savings", "My savings", 400000), ("kirk_chequing", "Personal chequing", 100000),
                                       ("joint", "Joint chequing", 100000), ("steph_savings", "Steph's savings", 0)]):
            c.execute("INSERT OR REPLACE INTO accounts(key,name,float,active,sort) VALUES(?,?,?,1,?)", (k, n, f, i))


def test_move_this_month_splits_joint_and_personal(client):
    login(client)
    legacy_accounts()
    client.post("/api/bank-debits", json={"name": "Mortgage", "amount": 130000, "account": "Joint"})
    client.post("/api/bank-debits", json={"name": "Solar Loan", "amount": 24762, "account": "Bank Account"})
    s = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": s})
    client.put("/api/settings", json={"fund_balance": "0", "fund_months": "10"})
    m = client.get("/api/dashboard").json()["moves"]
    assert (m["joint_debits"], m["personal"]) == (130000, 24762)
    assert m["joint"] == m["joint_cards"] + 130000
    assert m["fund_months"] == 10 and m["fund_monthly"] * 10 >= m["fund_gap"] > 0


def test_colour_palette_is_saved(client):
    login(client)
    assert client.put("/api/settings", json={"theme": "plum", "mode": "dark"}).json()["theme"] == "plum"
    assert client.get("/api/settings").json()["mode"] == "dark"
    assert client.put("/api/settings", json={"theme": "hotpink"}).status_code == 400


def test_income_can_be_split_into_pay_and_dividends(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": s})
    client.put("/api/months/2026-01/income", json={"Kirk": 100000, "Steph": 50000, "Dividends": 2500, "Other": 1000})
    d = client.get("/api/months/2026-01").json()
    assert d["incomes"] == {"Kirk": 100000, "Steph": 50000, "Dividends": 2500, "Other": 1000}
    assert d["figures"]["income"] == 153500


def test_refunds_and_reimbursements_count_as_income(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": s})
    client.put("/api/months/2026-01/income", json={"Kirk": 100000, "Refunds": 45000})
    d = client.get("/api/months/2026-01").json()
    assert d["incomes"] == {"Kirk": 100000, "Refunds": 45000}
    assert d["figures"]["income"] == 145000
    client.put("/api/months/2026-01/income", json={"Refunds": None})
    assert "Refunds" not in client.get("/api/months/2026-01").json()["incomes"]


def test_emergency_savings_is_the_total_of_three_accounts(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": s})
    client.put("/api/settings", json={"fund_atb": "400000", "fund_scotia": "600000", "fund_ws": "2500000"})
    f = client.get("/api/dashboard").json()["fund"]
    assert f["balance"] == 3500000 and [a["amount"] for a in f["accounts"]] == [400000, 600000, 2500000]
    client.put("/api/settings", json={"fund_atb": ""})
    assert client.get("/api/dashboard").json()["fund"]["balance"] == 3100000


def test_backup_and_restore_round_trip(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": s})
    client.put("/api/settings", json={"fund_atb": "123400"})
    backup = client.get("/api/backup").content
    assert client.get("/api/export.csv").text.startswith("Month,Date,Card")
    client.put("/api/settings", json={"fund_atb": "5"})
    assert client.post("/api/restore", files={"file": ("x.db", b"not a database")}).status_code == 400
    assert client.post("/api/restore", files={"file": ("b.db", backup)}).status_code == 200
    assert client.get("/api/settings").json()["fund_atb"] == "123400"
    assert len(client.get("/api/months").json()) >= 1


def test_common_merchants_sort_themselves(client):
    login(client)
    from server import db, service, merchants
    with db.tx() as c:
        rules = service.load_rules(c)
        def where(desc):
            iid = service.suggest_item(rules, desc, 1000) or merchants.guess(c, desc)
            r = c.execute("SELECT s.name, i.name FROM items i JOIN sections s ON s.id=i.section_id WHERE i.id=?", (iid,)).fetchone() if iid else None
            return tuple(r) if r else None
        assert where("DOORDASH*TACO TIME 8003") == ("Restaurant", "Take-Out")
        assert where("STARBUCKS #12345") == ("Restaurant", "Take-Out")
        assert where("DAZN CANADA") == ("Subscription", "DAZN")
        assert where("BOW VALLEY VET CLINIC") == ("Cats", "Vet")
        assert where("TICKETMASTER CANADA") == ("Miscellaneous", "Tickets")
        assert where("LONDON DRUGS #29") == ("Groceries", "London Drugs")
        assert where("SHOPPERS DRUG MART #1") == ("Groceries", "Shoppers")   # the longer, older rule still wins
        assert where("ESPRESSO HOUSE") is None and where("CORONATION PARK") is None
        assert where("WAWANESA INSURANCE WINNIPEG") == ("Insurance", "Other Insurance")
        assert where("TD INSURANCE MELOCHE") == ("Insurance", "Other Insurance")
        assert where("AIRDRIE MEDICAL CLINIC") == ("Health", "Medical")
        assert where("SOUTH HEALTH CAMPUS HOSPITAL") == ("Health", "Medical")
        assert where("REXALL #7123") == ("Health", "Pharmacy")
        buckets = dict(c.execute("SELECT name, bucket FROM sections WHERE name IN ('Insurance','Health')").fetchall())
        assert buckets == {"Insurance": "needs", "Health": "needs"}


def test_insurance_moves_from_wants_to_needs_once(client):
    login(client)
    from server import db
    with db.tx() as c:
        c.execute("UPDATE sections SET bucket='wants' WHERE name='Insurance'")
        c.execute("DELETE FROM settings WHERE key='insurance_needs'")
    db.init()
    with db.tx() as c:
        assert c.execute("SELECT bucket FROM sections WHERE name='Insurance'").fetchone()[0] == "needs"
        c.execute("UPDATE sections SET bucket='wants' WHERE name='Insurance'")      # a later choice in Setup is kept
    db.init()
    with db.tx() as c:
        assert c.execute("SELECT bucket FROM sections WHERE name='Insurance'").fetchone()[0] == "wants"


def test_review_marks_guesses(client):
    login(client)
    from server import db, service
    parsed = {"issuer": "Scotia", "period_end": "2026-12-09", "transactions": [
        {"kind": "purchase", "description": "DOORDASH*BURGER BARN", "amount": 2500},
        {"kind": "purchase", "description": "WHITE ROCK GRILL 123", "amount": 4000},
        {"kind": "purchase", "description": "ZZ UNKNOWN SHOP", "amount": 900}]}
    with db.tx() as c:
        out = service.enrich_parsed(c, parsed)["transactions"]
    assert [(t["item_id"] is not None, t["guess"]) for t in out] == [(True, 0), (True, 1), (False, 0)]


def test_hand_entered_savings_count_in_the_month(client):
    login(client)
    s = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": s})
    sav = [i for i in client.get("/api/lookups").json()["items"] if i["name"] == "Kirk"][0]["id"]
    assert client.post("/api/transactions", json={"month": "2026-01", "item_id": sav, "amount": 50000, "description": "Savings transfer"}).status_code == 200
    f = client.get("/api/months/2026-01").json()
    assert f["buckets"]["savings"] == 50000
    tid = [t for t in client.get("/api/transactions?month=2026-01").json() if t["source"] == "manual"][0]["id"]
    assert client.delete(f"/api/transactions/{tid}").status_code == 200
    assert client.get("/api/months/2026-01").json()["buckets"]["savings"] == 0


def test_two_users_have_separate_data_and_first_login_flow(client):
    r = client.post("/api/login", json={"username": "Angela", "password": "pw"})
    assert r.json()["must_change"] is True
    assert client.get("/api/dashboard").status_code == 403            # must choose a password first
    assert client.post("/api/password", json={"password": "short"}).status_code == 400
    assert client.post("/api/password", json={"password": "angela-secret-1"}).status_code == 200
    assert client.get("/api/dashboard").status_code == 200
    assert client.put("/api/months/2026-11/income", json={"Kirk": 100000}).status_code == 200
    client.post("/api/logout")
    login(client)                                                       # Kirk: his own sheet, no income
    assert not client.get("/api/months/2026-11/overview").json()["figures"]["income"]
    assert client.get("/api/users").status_code == 200
    client.post("/api/logout")
    login(client, "Angela", "angela-secret-1")
    assert client.get("/api/users").status_code == 403
    assert client.get("/api/months/2026-11/overview").json()["figures"]["income"] == 100000


def test_balances_moves_paid_and_cards(client):
    login(client)
    legacy_accounts()
    assert client.put("/api/months/2026-11/balances", json={"joint": 50000, "kirk_chequing": 500000}).status_code == 200
    did = client.post("/api/bank-debits", json={"name": "Solar Loan", "amount": 30000, "account": "Personal"}).json()["id"]
    o = client.get("/api/months/2026-11/overview").json()
    acc = {a["key"]: a for a in o["accounts"]}
    assert acc["kirk_chequing"]["outflow"] == 30000 and acc["kirk_chequing"]["move_in"] == 0
    assert acc["joint"]["move_in"] == 100000 - 50000 and o["missing_balances"]
    assert not o["paid"]["complete"]
    client.put(f"/api/months/2026-11/debits/{did}", json={"paid": True})
    assert client.get("/api/months/2026-11/overview").json()["paid"]["complete"]
    cid = client.post("/api/cards", json={"name": "CIBC Costco"}).json()["id"]
    assert client.delete(f"/api/cards/{cid}").status_code == 200
    assert client.put("/api/months/2026-11/income", json={"ET:Angela": 5000}).status_code == 200
    assert client.get("/api/months/2026-11/overview").json()["figures"]["income"] == 5000


def test_bank_debit_paid_from_any_of_four_accounts(client):
    login(client)
    legacy_accounts()
    did = client.post("/api/bank-debits", json={"name": "HELOC", "amount": 50000, "account": "kirk_savings"}).json()["id"]
    assert client.post("/api/bank-debits", json={"name": "X", "amount": 1, "account": "nope"}).status_code == 400
    o = client.get("/api/months/2026-11/overview").json()
    acc = {a["key"]: a for a in o["accounts"]}
    assert acc["kirk_savings"]["outflow"] == 50000 and acc["joint"]["outflow"] == 0
    assert client.put(f"/api/bank-debits/{did}", json={"name": "HELOC", "amount": 50000, "account": "steph_savings"}).status_code == 200
    assert client.get("/api/bank-debits").json()[0]["account"] == "steph_savings"


def test_change_paid_from_on_the_month_list(client):
    login(client)
    legacy_accounts()
    did = client.post("/api/bank-debits", json={"name": "Mortgage", "amount": 130000, "account": "Joint"}).json()["id"]
    assert client.patch(f"/api/bank-debits/{did}/account", json={"account": "kirk_savings"}).status_code == 200
    d = [x for x in client.get("/api/months/2026-11/overview").json()["debits"] if x["id"] == did][0]
    assert d["account_key"] == "kirk_savings"


def test_search_across_months(client):
    login(client)
    from server import service
    s = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": s})
    assert client.get("/api/search?q=a").json()["count"] == 0          # too short
    first = s["transactions"][0]["description"].split()[0]
    r = client.get("/api/search", params={"q": first}).json()
    assert r["count"] >= 1 and r["months"] and r["rows"][0]["month"]
    assert client.get("/api/search?q=zzzznotfound").json()["count"] == 0


def test_atb_sample_reconciles_with_two_cardholders():
    r = parsers.parse_text((FIX / "atb_sample.txt").read_text())
    assert r["issuer"] == "ATB Mastercard" and r["all_ok"]
    assert r["period_start"] == "2026-11-19" and r["period_end"] == "2026-12-16"
    assert r["new_balance"] == 37452 and r["payments"] == 243993
    assert {t["sub_card"] for t in r["transactions"] if t["amount"] > 0} == {"1111", "2222"}
    assert any(t["description"] == "PETRO-CANADA 39026 ROCKY VIEW AB" for t in r["transactions"])


def test_cibc_costco_sample_reconciles_with_two_cards():
    r = parsers.parse_text((FIX / "cibc_sample.txt").read_text())
    assert r["issuer"] == "CIBC Costco" and r["all_ok"], r["checks"]
    assert r["period_start"] == "2026-04-21" and r["period_end"] == "2026-05-20"
    assert r["new_balance"] == 102523 and r["due_date"] == "2026-06-10"
    assert {t["sub_card"] for t in r["transactions"] if t["amount"] > 0} == {"1111", "2222"}


def test_general_reader_handles_other_banks_and_checks_totals():
    a = parsers.parse_text((FIX / "other_bank_a.txt").read_text())
    assert a.get("generic") and a["all_ok"], a["checks"]
    assert a["issuer"] == "Northern Credit Union Visa" and a["account_last4"] == "9876"
    assert a["period_end"] == "2026-11-11" and a["due_date"] == "2026-12-07"
    assert [t["amount"] for t in a["transactions"]] == [645, 8210, -120000, 30185, -4500, 2500]
    assert [t["kind"] for t in a["transactions"]][2:5] == ["payment", "purchase", "refund"]
    b = parsers.parse_text((FIX / "other_bank_b.txt").read_text())
    assert b["all_ok"] and b["transactions"][1]["amount"] == -50000       # a positive "PAYMENT" is still money paid in
    assert b["transactions"][3]["amount"] == -3000                          # (30.00) is a credit
    assert b["issuer"] == "Prairie Bank Mastercard"


def test_general_reader_flags_a_wrong_balance_and_missing_balances():
    txt = (FIX / "other_bank_a.txt").read_text().replace("$370.40", "$371.40")
    assert not parsers.parse_text(txt)["all_ok"]
    no_bal = "\n".join(ln for ln in (FIX / "other_bank_a.txt").read_text().splitlines() if "balance" not in ln.lower())
    r = parsers.parse_text(no_bal)
    assert not r["all_ok"] and "NOT verified" in r["checks"][0]["name"]


def test_atb_card_is_named_atb_mastercard(client):
    login(client)
    r = client.get("/api/lookups")
    names = [k["name"] for k in r.json()["cards"]]
    assert "ATB Mastercard" in names and "ATB" not in names


def test_accounts_can_be_added_renamed_and_hidden(client):
    login(client)
    legacy_accounts()
    key = client.post("/api/accounts", json={"name": "Rainy day", "float": 25000}).json()["key"]
    assert client.post("/api/accounts", json={"name": "rainy DAY"}).status_code == 400          # same name twice
    assert client.patch(f"/api/accounts/{key}", json={"name": "Rainy day fund", "float": 30000}).status_code == 200
    assert client.put("/api/months/2026-11/balances", json={key: 100000}).status_code == 200
    did = client.post("/api/bank-debits", json={"name": "Loan", "amount": 20000, "account": key}).json()["id"]
    acc = {a["key"]: a for a in client.get("/api/months/2026-11/overview").json()["accounts"]}
    assert acc[key]["name"] == "Rainy day fund" and acc[key]["float"] == 30000 and acc[key]["outflow"] == 20000
    assert acc[key]["move_in"] == 0
    # hiding keeps history, and moves its bank debits to the account the cards come out of
    assert client.delete(f"/api/accounts/{key}").json()["moved_to"] == "joint"
    assert key not in [a["key"] for a in client.get("/api/accounts").json()]
    assert [d for d in client.get("/api/bank-debits").json() if d["id"] == did][0]["account"] == "joint"
    from server import db
    with db.tx() as c:
        assert c.execute("SELECT amount FROM balances WHERE account=?", (key,)).fetchone()[0] == 100000
    # the cards' account can't be left without a home, and the last account can't be removed
    assert client.delete("/api/accounts/joint").json()["moved_to"] != "joint"
    for a in client.get("/api/accounts").json()[1:]:
        client.delete(f"/api/accounts/{a['key']}")
    assert client.delete(f"/api/accounts/{client.get('/api/accounts').json()[0]['key']}").status_code == 400


def test_etransfer_people_list_add_rename_remove(client):
    login(client)
    assert client.post("/api/etransfer-people", json={"name": "Dad"}).status_code == 200
    assert client.post("/api/etransfer-people", json={"name": "dad"}).status_code == 400
    client.put("/api/months/2026-11/income", json={"ET:Dad": 7000})
    assert client.request("PATCH", "/api/etransfer-people", json={"name": "Dad", "new_name": "Father"}).json()["people"][-1] == "Father"
    assert client.get("/api/months/2026-11").json()["incomes"]["ET:Father"] == 7000
    people = client.request("DELETE", "/api/etransfer-people", json={"name": "Father"}).json()["people"]
    assert "Father" not in people
    assert client.get("/api/months/2026-11/overview").json()["figures"]["income"] == 7000   # amounts already entered stay


def test_linked_login_sees_the_owners_books_and_can_be_view_only(client):
    login(client)
    assert client.post("/api/users", json={"username": "Dave", "password": "temp-pass-1", "share_with": "Angela", "can_edit": False}).status_code == 200
    assert client.post("/api/users", json={"username": "Eve", "password": "temp-pass-2", "share_with": "Dave"}).status_code == 400   # no chains
    client.post("/api/logout")
    client.post("/api/login", json={"username": "Angela", "password": "pw"}); client.post("/api/password", json={"password": "angela-secret-1"})
    client.put("/api/months/2026-11/income", json={"Kirk": 123400})
    client.post("/api/logout")
    client.post("/api/login", json={"username": "Dave", "password": "temp-pass-1"}); client.post("/api/password", json={"password": "dave-secret-12"})
    me = client.get("/api/me").json()
    assert me["books"] == "Angela" and me["can_edit"] is False
    assert client.get("/api/months/2026-11/overview").json()["figures"]["income"] == 123400    # Angela's numbers
    assert client.put("/api/months/2026-11/income", json={"Kirk": 1}).status_code == 403        # view only
    assert client.get("/api/users").status_code == 403
    client.post("/api/logout")
    login(client, password="kirk-long-password")                                                # Kirk still sees only his own
    assert not client.get("/api/months/2026-11/overview").json()["figures"]["income"]
    assert client.put("/api/users/Dave/share", json={"share_with": "Angela", "can_edit": True}).status_code == 200
    assert client.request("DELETE", "/api/users/Angela").status_code == 400                     # someone is linked to her
    client.post("/api/logout")
    client.post("/api/login", json={"username": "Dave", "password": "dave-secret-12"})
    assert client.put("/api/months/2026-11/income", json={"Kirk": 555500}).status_code == 200   # can change now
    assert client.get("/api/months/2026-11/overview").json()["figures"]["income"] == 555500


def test_glance_averages(client):
    login(client)
    assert client.get("/api/dashboard").json()["glance"]["income"] is None
    s = parse_sample(client, "scotia_sample.txt")
    client.post("/api/import/commit", json={"statement": s})
    m = s["period_end"][:7]
    client.put(f"/api/months/{m}/income", json={"Kirk": 500000})
    g = client.get("/api/dashboard").json()["glance"]
    f = client.get(f"/api/months/{m}/overview").json()["figures"]
    assert g["months"] == 1 and g["income"] == 500000 and g["spending"] == f["needs"] + f["wants"]
    assert g["left"] == f["unused"] and g["savings"] == f["savings"]


def test_edit_and_delete_everywhere(client):
    login(client)
    lk = client.get("/api/lookups").json()
    sec = lk["sections"][0]["id"]
    client.post("/api/sections", json={"name": "Hobbies", "bucket": "wants"})
    hid = [s for s in client.get("/api/lookups").json()["sections"] if s["name"] == "Hobbies"][0]["id"]
    assert client.patch(f"/api/sections/{hid}", json={"name": "Fun", "bucket": "wants"}).status_code == 200
    iid = client.post("/api/items", json={"section_id": hid, "name": "Kites"}).json()["id"]
    assert client.delete(f"/api/sections/{hid}").status_code == 400            # still has a category
    assert client.patch(f"/api/items/{iid}", json={"section_id": hid, "name": "Kite flying"}).status_code == 200
    tid = None
    assert client.post("/api/transactions", json={"month": "2026-11", "item_id": iid, "amount": 1500, "description": "Kite"}).status_code == 200
    tid = [t for t in client.get("/api/transactions?month=2026-11").json() if t["source"] == "manual"][0]["id"]
    assert client.patch(f"/api/transactions/{tid}", json={"amount": 2500, "description": "Big kite"}).status_code == 200
    t = [t for t in client.get("/api/transactions?month=2026-11").json() if t["id"] == tid][0]
    assert (t["amount"], t["description"]) == (2500, "Big kite")
    assert client.delete(f"/api/items/{iid}").status_code == 400                # has a charge
    client.delete(f"/api/transactions/{tid}")
    assert client.delete(f"/api/items/{iid}").status_code == 200 and client.delete(f"/api/sections/{hid}").status_code == 200
    client.post("/api/rules", json={"pattern": "KITE SHOP", "item_id": lk["items"][0]["id"]})
    rid = [r for r in client.get("/api/rules").json() if r["pattern"] == "KITE SHOP"][0]["id"]
    assert client.put(f"/api/rules/{rid}", json={"pattern": "kite store", "item_id": lk["items"][1]["id"]}).status_code == 200
    r = [r for r in client.get("/api/rules").json() if r["id"] == rid][0]
    assert r["pattern"] == "KITE STORE" and r["item_id"] == lk["items"][1]["id"]
    cid = client.post("/api/cards", json={"name": "Tangerine"}).json()["id"]
    assert client.patch(f"/api/cards/{cid}", json={"name": "Tangerine Mastercard"}).status_code == 200
    assert "Tangerine Mastercard" in [k["name"] for k in client.get("/api/lookups").json()["cards"]]


def test_new_people_start_clean(client, tmp_path):
    login(client)
    from server import db as dbm
    p = str(tmp_path / "newperson.db")
    dbm.init(p, generic=True)
    with dbm.tx(p) as c:
        names = [r[0] for r in c.execute("SELECT name FROM cards")]
        st = dbm.settings(c)
        items = [r[0] for r in c.execute("SELECT name FROM items")]
    assert names == ["Bank Account"] and st["etransfer_people"] == "[]"
    assert st["pay_label_1"] == "Your pay" and "Kirk" not in items and "Angela" not in items and "Solar Loan" not in items
    # an old, unused sheet that still has the first person's setup is cleaned once
    q = str(tmp_path / "old.db")
    dbm.init(q)
    with dbm.tx(q) as c:
        assert "Scotia" in [r[0] for r in c.execute("SELECT name FROM cards")]
    dbm.init(q, generic=True)
    with dbm.tx(q) as c:
        assert [r[0] for r in c.execute("SELECT name FROM cards")] == ["Bank Account"]
    # but one with data in it is left alone
    r = str(tmp_path / "used.db")
    dbm.init(r)
    with dbm.tx(r) as c:
        c.execute("INSERT INTO incomes(month,name,amount) VALUES('2026-11','Kirk',100)")
    dbm.init(r, generic=True)
    with dbm.tx(r) as c:
        assert "Scotia" in [x[0] for x in c.execute("SELECT name FROM cards")]


def test_paid_from_account_totals(client):
    login(client)
    key = client.post("/api/accounts", json={"name": "Rainy day", "float": 0}).json()["key"]
    item = client.get("/api/lookups").json()["items"][0]["id"]
    r = client.post("/api/transactions", json={"month": "2026-01", "item_id": item, "amount": 12345, "description": "x", "paid_from": key})
    assert r.status_code == 200
    o = client.get("/api/months/2026-01/overview").json()
    assert o["by_account"][0]["total"] == 12345 and o["by_account"][0]["name"] == "Rainy day"
    assert client.post("/api/transactions", json={"month": "2026-01", "item_id": item, "amount": 5, "paid_from": "nope"}).status_code == 400


def test_bank_debit_amount_can_change_for_one_month(client):
    login(client)
    d = client.get("/api/bank-debits").json()
    if not d:
        return
    did, usual = d[0]["id"], d[0]["amount"]
    assert client.put(f"/api/months/2026-01/debits/{did}/amount", json={"amount": usual + 500}).status_code == 200
    row = [x for x in client.get("/api/months/2026-01/overview").json()["debits"] if x["id"] == did][0]
    assert row["amount"] == usual + 500 and row["base_amount"] == usual and row["changed"]
    other = [x for x in client.get("/api/months/2026-02/overview").json()["debits"] if x["id"] == did][0]
    assert other["amount"] == usual
    client.put(f"/api/months/2026-01/debits/{did}/amount", json={"amount": None})
    assert not [x for x in client.get("/api/months/2026-01/overview").json()["debits"] if x["id"] == did][0]["changed"]


def test_hand_entry_looks_like_a_debit(client):
    login(client)
    key = client.post("/api/accounts", json={"name": "Rainy day", "float": 0}).json()["key"]
    item = client.get("/api/lookups").json()["items"][0]
    assert client.post("/api/transactions", json={"month": "2026-01", "item_id": item["id"], "amount": 3000, "paid_from": key, "freq": "biweekly", "day": 15}).status_code == 200
    assert client.post("/api/transactions", json={"month": "2026-01", "item_id": item["id"], "amount": 3000, "freq": "daily"}).status_code == 400
    e = client.get("/api/months/2026-01/overview").json()["by_account_entries"][0]
    assert e["item"] == item["name"] and e["freq"] == "biweekly" and e["day"] == 15 and not e["paid"]
    assert client.patch(f"/api/transactions/{e['id']}", json={"paid": True}).status_code == 200
    assert client.get("/api/months/2026-01/overview").json()["by_account_entries"][0]["paid"]


def test_repeating_entries_carry_forward_and_delete_from_then_on(client):
    login(client)
    key = client.post("/api/accounts", json={"name": "Rainy day", "float": 0}).json()["key"]
    item = client.get("/api/lookups").json()["items"][0]["id"]
    post = lambda **k: client.post("/api/transactions", json=dict({"month": "2026-01", "item_id": item, "amount": 4000, "paid_from": key}, **k))
    assert post(freq="monthly", description="rep").status_code == 200
    assert post(freq="once", description="single").status_code == 200
    ent = lambda m: client.get(f"/api/months/{m}/overview").json()["by_account_entries"]
    assert [e["description"] for e in ent("2026-03")] == ["rep"]          # repeats, the one-off does not
    assert len(ent("2026-02")) == 1
    mid = [t for t in client.get("/api/transactions?month=2026-03").json() if t["description"] == "rep"][0]["id"]
    assert client.delete(f"/api/transactions/{mid}").status_code == 200
    assert len(ent("2026-02")) == 1 and ent("2026-03") == [] and ent("2026-05") == []


def test_biweekly_entry_has_a_line_for_every_pay_date(client):
    login(client)
    key = client.post("/api/accounts", json={"name": "Rainy day", "float": 0}).json()["key"]
    item = client.get("/api/lookups").json()["items"][0]["id"]
    r = client.post("/api/transactions", json={"month": "2026-01", "item_id": item, "amount": 66100, "paid_from": key, "freq": "biweekly", "start": "2026-01-02"})
    assert r.status_code == 200
    dates = lambda m: [e["date"] for e in client.get(f"/api/months/{m}/overview").json()["by_account_entries"]]
    assert dates("2026-01") == ["2026-01-02", "2026-01-16", "2026-01-30"]       # three Fridays
    assert dates("2026-02") == ["2026-02-13", "2026-02-27"]                       # only two
    assert dates("2026-03") == ["2026-03-13", "2026-03-27"]
    sec = [t for t in client.get("/api/transactions?month=2026-01").json() if t["txn_date"] == "2026-01-16"][0]["id"]
    assert client.delete(f"/api/transactions/{sec}").status_code == 200
    assert dates("2026-01") == ["2026-01-02"] and dates("2026-02") == [] and dates("2026-06") == []
    # monthly with a date lands on that day; semi-monthly gives two
    client.post("/api/transactions", json={"month": "2026-04", "item_id": item, "amount": 1000, "paid_from": key, "freq": "semimonthly", "start": "2026-04-01"})
    assert dates("2026-05") == ["2026-05-01", "2026-05-16"]


def test_repeating_entries_fill_a_later_month_that_already_has_data(client):
    login(client)
    key = client.post("/api/accounts", json={"name": "Rainy day", "float": 0}).json()["key"]
    item = client.get("/api/lookups").json()["items"][0]["id"]
    from server import service
    now = service.current_month()
    nxt = service._add_months(now, 1)
    client.post("/api/transactions", json={"month": now, "item_id": item, "amount": 66100, "paid_from": key, "freq": "biweekly", "start": now + "-01"})
    rec = lambda m: [t for t in client.get(f"/api/transactions?month={m}").json() if t["freq"] == "biweekly"]
    assert rec(nxt) == []                                     # nothing in next month yet, so it isn't filled ahead of time
    client.post("/api/transactions", json={"month": nxt, "item_id": item, "amount": 500, "paid_from": key})
    assert len(rec(nxt)) >= 2                                 # next month now has data, so the mortgage shows up there right away
    assert rec(service._add_months(now, 2)) == []


def test_edit_paid_from(client):
    login(client)
    key = client.post("/api/accounts", json={"name": "Rainy day", "float": 0}).json()["key"]
    item = client.get("/api/lookups").json()["items"][0]["id"]
    client.post("/api/transactions", json={"month": "2026-01", "item_id": item, "amount": 500})
    t = [x for x in client.get("/api/transactions?month=2026-01").json() if x["source"] == "manual"][0]
    assert client.patch(f"/api/transactions/{t['id']}", json={"pay": "a:" + key}).status_code == 200
    t = [x for x in client.get("/api/transactions?month=2026-01").json() if x["id"] == t["id"]][0]
    assert t["paid_from"] == key and t["card_id"] is None and t["acct"] == "Rainy day"
    assert client.patch(f"/api/transactions/{t['id']}", json={"pay": "a:nope"}).status_code == 400
    assert client.patch(f"/api/transactions/{t['id']}", json={"pay": ""}).status_code == 200


def test_edit_repeating_entry_from_this_month_on(client):
    login(client)
    key = client.post("/api/accounts", json={"name": "Rainy day", "float": 0}).json()["key"]
    item = client.get("/api/lookups").json()["items"][0]["id"]
    client.post("/api/transactions", json={"month": "2026-01", "item_id": item, "amount": 10000, "paid_from": key, "freq": "monthly", "start": "2026-01-05"})
    ents = lambda m: client.get(f"/api/months/{m}/overview").json()["by_account_entries"]
    assert [(e["date"], e["amount"]) for e in ents("2026-03")] == [("2026-03-05", 10000)]
    t3 = [t for t in client.get("/api/transactions?month=2026-03").json() if t["source"] == "manual"][0]["id"]
    # change amount and make it biweekly from March on
    assert client.patch(f"/api/transactions/{t3}", json={"amount": 20000, "freq": "biweekly", "start": "2026-03-06"}).status_code == 200
    assert [(e["date"], e["amount"]) for e in ents("2026-01")] == [("2026-01-05", 10000)]       # earlier months stay
    assert [e["date"] for e in ents("2026-03")] == ["2026-03-06", "2026-03-20"]
    assert all(e["amount"] == 20000 for e in ents("2026-03")) and all(e["freq"] == "biweekly" for e in ents("2026-04"))
    assert [e["date"] for e in ents("2026-04")] == ["2026-04-03", "2026-04-17"]


def test_current_month_is_always_listed(client):
    login(client)
    from server import service
    months = [m["month"] for m in client.get("/api/months").json()]
    assert service.current_month() in months
    assert client.get(f"/api/months/{service.current_month()}/overview").status_code == 200


def test_bills_csv_sets_debit_amount_and_adds_entries(client):
    login(client)
    items = client.get("/api/lookups").json()["items"]
    gas = [i for i in items if i["name"] == "Gas"] or items
    item_id = gas[0]["id"]
    did = client.post("/api/bank-debits", json={"name": "Shared Value Energy", "amount": 10000, "account": "Bank Account", "item_id": item_id}).json()["id"]
    name = gas[0]["name"]
    csv = ("date,biller,amount,category\n"
           "2026-12-17,Shared Value Energy - gas bill,129.72,\n"
           f"2026-12-05,Telus,\"$1,104.50\",{name}\n"
           "2026-12-06,Mystery Co,10.00,\n")
    r = client.post("/api/import/bills", files={"file": ("b.csv", csv, "text/csv")}).json()
    acts = [(x["action"], x["ok"]) for x in r["report"]]
    assert acts == [("debit", True), ("entry", True), (None, False)]
    assert client.post("/api/import/bills?commit=true", files={"file": ("b.csv", csv, "text/csv")}).status_code == 400
    good = "\n".join(csv.splitlines()[:3]) + "\n"
    assert client.post("/api/import/bills?commit=true", files={"file": ("b.csv", good, "text/csv")}).json()["committed"]
    tx = client.get("/api/transactions?month=2026-12").json()
    assert any(t["source"] == "manual" and t["amount"] == 110450 and t["description"] == "Telus" for t in tx)
    again = client.post("/api/import/bills", files={"file": ("b.csv", good, "text/csv")}).json()["report"]
    assert again[1]["action"] == "skip"
    from server import db
    with db.tx() as c:
        assert c.execute("SELECT amount FROM debit_month WHERE month='2026-12' AND debit_id=?", (did,)).fetchone()[0] == 12972


def test_bills_csv_needs_the_basic_columns(client):
    login(client)
    r = client.post("/api/import/bills", files={"file": ("b.csv", "when,who\n1,2\n", "text/csv")})
    assert r.status_code == 400


def test_new_section_returns_its_id_for_the_category_picker(client):
    login(client)
    r = client.post("/api/sections", json={"name": "Pets", "bucket": "wants"})
    assert r.status_code == 200
    sid = r.json()["id"]
    item = client.post("/api/items", json={"section_id": sid, "name": "Vet"}).json()
    L = client.get("/api/lookups").json()
    assert any(s["id"] == sid and s["name"] == "Pets" for s in L["sections"])
    assert any(i["id"] == item["id"] and i["section_id"] == sid for i in L["items"])
    assert client.post("/api/sections", json={"name": "Pets", "bucket": "wants"}).status_code == 400


def test_td_summary_box_beside_transactions_is_not_read_as_amounts():
    from server import parsers
    text = (FIX / "td_sample.txt").read_text()
    r = parsers.parse_generic(text)
    amounts = {t["description"]: t["amount"] for t in r["transactions"]}
    assert len(r["transactions"]) == 9                      # lines beside "Previous balance" and "New balance" are kept too
    assert amounts["AMAZON.CA*ZX12Y3 AMAZON.CA ON"] == 6499    # not the $1,058.29 printed beside it
    assert amounts["SAFEWAY #8890 AIRDRIE AB"] == 11240
    assert sum(v for k, v in amounts.items() if "AMAZON" in k) == 6499 + 5821 + 7368
    assert r["issuer"] == "TD Visa" and r["new_balance"] == 105829 and r["previous_balance"] == 82040
    assert all(c["ok"] for c in r["checks"])


def test_td_online_activity_page_reads_the_debit_not_the_running_balance():
    from server import parsers
    r = parsers.parse_generic((FIX / "td_online_activity.txt").read_text())
    amz = [t["amount"] for t in r["transactions"] if t["description"].startswith("AMZN")]
    assert sorted(amz) == [1780, 8335, 9449]                     # $195.64, not the $1,258.10 of running balances
    assert len(r["transactions"]) == 11 and sum(t["amount"] for t in r["transactions"] if t["amount"] > 0) == 78568
    assert [t["amount"] for t in r["transactions"] if t["kind"] == "payment"] == [-61227]
    assert r["due_date"] == "2027-01-08" and r["new_balance"] == 78568
    assert all(c["ok"] for c in r["checks"])


def test_td_lines_sort_into_insurance(client):
    login(client)
    from server import db, merchants
    with db.tx() as c:
        name = lambda d: c.execute("SELECT s.name FROM items i JOIN sections s ON s.id=i.section_id WHERE i.id=?", (merchants.guess(c, d),)).fetchone()[0]
        assert name("AB BLUE CROSS - IP PLA") == name("LEGACY INS. 800-745-09") == name("NBX*UV ASSURANCE") == "Insurance"


def test_bmo_previous_total_balance_is_found():
    from server import parsers
    r = parsers.parse_generic((FIX / "bmo_sample.txt").read_text())
    assert r["issuer"] == "BMO Mastercard" and r["previous_balance"] == 140218 and r["new_balance"] == 80977
    assert len(r["transactions"]) == 8 and r["due_date"] == "2027-01-04"
    assert all(c["ok"] for c in r["checks"])


def _item(c, name):
    return next(i["id"] for i in c.get("/api/lookups").json()["items"] if i["name"] == name)


def _entry(c, **kw):
    r = c.post("/api/transactions", json={"month": "2026-12", "amount": 40000, "paid_from": "joint", **kw})
    assert r.status_code == 200, r.text
    return c.get("/api/months/2026-12/overview").json()["by_account_entries"][-1]


def test_unpaid_entry_counts_in_what_the_account_needs(client):
    login(client)
    legacy_accounts()
    def joint():
        return next(a for a in client.get("/api/months/2026-12/overview").json()["accounts"] if a["key"] == "joint")
    before = joint()["outflow"]
    client.put("/api/months/2026-12/balances", json={"joint": 0})
    e = _entry(client, item_id=_item(client, "House Taxes"))
    assert joint()["outflow"] == before + 40000 and joint()["move_in"] == before + 40000 + joint()["float"]
    client.patch(f"/api/transactions/{e['id']}", json={"paid": True})
    assert joint()["outflow"] == before
    client.patch(f"/api/transactions/{e['id']}", json={"paid": False})
    assert client.delete(f"/api/transactions/{e['id']}").status_code == 200
    assert joint()["outflow"] == before


def test_entry_without_a_category_is_listed_until_it_gets_one(client):
    login(client)
    e = _entry(client, item_id=_item(client, "House Taxes"), description="House taxes")
    from server import db
    with db.tx() as c:
        c.execute("UPDATE transactions SET item_id=NULL WHERE id=?", (e["id"],))
    m = client.get("/api/months/2026-12").json()
    assert [t["id"] for t in m["uncategorized"]] == [e["id"]] and m["buckets"]["needs"] == 0
    assert client.patch(f"/api/transactions/{e['id']}", json={"item_id": 999999}).status_code == 400
    client.patch(f"/api/transactions/{e['id']}", json={"item_id": _item(client, "House Taxes")})
    m = client.get("/api/months/2026-12").json()
    assert not m["uncategorized"] and m["buckets"]["needs"] == 40000


def test_changing_a_repeating_entrys_category_moves_every_line_from_that_month(client):
    login(client)
    e = _entry(client, item_id=_item(client, "Golf"), freq="weekly", start="2026-12-04")
    client.patch(f"/api/transactions/{e['id']}", json={"item_id": _item(client, "House Taxes")})
    m = client.get("/api/months/2026-12").json()
    assert m["buckets"]["needs"] == 160000 and m["buckets"]["wants"] == 0


def test_bank_debit_without_a_category_is_listed_and_can_be_filed(client):
    login(client)
    legacy_accounts()
    client.post("/api/bank-debits", json={"name": "Mortgage", "amount": 130000, "account": "joint", "item_id": _item(client, "Mortgage")})
    client.post("/api/months/2026-12/post-bank-debits")
    did = client.post("/api/bank-debits", json={"name": "City taxes", "amount": 40000, "account": "joint"}).json()["id"]
    before = client.get("/api/months/2026-12").json()
    assert [d["id"] for d in before["uncategorized_debits"]] == [did]
    assert client.patch(f"/api/bank-debits/{did}/item", json={"item_id": _item(client, "House Taxes"), "month": "2026-12"}).status_code == 200
    m = client.get("/api/months/2026-12").json()
    assert not m["uncategorized_debits"] and m["buckets"]["needs"] == before["buckets"]["needs"] + 40000
    client.patch(f"/api/bank-debits/{did}/item", json={"item_id": _item(client, "Golf"), "month": "2026-12"})
    m = client.get("/api/months/2026-12").json()
    assert m["buckets"]["wants"] == 40000 and m["buckets"]["needs"] == before["buckets"]["needs"]


def test_bank_debit_added_after_the_month_was_recorded_is_pointed_out(client):
    login(client)
    legacy_accounts()
    from server import service
    now = service.current_month()
    client.post("/api/bank-debits", json={"name": "Mortgage", "amount": 130000, "account": "joint", "item_id": _item(client, "Mortgage")})
    assert not client.get(f"/api/months/{now}").json()["unrecorded_debits"]      # nothing recorded yet: the month's own button covers it
    client.post(f"/api/months/{now}/post-bank-debits")
    client.post("/api/bank-debits", json={"name": "House Taxes", "amount": 40000, "account": "joint", "item_id": _item(client, "House Taxes")})
    assert [d["name"] for d in client.get(f"/api/months/{now}").json()["unrecorded_debits"]] == ["House Taxes"]
    client.post(f"/api/months/{now}/post-bank-debits")
    assert not client.get(f"/api/months/{now}").json()["unrecorded_debits"]


def test_search_says_where_each_result_is_filed(client):
    login(client)
    _entry(client, item_id=_item(client, "House Taxes"), freq="monthly")
    r = client.get("/api/search?q=house taxes").json()["rows"][0]
    assert (r["bucket"], r["section"], r["item"]) == ("needs", "Utilities", "House Taxes")


def test_deleting_a_bank_debit_from_payments_due_keeps_earlier_months(client):
    login(client)
    legacy_accounts()
    did = client.post("/api/bank-debits", json={"name": "House Taxes", "amount": 40000, "account": "joint", "item_id": _item(client, "House Taxes")}).json()["id"]
    for m in ("2026-11", "2026-12"):
        client.post(f"/api/months/{m}/post-bank-debits")
    assert client.delete(f"/api/months/2026-12/debits/{did}").status_code == 200
    for m, there in (("2026-11", True), ("2026-12", False), ("2027-01", False)):
        o = client.get(f"/api/months/{m}/overview").json()
        joint = next(a for a in o["accounts"] if a["key"] == "joint")
        assert bool(o["debits"]) == there and joint["outflow"] == (40000 if there else 0), m
        assert client.get(f"/api/months/{m}").json()["buckets"]["needs"] == (40000 if there else 0), m
    assert client.get("/api/bank-debits").json() == []
    assert client.post("/api/months/2026-12/post-bank-debits").json()["posted"] == 0


def test_every_month_moves_in_enough_for_what_leaves_each_account(client):
    login(client)
    legacy_accounts()
    from server import service
    now = service.current_month()
    months = [service._add_months(now, -2), service._add_months(now, -1), now]
    client.post("/api/bank-debits", json={"name": "Solar Loan", "amount": 30000, "account": "kirk_chequing"})
    for amt, acct in ((40000, "joint"), (7000, "kirk_chequing")):
        r = client.post("/api/transactions", json={"month": months[0], "item_id": _item(client, "House Taxes"), "amount": amt, "paid_from": acct, "freq": "monthly"})
        assert r.status_code == 200
    for m in months:
        client.put(f"/api/months/{m}/balances", json={"joint": 10000, "kirk_chequing": 10000})
        acc = {a["key"]: a for a in client.get(f"/api/months/{m}/overview").json()["accounts"]}
        assert acc["joint"]["outflow"] == 40000 and acc["kirk_chequing"]["outflow"] == 37000, m
        for a in (acc["joint"], acc["kirk_chequing"]):   # after moving in and paying everything, the account sits at its float or above
            assert a["balance"] + a["move_in"] - a["outflow"] >= a["float"], m


def test_accounts_follow_the_order_you_choose(client):
    login(client)
    legacy_accounts()
    keys = [a["key"] for a in client.get("/api/accounts").json()]
    want = keys[::-1]
    assert client.put("/api/accounts/order", json={"keys": want}).status_code == 200
    assert [a["key"] for a in client.get("/api/lookups").json()["accounts"]] == want
    assert [a["key"] for a in client.get("/api/months/2026-12/overview").json()["accounts"]] == want
    assert client.put("/api/accounts/order", json={"keys": want[1:]}).status_code == 400
    new = client.post("/api/accounts", json={"name": "Holiday"}).json()["key"]
    assert [a["key"] for a in client.get("/api/accounts").json()] == want + [new]
