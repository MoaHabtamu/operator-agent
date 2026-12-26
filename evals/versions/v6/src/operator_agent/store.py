"""Everything that must survive a restart, in one SQLite file: runs, events, agent transcripts, actions and memory."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, input TEXT NOT NULL, answer TEXT NOT NULL, state TEXT NOT NULL,
  virtual_now TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, event_id TEXT NOT NULL,
  kind TEXT NOT NULL, virtual_now TEXT NOT NULL, payload TEXT NOT NULL, natural_key TEXT NOT NULL, subject TEXT NOT NULL,
  status TEXT NOT NULL, epoch INTEGER NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0, summary TEXT NOT NULL DEFAULT '',
  answer TEXT, created_at TEXT NOT NULL, UNIQUE(run_id, event_id));
CREATE TABLE IF NOT EXISTS agent_runs(id TEXT PRIMARY KEY, run_id TEXT NOT NULL, event_seq INTEGER NOT NULL, agent TEXT NOT NULL,
  subject TEXT NOT NULL, status TEXT NOT NULL, messages TEXT NOT NULL, result TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS actions(key TEXT PRIMARY KEY, num INTEGER NOT NULL, run_id TEXT NOT NULL, event_seq INTEGER NOT NULL,
  agent TEXT NOT NULL, kind TEXT NOT NULL, tool TEXT NOT NULL, args TEXT NOT NULL, subject TEXT NOT NULL, tier TEXT NOT NULL,
  status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', result TEXT, approval_id TEXT, facts_version INTEGER NOT NULL,
  virtual_now TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memory(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, scope TEXT NOT NULL,
  subject TEXT NOT NULL, key TEXT NOT NULL, value TEXT, source TEXT NOT NULL, virtual_now TEXT NOT NULL, written_at TEXT NOT NULL,
  replaced_by INTEGER, forgotten_at TEXT);
CREATE INDEX IF NOT EXISTS memory_live ON memory(run_id, scope, subject, key) WHERE replaced_by IS NULL;
CREATE TABLE IF NOT EXISTS aliases(run_id TEXT NOT NULL, alias TEXT NOT NULL, subject TEXT NOT NULL, PRIMARY KEY(run_id, alias));
CREATE TABLE IF NOT EXISTS stops(run_id TEXT NOT NULL, stop_id TEXT NOT NULL, answer TEXT NOT NULL, PRIMARY KEY(run_id, stop_id));
CREATE TABLE IF NOT EXISTS model_calls(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, event_seq INTEGER NOT NULL,
  agent TEXT NOT NULL, subject TEXT NOT NULL, model TEXT NOT NULL, input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
  cost_usd REAL NOT NULL, virtual_day TEXT NOT NULL, at TEXT NOT NULL);
"""
GONE = 0  # `replaced_by` of an entry that was removed rather than replaced


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path, isolation_level=None)
        os.chmod(path, 0o600)  # it holds the run's access token
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)

    def rows(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        return self.db.execute(sql, args).fetchall()

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        return self.db.execute(sql, args).fetchone()

    def run(self, sql: str, *args: Any) -> int:
        return self.db.execute(sql, args).lastrowid or 0

    # Memory: an entry is never edited. A newer one replaces it and keeps its source and time.
    def put(self, run_id: str, scope: str, subject: str, key: str, value: Any, *, source: str, at: str) -> int:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        live = self.one(
            "SELECT id, value FROM memory WHERE run_id=? AND scope=? AND subject=? AND key=? AND replaced_by IS NULL",
            run_id, scope, subject, key,
        )
        if live and live["value"] == text:
            return int(live["id"])
        self.db.execute("BEGIN IMMEDIATE")
        try:
            new = self.run(
                "INSERT INTO memory(run_id,scope,subject,key,value,source,virtual_now,written_at) VALUES(?,?,?,?,?,?,?,?)",
                run_id, scope, subject, key, text, source, at, now(),
            )
            if live:
                self.run("UPDATE memory SET replaced_by=? WHERE id=?", new, live["id"])
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return new

    def drop(self, run_id: str, scope: str, subject: str, key: str, *, source: str, at: str) -> bool:
        """End an entry without a new value. A tombstone records who ended it and when."""
        live = self.one(
            "SELECT id FROM memory WHERE run_id=? AND scope=? AND subject=? AND key=? AND replaced_by IS NULL",
            run_id, scope, subject, key,
        )
        if not live:
            return False
        tomb = self.run(
            "INSERT INTO memory(run_id,scope,subject,key,value,source,virtual_now,written_at,replaced_by) VALUES(?,?,?,?,NULL,?,?,?,?)",
            run_id, scope, subject, key, source, at, now(), GONE,
        )
        self.run("UPDATE memory SET replaced_by=? WHERE id=?", tomb, live["id"])
        return True

    def memory(self, run_id: str, scope: str, subject: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM memory WHERE run_id=? AND scope=? AND replaced_by IS NULL AND forgotten_at IS NULL"
        found = self.rows(sql + (" AND subject=?" if subject is not None else "") + " ORDER BY id",
                          run_id, scope, *([subject] if subject is not None else []))
        return [{**dict(r), "value": json.loads(r["value"])} for r in found]

    def replaced(self, run_id: str, scope: str, subject: str) -> list[Any]:
        found = self.rows(
            "SELECT value FROM memory WHERE run_id=? AND scope=? AND subject=? AND replaced_by IS NOT NULL AND value IS NOT NULL",
            run_id, scope, subject,
        )
        return [json.loads(r["value"]) for r in found]

    def forget(self, run_id: str, subject: str) -> int:
        """Erase a person: what is remembered, what both sides wrote, and the transcripts of the work on them. What stays is that they
        opted out, so it can still be honoured, and that a message or order was sent, without its words, so that nothing is sent twice."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            count = self.db.execute(
                "UPDATE memory SET value='null', source='forgotten', forgotten_at=? "
                "WHERE run_id=? AND scope IN ('prospect','work') AND subject=? AND key!='opted_out' AND forgotten_at IS NULL",
                (now(), run_id, subject)).rowcount
            self.run("UPDATE events SET payload='{}', summary='' WHERE run_id=? AND subject=? AND status='done'", run_id, subject)
            self.run("UPDATE actions SET args='{}', result=NULL WHERE run_id=? AND subject=? AND status NOT IN ('held','retry','started')", run_id, subject)
            self.run("UPDATE agent_runs SET messages='[]', result='' WHERE run_id=? AND subject=? AND status='done'", run_id, subject)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return count

    def facts_version(self, run_id: str) -> int:
        row = self.one("SELECT COALESCE(MAX(id),0) v FROM memory WHERE run_id=? AND scope='business'", run_id)
        return int(row["v"]) if row else 0

    # People are known by several names (id, address, thread). All of them lead to one subject.
    def subject(self, run_id: str, names: list[str]) -> str:
        names = [n for n in dict.fromkeys(str(n).strip().lower() for n in names) if n]
        if not names:
            return ""
        marks = ",".join("?" * len(names))
        known = [r["subject"] for r in self.rows(
            f"SELECT DISTINCT subject FROM aliases WHERE run_id=? AND alias IN ({marks})", run_id, *names)]
        keep = known[0] if known else names[0]
        for other in known[1:]:  # two names turned out to be one person: move everything to the first
            for table in ("aliases", "events", "actions", "agent_runs"):
                self.run(f"UPDATE {table} SET subject=? WHERE run_id=? AND subject=?", keep, run_id, other)
            for row in self.memory(run_id, "prospect", other):
                if row["key"] not in {m["key"] for m in self.memory(run_id, "prospect", keep)}:
                    self.put(run_id, "prospect", keep, row["key"], row["value"], source=row["source"], at=row["virtual_now"])
            self.run("UPDATE memory SET subject=? WHERE run_id=? AND scope='work' AND subject=?", keep, run_id, other)
        for name in names:
            self.run("INSERT OR IGNORE INTO aliases VALUES(?,?,?)", run_id, name, keep)
        return keep

    def link(self, run_id: str, subject: str, names: list[str]) -> None:
        """Add names nobody has yet. A name that already leads to someone stays with them."""
        for name in {str(n).strip().lower() for n in names} - {""}:
            self.run("INSERT OR IGNORE INTO aliases VALUES(?,?,?)", run_id, name, subject)

    def addresses(self, run_id: str, names: list[str]) -> set[str]:
        """The mail addresses among these names and among everything they are known by."""
        found = {n.strip().lower() for n in names if "@" in n}
        for subject in {self.known(run_id, n) for n in names} - {""}:
            found |= {r["alias"] for r in self.rows("SELECT alias FROM aliases WHERE run_id=? AND subject=?", run_id, subject) if "@" in r["alias"]}
        return found

    def known(self, run_id: str, name: str) -> str:
        row = self.one("SELECT subject FROM aliases WHERE run_id=? AND alias=?", run_id, name.strip().lower())
        return row["subject"] if row else ""

    def opted_out(self, run_id: str, subject: str) -> bool:
        return any(m["key"] == "opted_out" for m in self.memory(run_id, "prospect", subject))

    def set_action(self, key: str, **fields: Any) -> None:
        fields["updated_at"] = now()
        self.run(f"UPDATE actions SET {','.join(f'{k}=?' for k in fields)} WHERE key=?", *fields.values(), key)

    def spent(self, run_id: str, agent: str | None = None, day: str | None = None) -> float:
        sql, args = "SELECT COALESCE(SUM(cost_usd),0) c FROM model_calls WHERE run_id=?", [run_id]
        if agent:
            sql, args = sql + " AND agent=?", [*args, agent]
        if day:
            sql, args = sql + " AND virtual_day=?", [*args, day]
        return float(self.one(sql, *args)["c"])


def export_memory(db: Path, run_id: str, folder: Path) -> None:
    """Memory as it stands now, one file for each scope, with what each entry replaced and where it came from."""
    folder.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        for scope in ("business", "prospect", "work"):
            entries = [{"id": r["id"], "subject": r["subject"], "key": r["key"], "value": json.loads(r["value"]) if r["value"] else None, "source": r["source"],
                        "virtual_now": r["virtual_now"], "state": "forgotten" if r["forgotten_at"] else "current" if r["replaced_by"] is None else "ended"
                        if r["replaced_by"] == GONE else f"replaced by {r['replaced_by']}"}
                       for r in con.execute("SELECT * FROM memory WHERE run_id=? AND scope=? ORDER BY subject, key, id", (run_id, scope))]
            (folder / f"{scope}.json").write_text(json.dumps(entries, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    finally:
        con.close()
