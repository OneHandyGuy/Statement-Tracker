"""Built-in knowledge of common merchants, so new statements sort themselves.

MERCHANTS are added once as ordinary rules (you can edit or delete them in Setup > Rules).
KEYWORDS are looser guesses (word patterns) used only when no rule matches; they are shown as "guess" on the review screen.
Items that do not exist yet are created in the named section.
"""
import re

RULES_VERSION = 2

# (text found in the statement line, section, item)
MERCHANTS = [
    # take-out, delivery, coffee
    ("DOORDASH", "Restaurant", "Take-Out"), ("UBER EATS", "Restaurant", "Take-Out"), ("UBEREATS", "Restaurant", "Take-Out"),
    ("STARBUCKS", "Restaurant", "Take-Out"), ("TIM HORTONS", "Restaurant", "Take-Out"), ("TIMHORTONS", "Restaurant", "Take-Out"),
    ("A&W", "Restaurant", "Take-Out"), ("SUBWAY", "Restaurant", "Take-Out"), ("WENDY", "Restaurant", "Take-Out"),
    ("KFC", "Restaurant", "Take-Out"), ("TACO BELL", "Restaurant", "Take-Out"), ("CHIPOTLE", "Restaurant", "Take-Out"),
    ("DOMINO", "Restaurant", "Take-Out"), ("PIZZA HUT", "Restaurant", "Take-Out"), ("PIZZA 73", "Restaurant", "Take-Out"),
    ("BURGER KING", "Restaurant", "Take-Out"), ("HARVEYS", "Restaurant", "Take-Out"), ("POPEYES", "Restaurant", "Take-Out"),
    ("FIVE GUYS", "Restaurant", "Take-Out"), ("PANAGO", "Restaurant", "Take-Out"), ("SECOND CUP", "Restaurant", "Take-Out"),
    ("DUTCH BROS", "Restaurant", "Take-Out"), ("TIM HORTON", "Restaurant", "Take-Out"), ("FANTUAN", "Restaurant", "Take-Out"),
    # sit-down
    ("BOSTON PIZZA", "Restaurant", "Restaurant"), ("CACTUS CLUB", "Restaurant", "Restaurant"),
    ("WHITE SPOT", "Restaurant", "Restaurant"), ("KEG STEAK", "Restaurant", "Restaurant"), ("OLIVE GARDEN", "Restaurant", "Restaurant"),
    ("MONTANAS", "Restaurant", "Restaurant"), ("MILESTONES", "Restaurant", "Restaurant"), ("JOEY ", "Restaurant", "Restaurant"),
    # subscriptions and streaming
    ("DAZN", "Subscription", "DAZN"), ("NETFLIX", "Subscription", "Netflix"), ("SPOTIFY", "Subscription", "Spotify"),
    ("DISNEY PLUS", "Subscription", "Disney+"), ("DISNEYPLUS", "Subscription", "Disney+"), ("PRIME VIDEO", "Subscription", "Prime Video"), ("OPENAI", "Subscription", "ChatGPT"), ("CHATGPT", "Subscription", "ChatGPT"),
    ("ANTHROPIC", "Subscription", "Claude"), ("CLAUDE.AI", "Subscription", "Claude"), ("PATREON", "Subscription", "Patreon"),
    ("DROPBOX", "Subscription", "Dropbox"), ("MICROSOFT*", "Subscription", "Microsoft"), ("TAILSCALE", "Subscription", "Tailscale"), ("GITHUB", "Subscription", "GitHub"), ("NORDVPN", "Subscription", "VPN"),
    # pets
    ("ANIMAL HOSP", "Cats", "Vet"), ("ANIMAL CLINIC", "Cats", "Vet"), ("VETERINAR", "Cats", "Vet"), ("PET HOSP", "Cats", "Vet"),
    ("PET VALU", "Cats", "Food"), ("PET SMART", "Cats", "Food"), ("PETSMART", "Cats", "Food"),
    # health and pharmacy (London Drugs is filed with Shoppers under Groceries, like your sheet)
    ("LONDON DRUGS", "Groceries", "London Drugs"), ("REXALL", "Health", "Pharmacy"), ("PHARMASAVE", "Health", "Pharmacy"),
    ("PHARMACY", "Health", "Pharmacy"), ("DENTAL", "Health", "Dental"), ("DENTIST", "Health", "Dental"),
    ("PHYSIO", "Health", "Physio"), ("OPTICAL", "Health", "Contacts"), ("LENSCRAFTERS", "Health", "Contacts"),
    # events and entertainment
    ("TICKETMASTER", "Miscellaneous", "Tickets"), ("LIVE NATION", "Miscellaneous", "Tickets"),
    ("STUBHUB", "Miscellaneous", "Tickets"), ("CINEPLEX", "Miscellaneous", "Movies"), ("LANDMARK CINEMA", "Miscellaneous", "Movies"),
    ("SILVERCITY", "Miscellaneous", "Movies"), ("LIQUOR", "Miscellaneous", "Booze"), ("WINE AND SPIRITS", "Miscellaneous", "Booze"),
    # shopping
    ("HOME DEPOT", "Miscellaneous", "Home Improvement"), ("LOWES", "Miscellaneous", "Home Improvement"),
    ("BEST BUY", "Miscellaneous", "Electronics"), ("STAPLES", "Miscellaneous", "Office Supplies"), ("DOLLARAMA", "Miscellaneous", "Dollarama"),
    ("LULULEMON", "Miscellaneous", "Lulu Lemon"), ("MARKS WORK", "Miscellaneous", "Clothing"), ("SPORTCHEK", "Miscellaneous", "Sport Chek"),
    # vehicle
    ("SHELL ", "Vehicle", "Fuel"), ("PETRO-CANADA", "Vehicle", "Fuel"), ("PETRO CANADA", "Vehicle", "Fuel"),
    ("HUSKY", "Vehicle", "Fuel"), ("CHEVRON", "Vehicle", "Fuel"), ("FAS GAS", "Vehicle", "Fuel"), ("MOHAWK", "Vehicle", "Fuel"),
    ("PARKING", "Vehicle", "Parking"), ("IMPARK", "Vehicle", "Parking"), ("PARKPLUS", "Vehicle", "Parking"), ("LYFT", "Vehicle", "Uber"),
    ("JIFFY LUBE", "Vehicle", "Car Repairs"), ("KAL TIRE", "Vehicle", "Car Repairs"), ("MR LUBE", "Vehicle", "Car Repairs"),
    # groceries
    ("NO FRILLS", "Groceries", "No Frills"), ("SUPERSTORE", "Groceries", "Superstore"), ("T&T SUPERMARKET", "Groceries", "T&T"),
    ("FARM BOY", "Groceries", "Farm Boy"), ("CO-OP FOOD", "Groceries", "Co-op"), ("LOBLAWS", "Groceries", "Loblaws"),
]

# (word pattern, section, item): only a guess, applied when no rule matches.
KEYWORDS = [
    (r"INSURANCE|ASSURANCE|\bINSUR\b|\bINS\b\.?|BLUE CROSS|WAWANESA|BELAIR|AVIVA|CO-?OPERATORS|INTACT INS", "Insurance", "Other Insurance"),
    (r"\bVET\b|\bVETS\b|ANIMAL\s+(HOSP|CLINIC)|VETERINAR", "Cats", "Vet"),
    (r"COFFEE|CAFE\b|CAFÉ|BAKERY|PIZZA|SUSHI|BURGER|DONAIR|BUBBLE TEA|\bDELI\b|NOODLE|TACO|WINGS|BBQ|BISTRO|KITCHEN|GRILL|DINER|POUTINE|SANDWICH|GELATO|DONUT|\bBAGEL", "Restaurant", "Take-Out"),
    (r"\bPUB\b|STEAKHOUSE|BREWING|BREWERY|TAPROOM|TAVERN", "Restaurant", "Restaurant"),
    (r"GAS BAR|\bGAS\b|FUEL|PETRO", "Vehicle", "Fuel"),
    (r"PARKING|\bPARK\b.*STALL", "Vehicle", "Parking"),
    (r"PHARMA|DRUG", "Health", "Pharmacy"),
    (r"CLINIC|MEDICAL|MEDICENTRE|HOSPITAL|DOCTOR|\bDENTAL|DENTIST|ORTHODONT|PHYSIO|CHIRO|OPTOMET|MASSAGE|OSTEO|THERAP|DYNALIFE|HEALTH", "Health", "Medical"),
    (r"TICKET|CONCERT|THEATRE|THEATER|ARENA|STADIUM", "Miscellaneous", "Tickets"),
    (r"STREAM|SUBSCRIPTION|MEMBERSHIP FEE|\+ ?PLUS\b", "Subscription", "Other subscription"),
]


def _item_id(c, section, item):
    r = c.execute("SELECT i.id FROM items i JOIN sections s ON s.id=i.section_id WHERE s.name=? AND lower(i.name)=lower(?)", (section, item)).fetchone()
    if r:
        return r[0]
    s = c.execute("SELECT id FROM sections WHERE name=?", (section,)).fetchone()
    if not s:
        return None
    nxt = c.execute("SELECT COALESCE(MAX(sort),0)+1 FROM items WHERE section_id=?", (s[0],)).fetchone()[0]
    return c.execute("INSERT INTO items(section_id,name,sort) VALUES(?,?,?)", (s[0], item, nxt)).lastrowid


def install(c):
    """Add the built-in merchant rules once (and again when RULES_VERSION goes up). Never overwrites or re-adds your own edits."""
    cur = c.execute("SELECT value FROM settings WHERE key='rules_version'").fetchone()
    if cur and int(cur[0]) >= RULES_VERSION:
        return
    for pat, sec, item in MERCHANTS:
        iid = _item_id(c, sec, item)
        if iid:
            c.execute("INSERT OR IGNORE INTO rules(pattern,item_id,amount) VALUES(?,?,NULL)", (pat.upper(), iid))
    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('rules_version',?)", (str(RULES_VERSION),))


def guess(c, description):
    """Best guess item id for a line no rule matched, or None."""
    d = description.upper()
    for pat, sec, item in KEYWORDS:
        if re.search(pat, d):
            return _item_id(c, sec, item)
    return None
