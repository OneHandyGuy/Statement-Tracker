import os
import sqlite3
from contextlib import contextmanager

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
DB_PATH = os.path.join(DATA_DIR, "budget.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sections(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, bucket TEXT NOT NULL, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY, section_id INTEGER NOT NULL REFERENCES sections(id), name TEXT NOT NULL,
  offsets TEXT DEFAULT 'none', sort INTEGER DEFAULT 0, bump INTEGER DEFAULT 0, income INTEGER DEFAULT 0, UNIQUE(section_id, name));
CREATE TABLE IF NOT EXISTS cards(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL DEFAULT 'credit');
CREATE TABLE IF NOT EXISTS statements(
  id INTEGER PRIMARY KEY, card_id INTEGER NOT NULL REFERENCES cards(id), account_last4 TEXT,
  period_start TEXT, period_end TEXT NOT NULL, statement_date TEXT, due_date TEXT, month TEXT NOT NULL,
  min_payment INTEGER, previous_balance INTEGER, payments INTEGER, purchases INTEGER, interest INTEGER,
  new_balance INTEGER NOT NULL, paid INTEGER DEFAULT 0, paid_date TEXT, source_filename TEXT,
  checks_ok INTEGER DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(card_id, period_end));
CREATE TABLE IF NOT EXISTS transactions(
  id INTEGER PRIMARY KEY, statement_id INTEGER REFERENCES statements(id) ON DELETE CASCADE,
  month TEXT NOT NULL, txn_date TEXT, post_date TEXT, description TEXT NOT NULL, amount INTEGER NOT NULL,
  card_id INTEGER REFERENCES cards(id), sub_card TEXT, item_id INTEGER REFERENCES items(id),
  kind TEXT NOT NULL DEFAULT 'purchase', one_off INTEGER DEFAULT 0, source TEXT NOT NULL DEFAULT 'statement');
CREATE INDEX IF NOT EXISTS tx_month ON transactions(month);
CREATE INDEX IF NOT EXISTS tx_stmt ON transactions(statement_id);
CREATE TABLE IF NOT EXISTS rules(
  id INTEGER PRIMARY KEY, pattern TEXT NOT NULL, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  amount INTEGER, UNIQUE(pattern, amount));
CREATE TABLE IF NOT EXISTS bank_debits(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, amount INTEGER NOT NULL, day_of_month INTEGER, account TEXT,
  item_id INTEGER REFERENCES items(id), active INTEGER DEFAULT 1, note TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS incomes(month TEXT NOT NULL, name TEXT NOT NULL, amount INTEGER NOT NULL, PRIMARY KEY(month, name));
CREATE TABLE IF NOT EXISTS debit_paid(month TEXT NOT NULL, debit_id INTEGER NOT NULL, paid_date TEXT, PRIMARY KEY(month, debit_id));
CREATE TABLE IF NOT EXISTS debit_month(month TEXT NOT NULL, debit_id INTEGER NOT NULL, amount INTEGER NOT NULL, PRIMARY KEY(month, debit_id));
CREATE TABLE IF NOT EXISTS series_stop(series_id INTEGER PRIMARY KEY, from_month TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS balances(month TEXT NOT NULL, account TEXT NOT NULL, amount INTEGER NOT NULL, PRIMARY KEY(month, account));
CREATE TABLE IF NOT EXISTS accounts(
  key TEXT PRIMARY KEY, name TEXT NOT NULL, float INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS month_summaries(
  month TEXT PRIMARY KEY, income INTEGER, needs INTEGER, wants INTEGER, savings INTEGER, unused INTEGER);
"""

SECTIONS = [  # name, bucket
    ("House", "needs"), ("Utilities", "needs"), ("Groceries", "needs"), ("Restaurant", "wants"),
    ("Vehicle", "needs"), ("Insurance", "needs"), ("Health", "needs"), ("Savings", "savings"), ("Subscription", "wants"),
    ("Cats", "needs"), ("Miscellaneous", "wants"), ("Money Back", "moneyback"), ("Adjustments", "wants")]

ITEMS = {
    "House": ["Mortgage", "HELOC"],
    "Utilities": ["House Taxes", "Gas", "Power", "Water/Sewer/Garbage", "Telus Home", "Telus Mobility", "Solar Loan", "Day Care"],
    "Groceries": ["Save-on", "Hello Fresh", "Safeway", "Costco", "Walmart", "Sobeys", "IGA", "Italian Centre", "Urban Fare", "Shoppers"],
    "Restaurant": ["Take-Out", "Restaurant"],
    "Vehicle": ["Parking", "Car Wash", "Fuel", "Car Repairs", "Uber"],
    "Insurance": ["House Insurance", "Car Insurance"],
    "Health": ["Haircut", "Osteopathy", "Therapy", "Contacts"],
    "Savings": ["Steph", "Kirk"],
    "Subscription": ["Notifiarr.com", "Zwift", "Apple", "Telus", "Google", "Youtube", "Audible", "Rakuten"],
    "Cats": ["Food", "Litter", "Vet"],
    "Miscellaneous": ["Ama membership", "Lulu Lemon", "Christmas Photos", "Golf", "Winners", "Pilates",
                      "Amazon", "Mini Golf", "Old Navy", "Pioneer Acres", "Galaxyland", "Booze", "Movies", "Value Village",
                      "Affirm Iphone 17", "Globe and Mail", "Coke", "Prime", "Laptop", "SSD", "Fantasyland Food", "Dbrand",
                      "Sport Chek", "IKEA", "Heritage Park", "Butterfield Acres", "Candy", "Canadian Tire", "Calgary Flames",
                      "Adaptive Sports", "YYC Airport", "Flight", "Bolt Supply House", "Saffron"],
    "Money Back": ["Spread", "Insurance", "ATBIS", "Wealthsimple", "Angela", "Nick", "Colleen"],
    "Adjustments": ["Interest & Fees", "Uncategorized"],
}
# A new person's sheet starts generic: no one else's names, cards, e-transfer people or personal categories and rules.
GENERIC_SECTIONS = [("House", "needs"), ("Utilities", "needs"), ("Groceries", "needs"), ("Restaurant", "wants"), ("Vehicle", "needs"),
                    ("Insurance", "needs"), ("Health", "needs"), ("Savings", "savings"), ("Subscription", "wants"), ("Pets", "needs"),
                    ("Miscellaneous", "wants"), ("Money Back", "moneyback"), ("Adjustments", "wants")]
GENERIC_ITEMS = {
    "House": ["Mortgage or rent", "Home repairs"],
    "Utilities": ["Property Taxes", "Gas", "Power", "Water/Sewer/Garbage", "Phone", "Internet"],
    "Groceries": ITEMS["Groceries"], "Restaurant": ITEMS["Restaurant"], "Vehicle": ITEMS["Vehicle"], "Insurance": ITEMS["Insurance"],
    "Health": ["Haircut", "Dental", "Pharmacy", "Physio", "Contacts"],
    "Savings": ["Savings transfer", "Investments"],
    "Subscription": ["Apple", "Google", "Youtube", "Audible", "Streaming"],
    "Pets": ["Food", "Vet", "Other"],
    "Miscellaneous": ["Amazon", "Clothing", "Entertainment", "Gifts", "Travel", "Other"],
    "Money Back": ["Spread", "Refunds"],
    "Adjustments": ["Interest & Fees", "Uncategorized"],
}
GENERIC_INCOME = {"Refunds": 1, "Spread": -1}
GENERIC_RULE_SKIP = {"TST-525", "MIO STONE GRILL", "KINGSVIEW BARBER", "BEANERS FUN CUTS", "ARISE OSTEOPATHY", "NOTIFIARR", "ZWIFT",
                     "PARAMOUNT 24HR", "PETLAND", "GLOBAL PET FOODS", "WOODSIDE GOLF", "PROF WEMS", "WEST REFORMER PILATES", "CHEXY"}
# Mirrors the spreadsheet: Angela, Colleen and Spread are taken off Needs. Money Back rows other than Spread are added to
# income; Spread is taken off income too (so it cancels out of Unused). Change any of this in Setup.
OFFSETS = {"Spread": "needs"}
INCOME_FLAG = {"Insurance": 1, "ATBIS": 1, "Wealthsimple": 1, "Angela": 1, "Nick": 1, "Colleen": 1, "Spread": -1}
BUMP_ITEMS = ("House Insurance", "Car Insurance")   # get the yearly increase in the emergency-fund target

# (pattern, section, item, amount-in-cents or None). Matching is case-insensitive substring; the longest pattern wins.
RULES = [
    ("SAVE ON FOODS", "Groceries", "Save-on"), ("HELLOFRESH", "Groceries", "Hello Fresh"), ("SAFEWAY", "Groceries", "Safeway"),
    ("COSTCO WHOLESALE", "Groceries", "Costco"), ("COSTCO GAS", "Vehicle", "Fuel"), ("WALMART", "Groceries", "Walmart"),
    ("SOBEYS LIQUOR", "Miscellaneous", "Booze"), ("SOBEYS", "Groceries", "Sobeys"), ("SHOPPERS DRUG", "Groceries", "Shoppers"),
    ("IGA #", "Groceries", "IGA"), ("ITALIAN CENTRE", "Groceries", "Italian Centre"), ("URBAN FARE", "Groceries", "Urban Fare"),
    ("TST-525", "Restaurant", "Take-Out"), ("DAIRY QUEEN", "Restaurant", "Take-Out"), ("MCDONALD", "Restaurant", "Take-Out"),
    ("SKIPTHEDISHES", "Restaurant", "Take-Out"), ("CHILIS", "Restaurant", "Take-Out"), ("MIO STONE GRILL", "Restaurant", "Take-Out"),
    ("SBARRO", "Restaurant", "Take-Out"), ("QUESADA", "Restaurant", "Take-Out"), ("GROUND PRESS COFFEE", "Restaurant", "Take-Out"),
    ("CGY PARKING", "Vehicle", "Parking"), ("OCEAN CAR", "Vehicle", "Car Wash"), ("CO-OP GAS", "Vehicle", "Fuel"),
    ("UBER", "Vehicle", "Uber"), ("KINGSVIEW BARBER", "Health", "Haircut"), ("BEANERS FUN CUTS", "Health", "Haircut"),
    ("ARISE OSTEOPATHY", "Health", "Osteopathy"), ("NOTIFIARR", "Subscription", "Notifiarr.com"), ("ZWIFT", "Subscription", "Zwift"),
    ("APPLE.COM/BILL", "Subscription", "Apple"), ("TELUS STREAM", "Subscription", "Telus"),
    ("GOOGLE *YOUTUBE", "Subscription", "Youtube"), ("GOOGLE *", "Subscription", "Google"), ("AUDIBLE", "Subscription", "Audible"),
    ("RAKUTEN KOBO", "Subscription", "Rakuten"), ("PETLAND", "Cats", "Litter"), ("GLOBAL PET FOODS", "Cats", "Food"),
    ("PARAMOUNT 24HR", "Cats", "Vet"),     # Alberta Motor Association is deliberately not a rule: it bills house and car insurance once a year each, so you pick.
    ("WOODSIDE GOLF", "Miscellaneous", "Golf"), ("PROF WEMS", "Miscellaneous", "Mini Golf"), ("WEST REFORMER PILATES", "Miscellaneous", "Pilates"),
    ("AMZN MKTP", "Miscellaneous", "Amazon"), ("AMAZON.CA", "Miscellaneous", "Amazon"), ("OLDNAVY", "Miscellaneous", "Old Navy"),
    ("WINNERS", "Miscellaneous", "Winners"), ("CAD SODA SNACK", "Miscellaneous", "Coke"), ("THE GLOBE AND MAIL", "Miscellaneous", "Globe and Mail"),
    ("SPORT CHEK", "Miscellaneous", "Sport Chek"), ("IKEA", "Miscellaneous", "IKEA"), ("HERITAGE PARK", "Miscellaneous", "Heritage Park"),
    ("BUTTERFIELD ACRES", "Miscellaneous", "Butterfield Acres"), ("SWEET TOOTH CANDY", "Miscellaneous", "Candy"),
    ("CANADIAN TIRE", "Miscellaneous", "Canadian Tire"), ("CALGARY FLAMES", "Miscellaneous", "Calgary Flames"),
    ("ADAPTIVE SPORTS", "Miscellaneous", "Adaptive Sports"), ("YYC_RELAY", "Miscellaneous", "YYC Airport"),
    ("HUDSON ST", "Miscellaneous", "YYC Airport"), ("TELUS PRE-AUTH", "Utilities", "Telus Home"),
    # Chexy is used for several different bills, so it is matched on the exact amount.
    ("CHEXY", "Utilities", "Water/Sewer/Garbage", 11637),
    
    ("CHEXY", "Utilities", "House Taxes", 39427), ("CHEXY", "Utilities", "Day Care", 44832),
    ("INTEREST", "Adjustments", "Interest & Fees"),
]
CARDS = [("Scotia", "credit"), ("Simplii", "credit"), ("CIBC Costco", "credit"), ("ATB Mastercard", "credit"), ("Bank Account", "bank")]
DEFAULT_SETTINGS = {"avg_months": "12", "fund_multiple": "6", "avg_basis": "needs", "insurance_bump": "10", "exclude_one_offs": "0", "fund_balance": "", "fund_atb": "", "fund_scotia": "", "fund_ws": "", "fund_balance_date": "", "fund_months": "12", "theme": "blue", "mode": "auto", "nav": "left",
    "float_kirk_savings": "400000", "float_kirk_chequing": "100000", "float_joint": "100000", "float_steph_savings": "0",
    "name_kirk_savings": "My savings", "name_kirk_chequing": "Personal chequing", "name_joint": "Joint chequing", "name_steph_savings": "Steph's savings",
    "etransfer_people": '["Angela", "Colleen", "Nick"]', "cards_account": "joint", "pay_label_1": "Kirk's pay", "pay_label_2": "Steph's pay"}
ACCOUNT_KEYS = ("kirk_savings", "kirk_chequing", "joint", "steph_savings")


def _conn(path=None):
    path = path or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    c = sqlite3.connect(path, check_same_thread=False, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c


@contextmanager
def tx(path=None):
    c = _conn(path)
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init(path=None, generic=False):
    with tx(path) as c:
        c.executescript(SCHEMA)
        if "ended_from" not in {r[1] for r in c.execute("PRAGMA table_info(bank_debits)")}:     # deleted from this month on; earlier months keep it
            c.execute("ALTER TABLE bank_debits ADD COLUMN ended_from TEXT")
        if "income" not in {r[1] for r in c.execute("PRAGMA table_info(items)")}:
            c.execute("ALTER TABLE items ADD COLUMN income INTEGER DEFAULT 0")
        def addcol(table, col, ddl):
            if col not in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        addcol("cards", "active", "INTEGER DEFAULT 1")
        addcol("statements", "pdf_file", "TEXT")
        addcol("transactions", "raw_line", "TEXT")
        addcol("transactions", "page", "INTEGER")
        addcol("transactions", "paid_from", "TEXT")
        addcol("transactions", "freq", "TEXT")
        addcol("transactions", "day", "INTEGER")
        addcol("transactions", "paid_on", "TEXT")
        addcol("transactions", "series_id", "INTEGER")
        addcol("transactions", "anchor", "TEXT")
        if generic and not c.execute("SELECT 1 FROM settings WHERE key='generic_v'").fetchone():
            # a sheet made before this rule that nobody has used yet: start it again clean, without anyone else's names or cards
            used = sum(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("transactions", "statements", "incomes", "balances", "month_summaries"))
            if not used:
                for t in ("rules", "bank_debits", "items", "sections", "cards", "accounts", "settings"):
                    c.execute(f"DELETE FROM {t}")
        if c.execute("SELECT COUNT(*) FROM sections").fetchone()[0] == 0:
            for i, (n, b) in enumerate(GENERIC_SECTIONS if generic else SECTIONS):
                c.execute("INSERT INTO sections(name,bucket,sort) VALUES(?,?,?)", (n, b, i))
            for sec, names in (GENERIC_ITEMS if generic else ITEMS).items():
                sid = c.execute("SELECT id FROM sections WHERE name=?", (sec,)).fetchone()[0]
                for j, n in enumerate(names):
                    c.execute("INSERT INTO items(section_id,name,offsets,sort,bump,income) VALUES(?,?,?,?,?,?)",
                          (sid, n, OFFSETS.get(n, "none"), j, 1 if n in BUMP_ITEMS else 0, (GENERIC_INCOME if generic else INCOME_FLAG).get(n, 0)))
            for n, k in ([("Bank Account", "bank")] if generic else CARDS):
                c.execute("INSERT INTO cards(name,kind) VALUES(?,?)", (n, k))
            for r in RULES:
                if generic and r[0] in GENERIC_RULE_SKIP:
                    continue
                row = c.execute("SELECT i.id FROM items i JOIN sections s ON s.id=i.section_id WHERE s.name=? AND i.name=?", (r[1], r[2])).fetchone()
                if row:
                    c.execute("INSERT OR IGNORE INTO rules(pattern,item_id,amount) VALUES(?,?,?)",
                              (r[0].upper(), row[0], r[3] if len(r) > 3 else None))
        fresh = c.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0
        if generic:
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('generic_v','1')")
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
        if fresh and generic:
            c.execute("UPDATE settings SET value='[]' WHERE key='etransfer_people'")
        if fresh:
            c.execute("UPDATE settings SET value='Your pay' WHERE key='pay_label_1'")
            c.execute("UPDATE settings SET value='Partner''s pay' WHERE key='pay_label_2'")
        # Bank accounts live in their own table so each person can add, rename and hide them.
        if c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0:
            st = {r["key"]: r["value"] for r in c.execute("SELECT key,value FROM settings")}
            if fresh:     # a brand-new sheet starts simple
                c.execute("INSERT INTO accounts(key,name,float,sort) VALUES('joint','Chequing',0,0)")
                c.execute("INSERT INTO accounts(key,name,float,sort) VALUES('kirk_savings','Savings',0,1)")
            else:
                for i, k in enumerate(ACCOUNT_KEYS):
                    c.execute("INSERT INTO accounts(key,name,float,sort) VALUES(?,?,?,?)",
                              (k, st.get("name_" + k) or DEFAULT_SETTINGS["name_" + k], int(st.get("float_" + k) or 0), i))
        # Version 2: money from Angela, Colleen and Nick only adds to income. It no longer comes off Needs.
        if not c.execute("SELECT 1 FROM settings WHERE key='schema_v'").fetchone():
            c.execute("UPDATE items SET offsets='none' WHERE name IN ('Angela','Colleen') AND offsets='needs'")
            c.execute("INSERT INTO settings(key,value) VALUES('schema_v','2')")
        # Version 47: insurance is a need, not a want.
        if not c.execute("SELECT 1 FROM settings WHERE key='insurance_needs'").fetchone():
            c.execute("UPDATE sections SET bucket='needs' WHERE name='Insurance' AND bucket='wants'")
            c.execute("INSERT INTO settings(key,value) VALUES('insurance_needs','1')")
        from . import merchants
        c.execute("UPDATE OR IGNORE bank_debits SET name='Achievement Notes Loan' WHERE lower(name) LIKE '%achievement%notes%loan%' AND name<>'Achievement Notes Loan'")
        c.execute("UPDATE OR IGNORE items SET name='Achievement Notes Loan' WHERE lower(name) LIKE '%achievement%notes%loan%' AND name<>'Achievement Notes Loan'")
        # The ATB credit card is called "ATB Mastercard" so it is never mixed up with the ATB bank accounts.
        c.execute("UPDATE OR IGNORE cards SET name='ATB Mastercard' WHERE name='ATB' AND kind='credit'")
        merchants.install(c)


def accounts(c, active_only=True):
    q = "SELECT key,name,float,active FROM accounts" + (" WHERE active=1" if active_only else "") + " ORDER BY sort, rowid"
    return [dict(r) for r in c.execute(q)]


def settings(c):
    return {r["key"]: r["value"] for r in c.execute("SELECT key,value FROM settings")}
