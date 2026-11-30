"""Memoria persistente de la agencia por cuenta publicitaria (SQLite, librería estándar).

Guarda ejecuciones del autopiloto, acciones aplicadas, iteraciones creadas, propuestas pendientes/aprobadas y
aprendizajes. Permite idempotencia (no repetir el mismo día), periodos de enfriamiento (48 h entre subidas,
tope de iteraciones por anuncio) y una bandeja de aprobaciones con trazabilidad (quién, cuándo).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (run_key TEXT PRIMARY KEY, account_id TEXT, day TEXT, started TEXT, finished TEXT,
    executed INTEGER, status TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS actions (id INTEGER PRIMARY KEY AUTOINCREMENT, run_key TEXT, day TEXT, type TEXT,
    object_id TEXT, object_name TEXT, result TEXT, detail TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS iterations (id INTEGER PRIMARY KEY AUTOINCREMENT, source_ad_id TEXT, created_ad_id TEXT,
    creative_id TEXT, adset_id TEXT, name TEXT UNIQUE, hook TEXT, day TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY, day TEXT, type TEXT, object_id TEXT, object_name TEXT,
    payload TEXT, status TEXT, decided_by TEXT, decided_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS learnings (id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, kind TEXT, subject TEXT,
    detail TEXT, at TEXT);
"""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def default_path(account_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_]", "_", account_id or "sin_cuenta")
    return config.STATE_DIR / f"{safe}.db"


class StateStore:
    def __init__(self, account_id: str, path: str | Path | None = None):
        self.account_id = account_id
        self.path = Path(path) if path else default_path(account_id)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------------ bloqueo de ejecución
    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """Impide dos autopilotos simultáneos sobre la misma cuenta (fcntl en Unix; sin bloqueo en Windows)."""
        lock_path = self.path.with_suffix(".lock")
        fh = open(lock_path, "w")
        try:
            try:
                import fcntl
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise RuntimeError(f"Ya hay un autopiloto ejecutándose para {self.account_id}") from None
            except ImportError:
                pass
            yield
        finally:
            fh.close()

    # ------------------------------------------------------------------ ejecuciones
    def run_done_today(self, day: str) -> bool:
        row = self.db.execute("SELECT 1 FROM runs WHERE account_id=? AND day=? AND executed=1 AND status='ok'",
                              (self.account_id, day)).fetchone()
        return row is not None

    def start_run(self, day: str, executed: bool) -> str:
        import uuid
        key = f"{self.account_id}:{day}:{_now()}:{uuid.uuid4().hex[:8]}"
        self.db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)",
                        (key, self.account_id, day, _now(), None, int(executed), "running", None))
        return key

    def finish_run(self, key: str, status: str, summary: dict[str, Any]) -> None:
        self.db.execute("UPDATE runs SET finished=?, status=?, summary=? WHERE run_key=?",
                        (_now(), status, json.dumps(summary, ensure_ascii=False, default=str), key))

    def record_action(self, run_key: str, day: str, typ: str, object_id: str, name: str, result: str,
                      detail: dict | None = None) -> None:
        self.db.execute("INSERT INTO actions (run_key, day, type, object_id, object_name, result, detail, at) "
                        "VALUES (?,?,?,?,?,?,?,?)", (run_key, day, typ, object_id, name, result,
                                                    json.dumps(detail or {}, ensure_ascii=False, default=str), _now()))

    def history(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT day, type, object_id, object_name, result, at FROM actions ORDER BY id DESC "
                               "LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ iteraciones
    def record_iteration(self, source_ad_id: str, created: dict[str, str], name: str, hook: str, day: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO iterations (source_ad_id, created_ad_id, creative_id, adset_id, name, "
                        "hook, day, at) VALUES (?,?,?,?,?,?,?,?)",
                        (source_ad_id, created.get("ad_id"), created.get("creative_id"), created.get("adset_id"),
                         name, hook, day, _now()))

    def iteration_stats(self, source_ad_id: str, within_days: int, today: dt.date) -> dict[str, Any]:
        since = (today - dt.timedelta(days=within_days)).isoformat()
        rows = self.db.execute("SELECT day, hook, name FROM iterations WHERE source_ad_id=? AND day>=? ORDER BY day DESC",
                               (source_ad_id, since)).fetchall()
        last = self.db.execute("SELECT MAX(day) AS d FROM iterations WHERE source_ad_id=?", (source_ad_id,)).fetchone()
        used = {r["hook"] for r in self.db.execute("SELECT hook FROM iterations WHERE source_ad_id=?", (source_ad_id,))}
        return {"open": len(rows), "last_day": last["d"] if last else None, "used_hooks": used}

    def name_exists(self, name: str) -> bool:
        return self.db.execute("SELECT 1 FROM iterations WHERE name=?", (name,)).fetchone() is not None

    # ------------------------------------------------------------------ propuestas / aprobaciones
    @staticmethod
    def proposal_id(typ: str, object_id: str, day: str) -> str:
        return hashlib.sha256(f"{typ}|{object_id}|{day}".encode()).hexdigest()[:12]

    def add_proposal(self, day: str, typ: str, object_id: str, name: str, payload: dict[str, Any]) -> tuple[str, bool]:
        """Añade si no hay ya una pendiente para el mismo objeto y tipo. Devuelve (id, creada)."""
        existing = self.db.execute("SELECT id FROM proposals WHERE type=? AND object_id=? AND status='pending'",
                                   (typ, object_id)).fetchone()
        if existing:
            return existing["id"], False
        pid = self.proposal_id(typ, object_id, day)
        self.db.execute("INSERT OR IGNORE INTO proposals VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (pid, day, typ, object_id, name, json.dumps(payload, ensure_ascii=False, default=str),
                         "pending", None, None, None))
        return pid, True

    def proposals(self, status: str | None = "pending", limit: int = 200) -> list[dict[str, Any]]:
        q = "SELECT * FROM proposals" + (" WHERE status=?" if status else "") + " ORDER BY day DESC, id LIMIT ?"
        rows = self.db.execute(q, ((status, limit) if status else (limit,))).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d["payload"] or "{}")
            out.append(d)
        return out

    def decide_proposal(self, pid: str, decision: str, by: str, note: str = "") -> dict[str, Any]:
        if decision not in ("approved", "rejected", "postponed"):
            raise ValueError("decision debe ser approved, rejected o postponed")
        if not by.strip():
            raise ValueError("Indica quién decide (trazabilidad)")
        row = self.db.execute("SELECT status FROM proposals WHERE id=?", (pid,)).fetchone()
        if not row:
            raise ValueError(f"Propuesta {pid} no encontrada")
        if row["status"] != "pending":
            raise ValueError(f"La propuesta {pid} ya está {row['status']}")
        self.db.execute("UPDATE proposals SET status=?, decided_by=?, decided_at=?, note=? WHERE id=?",
                        (decision, by.strip()[:80], _now(), note[:500], pid))
        return dict(self.db.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone())

    def last_approved(self, typ: str, object_id: str) -> str | None:
        row = self.db.execute("SELECT MAX(decided_at) AS d FROM proposals WHERE type=? AND object_id=? AND "
                              "status='approved'", (typ, object_id)).fetchone()
        return row["d"] if row else None

    def expire_old(self, today: dt.date, days: int = 7) -> int:
        cutoff = (today - dt.timedelta(days=days)).isoformat()
        cur = self.db.execute("UPDATE proposals SET status='expired' WHERE status='pending' AND day<?", (cutoff,))
        return cur.rowcount

    # ------------------------------------------------------------------ aprendizajes
    def learn(self, day: str, kind: str, subject: str, detail: dict[str, Any]) -> None:
        self.db.execute("INSERT INTO learnings (day, kind, subject, detail, at) VALUES (?,?,?,?,?)",
                        (day, kind, subject, json.dumps(detail, ensure_ascii=False, default=str), _now()))

    def learnings(self, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        q = "SELECT * FROM learnings" + (" WHERE kind=?" if kind else "") + " ORDER BY id DESC LIMIT ?"
        rows = self.db.execute(q, ((kind, limit) if kind else (limit,))).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in rows]
