"""Logins. Each person has their own database file, so nobody sees anybody else's numbers."""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager

from . import db

USERS_DB = os.path.join(db.DATA_DIR, "users.db")


def _path():
    return os.path.join(db.DATA_DIR, "users.db")


@contextmanager
def _c():
    os.makedirs(db.DATA_DIR, exist_ok=True)
    c = sqlite3.connect(_path(), timeout=30)
    c.row_factory = sqlite3.Row
    try:
        c.executescript("""CREATE TABLE IF NOT EXISTS users(
            username TEXT PRIMARY KEY, display TEXT NOT NULL, pw_hash TEXT, must_change INTEGER DEFAULT 1,
            is_admin INTEGER DEFAULT 0, db_file TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
        cols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
        if "share_of" not in cols:      # a linked person sees another person's books (with or without the right to change them)
            c.execute("ALTER TABLE users ADD COLUMN share_of TEXT")
        if "can_edit" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN can_edit INTEGER DEFAULT 1")
        yield c
        c.commit()
    finally:
        c.close()


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_pw(pw, stored):
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1)
        return hmac.compare_digest(got, bytes.fromhex(h))
    except Exception:
        return False


def clean_name(name):
    name = (name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{2,30}", name):
        raise ValueError("Use 2 to 30 letters or numbers for the username.")
    return name


def owner(row):
    """Whose books this person works in: their own, or the person they are linked to."""
    if row.get("share_of"):
        o = get(row["share_of"])
        if o and not o.get("share_of"):
            return o
    return row


def data_path(row):
    return os.path.join(db.DATA_DIR, owner(row)["db_file"])


def ensure_defaults():
    """First start: Kirk (administrator) takes over the existing data; Angela gets an empty sheet."""
    with _c() as c:
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            c.execute("INSERT INTO users(username,display,pw_hash,must_change,is_admin,db_file) VALUES('kirk','Kirk',NULL,1,1,'budget.db')")
            c.execute("INSERT INTO users(username,display,pw_hash,must_change,is_admin,db_file) VALUES('angela','Angela',NULL,1,0,'users/angela.db')")
        rows = [dict(r) for r in c.execute("SELECT * FROM users WHERE share_of IS NULL")]
    for r in rows:
        db.init(os.path.join(db.DATA_DIR, r["db_file"]), generic=r["db_file"] != "budget.db")


def get(username):
    with _c() as c:
        r = c.execute("SELECT * FROM users WHERE username=?", ((username or "").lower(),)).fetchone()
        return dict(r) if r else None


def all_users():
    with _c() as c:
        return [dict(username=r["username"], display=r["display"], is_admin=bool(r["is_admin"]), has_password=r["pw_hash"] is not None,
                     must_change=bool(r["must_change"]), share_of=r["share_of"], can_edit=bool(r["can_edit"] if r["can_edit"] is not None else 1))
                for r in c.execute("SELECT * FROM users ORDER BY is_admin DESC, username")]


def _check_share(c, username, share_of, is_admin):
    """A link must point at a real person who has their own books (no chains), and an administrator can't be linked."""
    if not share_of:
        return None
    share_of = share_of.lower()
    if share_of == username:
        raise ValueError("A person can't be linked to themselves.")
    o = c.execute("SELECT * FROM users WHERE username=?", (share_of,)).fetchone()
    if not o:
        raise ValueError("Pick someone who can sign in.")
    if o["share_of"]:
        raise ValueError(f"{o['display']} is linked to someone else. Link to the person who owns the books.")
    if is_admin:
        raise ValueError("An administrator keeps their own books. Make them a regular person first.")
    if c.execute("SELECT 1 FROM users WHERE share_of=?", (username,)).fetchone():
        raise ValueError("Someone is linked to this person's books. Unlink them first.")
    return share_of


def add(display, password, admin=False, share_of=None, can_edit=True):
    name = clean_name(display)
    if len(password) < 8:
        raise ValueError("The temporary password needs at least 8 characters.")
    key = name.lower()
    with _c() as c:
        if c.execute("SELECT 1 FROM users WHERE username=?", (key,)).fetchone():
            raise ValueError("That username is taken.")
        share_of = _check_share(c, key, share_of, admin)
        c.execute("INSERT INTO users(username,display,pw_hash,must_change,is_admin,db_file,share_of,can_edit) VALUES(?,?,?,?,?,?,?,?)",
                  (key, name, hash_pw(password), 1, 1 if admin else 0, f"users/{key}.db", share_of, 1 if can_edit else 0))
    if not share_of:
        db.init(os.path.join(db.DATA_DIR, f"users/{key}.db"), generic=True)


def set_share(username, share_of, can_edit=True):
    with _c() as c:
        u = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if not u:
            raise ValueError("No such person.")
        share_of = _check_share(c, username, share_of, bool(u["is_admin"]))
        c.execute("UPDATE users SET share_of=?, can_edit=? WHERE username=?", (share_of, 1 if can_edit else 0, username))
    if not share_of:
        db.init(os.path.join(db.DATA_DIR, u["db_file"]), generic=u["db_file"] != "budget.db")


def set_password(username, password, must_change=0):
    with _c() as c:
        c.execute("UPDATE users SET pw_hash=?, must_change=? WHERE username=?", (hash_pw(password), must_change, username))


def reset(username, temp):
    if len(temp) < 8:
        raise ValueError("The temporary password needs at least 8 characters.")
    set_password(username, temp, 1)


def remove(username):
    """Take the user out. Their data file is kept, moved aside, never deleted."""
    with _c() as c:
        r = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if not r:
            return
        if r["is_admin"] and c.execute("SELECT COUNT(*) FROM users WHERE is_admin=1").fetchone()[0] <= 1:
            raise ValueError("You can't remove the only administrator.")
        if c.execute("SELECT 1 FROM users WHERE share_of=?", (username,)).fetchone():
            raise ValueError("Someone is linked to this person's books. Unlink them first.")
        c.execute("DELETE FROM users WHERE username=?", (username,))
    if r["share_of"]:
        return                      # a linked person has no books of their own to move aside
    src = os.path.join(db.DATA_DIR, r["db_file"])
    if os.path.exists(src):
        dst_dir = os.path.join(db.DATA_DIR, "removed")
        os.makedirs(dst_dir, exist_ok=True)
        os.replace(src, os.path.join(dst_dir, f"{username}-{secrets.token_hex(3)}.db"))
