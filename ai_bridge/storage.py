"""Short SQLite transactions shared by MCP clients and a single local scheduler."""
import json
import sqlite3
import time
from contextlib import contextmanager
from uuid import uuid4

from .security import redact

TERMINAL = {"completed", "failed", "cancelled", "timed_out", "interrupted"}


class Store:
    def __init__(self, root):
        self.path = root / "tasks.sqlite3"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, agent TEXT NOT NULL, project TEXT NOT NULL,
                status TEXT NOT NULL, created REAL NOT NULL, started REAL, ended REAL,
                cancel INTEGER NOT NULL DEFAULT 0, progress TEXT NOT NULL,
                request TEXT NOT NULL, workspace TEXT, result TEXT, session TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS by_state ON tasks(status,created)")
            db.execute("CREATE INDEX IF NOT EXISTS by_session ON tasks(agent,session)")

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, req):
        ident = uuid4().hex
        with self.db() as db:
            db.execute("INSERT INTO tasks(id,agent,project,status,created,progress,request) VALUES(?,?,?,?,?,?,?)",
                       (ident, req["agent_id"], req["working_directory"], "queued", time.time(),
                        "Waiting for a worker slot", json.dumps(req)))
        return ident

    def row(self, ident):
        with self.db() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise ValueError("Unknown task ID")
        return row

    def summary(self, row):
        result = json.loads(row["result"] or "{}")
        hide_project = (result.get("error") or {}).get("field") == "working_directory"
        return {"task_id": row["id"], "agent_id": row["agent"], "project": None if hide_project else row["project"],
                "task_name": json.loads(row["request"])["task_name"], "status": row["status"],
                "created_at": row["created"], "started_at": row["started"],
                "elapsed_seconds": round((row["ended"] or time.time()) - (row["started"] or row["created"]), 3),
                "progress": row["progress"], "error": result.get("error")}

    def listing(self, agent_id=None, project=None, status=None, limit=100):
        conditions, args = [], []
        for col, val in (("agent", agent_id), ("project", project), ("status", status)):
            if val is not None:
                conditions.append(col + "=?")
                args.append(val)
        query = "SELECT * FROM tasks" + (" WHERE " + " AND ".join(conditions) if conditions else "")
        with self.db() as db:
            return [self.summary(r) for r in db.execute(query + " ORDER BY created DESC LIMIT ?", (*args, limit))]

    def pending(self):
        with self.db() as db:
            return list(db.execute("SELECT id,agent,request FROM tasks WHERE status='queued' ORDER BY created"))

    def claim(self, ident):
        with self.db() as db:
            return db.execute("UPDATE tasks SET status='running',started=?,progress='Checking provider' "
                              "WHERE id=? AND status='queued'", (time.time(), ident)).rowcount == 1

    def checkpoint(self, ident, workspace):
        with self.db() as db:
            db.execute("UPDATE tasks SET workspace=? WHERE id=?", (json.dumps(workspace), ident))

    def progress(self, ident, note):
        with self.db() as db:
            db.execute("UPDATE tasks SET progress=? WHERE id=?", (note, ident))

    def finish(self, ident, state, result):
        result = redact(result)
        with self.db() as db:
            db.execute("UPDATE tasks SET status=?,ended=?,progress=?,result=?,session=? WHERE id=? AND status='running'",
                       (state, time.time(), state, json.dumps(result), result.get("session_id"), ident))

    def interrupt(self):
        error = {"error": {"kind": "interrupted", "message": "Worker stopped during execution. Task was not replayed."}}
        with self.db() as db:
            db.execute("UPDATE tasks SET status='interrupted',ended=?,progress='Worker restarted',result=? "
                       "WHERE status='running'", (time.time(), json.dumps(error)))

    def cancel(self, ident):
        with self.db() as db:
            db.execute("UPDATE tasks SET cancel=1 WHERE id=? AND status IN ('running','queued')", (ident,))
            db.execute("UPDATE tasks SET status='cancelled',ended=?,progress='Cancelled before execution' "
                       "WHERE id=? AND status='queued'", (time.time(), ident))
        return self.summary(self.row(ident))

    def previous(self, agent, session):
        with self.db() as db:
            row = db.execute("SELECT * FROM tasks WHERE agent=? AND session=? AND status='completed' "
                             "ORDER BY ended DESC LIMIT 1", (agent, session)).fetchone()
        if row is None:
            raise ValueError("No completed bridge task owns this agent and session")
        return json.loads(row["request"])
