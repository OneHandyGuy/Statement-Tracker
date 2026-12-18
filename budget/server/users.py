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


def data_path(row):
    return os.path.join(db.DATA_DIR, row["db_file"])


def ensure_defaults():
    """First start: Kirk (administrator) takes over the existing data; Angela gets an empty sheet."""
    with _c() as c:
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            c.execute("INSERT INTO users(username,display,pw_hash,must_change,is_admin,db_file) VALUES('kirk','Kirk',NULL,1,1,'budget.db')")
            c.execute("INSERT INTO users(username,display,pw_hash,must_change,is_admin,db_file) VALUES('angela','Angela',NULL,1,0,'users/angela.db')")
        rows = [dict(r) for r in c.execute("SELECT * FROM users")]
    for r in rows:
        db.init(os.path.join(db.DATA_DIR, r["db_file"]))


def get(username):
    with _c() as c:
        r = c.execute("SELECT * FROM users WHERE username=?", ((username or "").lower(),)).fetchone()
        return dict(r) if r else None


def all_users():
    with _c() as c:
        return [dict(username=r["username"], display=r["display"], is_admin=bool(r["is_admin"]), has_password=r["pw_hash"] is not None,
                     must_change=bool(r["must_change"])) for r in c.execute("SELECT * FROM users ORDER BY is_admin DESC, username")]


def add(display, password, admin=False):
    name = clean_name(display)
    if len(password) < 8:
        raise ValueError("The temporary password needs at least 8 characters.")
    key = name.lower()
    with _c() as c:
        if c.execute("SELECT 1 FROM users WHERE username=?", (key,)).fetchone():
            raise ValueError("That username is taken.")
        c.execute("INSERT INTO users(username,display,pw_hash,must_change,is_admin,db_file) VALUES(?,?,?,?,?,?)",
                  (key, name, hash_pw(password), 1, 1 if admin else 0, f"users/{key}.db"))
    db.init(os.path.join(db.DATA_DIR, f"users/{key}.db"))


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
        c.execute("DELETE FROM users WHERE username=?", (username,))
    src = os.path.join(db.DATA_DIR, r["db_file"])
    if os.path.exists(src):
        dst_dir = os.path.join(db.DATA_DIR, "removed")
        os.makedirs(dst_dir, exist_ok=True)
        os.replace(src, os.path.join(dst_dir, f"{username}-{secrets.token_hex(3)}.db"))
