"""Persistent, account-scoped daily quota warning and secondary pause ledger."""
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
    # One weekly window per physical account. Keep API observations separate from
    # both the one-shot estimate and the latched daily warning.
    db.execute("""CREATE TABLE IF NOT EXISTS weekly_plan (
        account TEXT PRIMARY KEY, manual REAL, reported REAL, remaining REAL,
        five_hour INTEGER, sample_day TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS line_reset (
        owner TEXT NOT NULL, pool TEXT NOT NULL, window TEXT NOT NULL, manual REAL NOT NULL,
        PRIMARY KEY(owner, pool, window))""")
    return db


def manual_resets(now=None):
    """Read weekly_plan directly, leaving its expiry and warning reconciliation to _plan."""
    db = _db()
    try:
        stamp = _time(now).timestamp()
        db.execute("DELETE FROM line_reset WHERE manual<=?", (stamp,))
        rows = db.execute("""SELECT owner,pool,window,manual FROM line_reset WHERE manual>?
                          UNION ALL SELECT account,'codex','weekly',manual FROM weekly_plan WHERE manual>?""",
                          (stamp, stamp))
        return [{"Owner": owner, "Pool": pool, "Window": window, "ResetAt": _iso(_instant(manual))}
                for owner, pool, window, manual in rows]
    finally:
        db.close()


def set_line_reset(owner, pool, window, reset_at, now=None):
    """Only non-budget windows. Agent owners are namespaced separately from account IDs."""
    if not all(isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", k)
               for k in (owner, pool, window)):
        return False
    if not _identity(owner) and not re.fullmatch(r"agent:[A-Za-z0-9_-]{1,64}", owner):
        return False
    if _identity(owner) and pool == "codex" and window == "weekly":
        return False
    utc, manual = _time(now).astimezone(timezone.utc), _instant(reset_at)
    if reset_at is not None and (not manual or not utc < manual <= utc + timedelta(days=7)):
        return False
    db = _db()
    try:
        if manual:
            db.execute("INSERT OR REPLACE INTO line_reset VALUES(?,?,?,?)", (owner, pool, window, manual.timestamp()))
        else:
            db.execute("DELETE FROM line_reset WHERE owner=? AND pool=? AND window=?", (owner, pool, window))
        return True
    finally:
        db.close()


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


def _instant(value):
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if type(value) in (int, float):
            value = datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return value.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _iso(value):
    return value.isoformat() if value else None


def state(account_id, role, now=None):
    return _plan(account_id, role, now)


def observe(account_id, role, has_five_hour, remaining, reset_at, now=None):
    return _plan(account_id, role, now, sample=(has_five_hour, remaining, reset_at))


def set_weekly_reset(account_id, role, day, reset_at, now=None):
    """Explicit null clears. All other edits must identify a future instant."""
    if not _identity(account_id) or not day:
        return None
    return _plan(account_id, role, now, edit_day=day, reset_at=reset_at)


def _plan(account_id, role, now, *, sample=None, edit_day=None, reset_at=None):
    account = _identity(account_id)
    unassigned = role == "unassigned" and edit_day is not None and account
    if not unassigned:
        _result(account, role, "")
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        current = _time(now)
        utc = current.astimezone(timezone.utc)
        day = _active(db, current)
        if not account:
            return _result(None, role, day)
        db.execute("INSERT OR IGNORE INTO weekly_plan(account) VALUES(?)", (account,))
        plan = db.execute("SELECT * FROM weekly_plan WHERE account=?", (account,)).fetchone()
        manual = _instant(plan["manual"])
        if edit_day is not None:
            if edit_day != day:
                return None
            manual = _instant(reset_at)
            if reset_at is not None and (not manual or not utc < manual <= utc + timedelta(days=7)):
                return None
        if manual and manual <= utc:
            manual = None
        stamp = manual.timestamp() if manual else None
        changed = stamp != plan["manual"]
        if changed:
            db.execute("UPDATE weekly_plan SET manual=? WHERE account=?", (stamp, account))
            # Re-evaluate a breach against the new deadline, retaining explicit
            # permission to work today independently of the reset preference.
            db.execute("""UPDATE wake_day_budget SET breached=0, paused=0, acknowledged=0,
                       remaining=NULL, threshold=NULL, days=NULL WHERE account=? AND day=?""", (account, day))

        if unassigned:
            db.commit()
            return {"Account": account, "Day": day, "Role": role, "EffectiveReset": _iso(manual),
                    "ResetSource": "manual" if manual else None}

        reported = _instant(plan["reported"])
        amount = plan["remaining"] if plan["sample_day"] == day else None
        five = None if plan["five_hour"] is None else bool(plan["five_hour"])
        fresh = False
        if sample:
            flag, value, raw = sample
            if type(value) in (int, float) and 0 <= value <= 100:
                fresh = True
                amount, reported = value, _instant(raw)
                five = flag if type(flag) is bool else None
                db.execute("""UPDATE weekly_plan SET reported=?, remaining=?, five_hour=?, sample_day=?
                              WHERE account=?""",
                           (reported.timestamp() if reported else None, amount, five, day, account))
            elif flag is True:
                five = True
                amount = None
                db.execute("UPDATE weekly_plan SET five_hour=1, remaining=NULL WHERE account=?", (account,))

        effective = manual or (reported if reported and utc < reported <= utc + timedelta(days=7) else None)
        eligible = five is False and amount is not None and effective is not None
        days = _reserve_days(current, effective, day, now is None) if eligible else None
        threshold = 12 * days if eligible else None
        breach = eligible and amount <= threshold
        if five is True:
            db.execute("""UPDATE wake_day_budget SET breached=0, paused=0, remaining=NULL,
                threshold=NULL, days=NULL WHERE account=? AND day=?""", (account, day))
        if fresh or changed or (manual and breach and role == "secondary"):
            db.execute("""INSERT INTO wake_day_budget(account,day,remaining,threshold,days,breached,paused)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(account,day) DO UPDATE SET
                remaining=CASE WHEN breached=1 THEN remaining ELSE excluded.remaining END,
                threshold=CASE WHEN breached=1 THEN threshold ELSE excluded.threshold END,
                days=CASE WHEN breached=1 THEN days ELSE excluded.days END,
                breached=MAX(breached,excluded.breached), paused=MAX(paused,excluded.paused)""",
                (account, day, amount if eligible else None, threshold, days, int(breach),
                 int(breach and role == "secondary")))
        row = db.execute("SELECT * FROM wake_day_budget WHERE account=? AND day=?", (account, day)).fetchone()
        result = _result(account, role, day, row)
        result.update(ReportedReset=_iso(reported), EffectiveReset=_iso(effective),
                      ResetSource="manual" if manual else "system" if effective else None,
                      ApiRemaining=amount, Fresh=fresh, HasFiveHour=five,
                      ReserveDays=days, DailyAvailable=max(0, amount - threshold) if eligible else None)
        db.commit()
        return result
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
