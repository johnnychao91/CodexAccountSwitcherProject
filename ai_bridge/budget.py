"""Persistent, account-scoped daily quota warning and secondary pause ledger."""
import math
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from .profile_manager import config_root


def _identity(account_id):
    if not isinstance(account_id, str) or not re.fullmatch(r"[A-F0-9]{64}", account_id):
        return None
    return account_id


def _time(now):
    if now is None:
        return datetime.now().astimezone()
    if not isinstance(now, datetime):
        raise ValueError("now must be a datetime")
    return now if now.tzinfo is not None else now.astimezone()


def _active(db, current):
    initial = (current.date() - timedelta(days=1)).isoformat()
    db.execute("INSERT OR IGNORE INTO wake_budget_clock(id, day) VALUES(1, ?)", (initial,))
    return db.execute("SELECT day FROM wake_budget_clock WHERE id=1").fetchone()[0]


def active_day(now=None):
    current = _time(now)
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        day = _active(db, current)
        db.commit()
        return day
    finally:
        db.close()


def wake(now=None, *, rested=False):
    current = _time(now)
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        day = _active(db, current)
        candidate = current.date().isoformat()
        if (rested or current.hour >= 8) and candidate > day:
            db.execute("UPDATE wake_budget_clock SET day=? WHERE id=1", (candidate,))
            day = candidate
        db.commit()
        return day
    finally:
        db.close()


def _reserve_days(current, reset, day, system_local):
    local_reset = reset.astimezone() if system_local else reset.astimezone(current.tzinfo)
    current_boundary = current.date() if current.hour >= 8 else current.date() - timedelta(days=1)
    reset_boundary = local_reset.date() if local_reset.hour >= 8 else local_reset.date() - timedelta(days=1)
    # An early return already used today's wake-up; do not count 08:00 a second time.
    if day == current.date().isoformat():
        current_boundary = current.date()
    days = max(0, (reset_boundary - current_boundary).days)
    if current.hour >= 8 and day < current.date().isoformat():
        days += 1
    return days


def _db():
    root = config_root()
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "budget.sqlite3", timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS wake_day_budget (
        account TEXT NOT NULL, day TEXT NOT NULL, remaining REAL, threshold INTEGER,
        days INTEGER, breached INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0,
        acknowledged INTEGER NOT NULL DEFAULT 0, override INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(account, day))""")
    db.execute("CREATE TABLE IF NOT EXISTS wake_budget_clock (id INTEGER PRIMARY KEY CHECK(id=1), day TEXT NOT NULL)")
    return db


def _result(account, role, day, row=None):
    if role not in ("primary", "secondary"):
        raise ValueError("Invalid account role")
    return {"Account": account, "Role": role, "Day": day,
            "Remaining": row["remaining"] if row else None,
            "Threshold": row["threshold"] if row else None,
            "Days": row["days"] if row else None,
            "Paused": bool(row and row["paused"] and not row["override"] and role == "secondary"),
            "Override": bool(row and row["override"]),
            "Acknowledged": bool(row and row["acknowledged"]),
            "Warn": bool(row and row["breached"] and not row["acknowledged"])}


def state(account_id, role, now=None):
    current, account = _time(now), _identity(account_id)
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        day = _active(db, current)
        row = db.execute("SELECT * FROM wake_day_budget WHERE account=? AND day=?", (account, day)).fetchone() if account else None
        result = _result(account, role, day, row)
        db.commit()
        return result
    finally:
        db.close()


def observe(account_id, role, has_five_hour, remaining, reset_at, now=None):
    current = _time(now)
    account = _identity(account_id)
    _result(account, role, "")
    valid_remaining = type(remaining) in (int, float) and math.isfinite(remaining) and 0 <= remaining <= 100
    try:
        if isinstance(reset_at, str):
            reset = datetime.fromisoformat(reset_at.replace("Z", "+00:00"))
        elif type(reset_at) in (int, float) and math.isfinite(reset_at):
            reset = datetime.fromtimestamp(reset_at, timezone.utc)
        elif isinstance(reset_at, datetime):
            reset = reset_at
        else:
            reset = None
        if reset is None or reset.tzinfo is None or reset.utcoffset() is None:
            seconds = None
        else:
            seconds = (reset.astimezone(timezone.utc) - current.astimezone(timezone.utc)).total_seconds()
    except (ValueError, OverflowError, OSError):
        seconds = None
    eligible = has_five_hour is False and valid_remaining and seconds is not None and 0 < seconds <= 7 * 86400
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        day = _active(db, current)
        if not account:
            result = _result(None, role, day)
            db.commit()
            return result
        days = _reserve_days(current, reset, day, now is None) if eligible else None
        threshold = 12 * days if eligible else None
        breach = bool(eligible and remaining <= threshold)
        if has_five_hour is True:
            # A confirmed five-hour window makes the account exempt, even after a plan change.
            db.execute("""UPDATE wake_day_budget SET breached=0, paused=0, remaining=NULL,
                threshold=NULL, days=NULL WHERE account=? AND day=?""", (account, day))
        db.execute("""INSERT INTO wake_day_budget(account,day,remaining,threshold,days,breached,paused)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(account,day) DO UPDATE SET
            remaining=CASE WHEN breached=1 THEN remaining ELSE excluded.remaining END,
            threshold=CASE WHEN breached=1 THEN threshold ELSE excluded.threshold END,
            days=CASE WHEN breached=1 THEN days ELSE excluded.days END,
            breached=MAX(breached,excluded.breached), paused=MAX(paused,excluded.paused)""",
            (account, day, remaining if eligible else None, threshold, days, int(breach),
             int(breach and role == "secondary")))
        row = db.execute("SELECT * FROM wake_day_budget WHERE account=? AND day=?", (account, day)).fetchone()
        db.commit()
        return _result(account, role, day, row)
    finally:
        db.close()


def _mark(account_id, day, now, field):
    account, current = _identity(account_id), _time(now)
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        today = _active(db, current)
        if not account or day != today:
            db.commit()
            return False
        condition = " AND paused=1" if field == "override" else " AND breached=1"
        changed = db.execute(f"UPDATE wake_day_budget SET {field}=1 WHERE account=? AND day=?" + condition,
                             (account, day)).rowcount
        db.commit()
        return bool(changed)
    finally:
        db.close()


def acknowledge(account_id, day, now=None):
    return _mark(account_id, day, now, "acknowledged")


def allow_secondary(account_id, day, now=None):
    return _mark(account_id, day, now, "override")
