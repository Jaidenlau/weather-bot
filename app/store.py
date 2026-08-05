"""Lightweight SQLite store for alerts, approvals, and trades.

Every alert, approval decision, and (paper or live) trade is logged here
so there's an auditable trail — a hard requirement from the build doc.

Also holds *pending approvals*: when we send a Telegram alert we create a
pending record with a short token and an expiry. Approve/Skip callbacks
look it up here, and the scheduler expires stale ones.

Note: Railway's filesystem is ephemeral, so this DB resets on redeploy.
That's fine for v1 (it's an audit/scratch log, not the source of truth).
Set DB_PATH via env if you later attach a volume.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import sqlite3
from dataclasses import dataclass
from pathlib import Path

DB_PATH = os.environ.get("DB_PATH", "bot.db")


def _utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


@dataclass
class PendingApproval:
    token: str
    market_id: str
    question: str
    side: str
    price: float
    size_usd: float
    outcome_token_id: str | None
    created_at: str
    expires_at: str
    status: str  # pending | approved | skipped | expired | executed


class Store:
    def __init__(self, path: str = DB_PATH):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    token TEXT PRIMARY KEY,
                    market_id TEXT,
                    question TEXT,
                    side TEXT,
                    price REAL,
                    size_usd REAL,
                    outcome_token_id TEXT,
                    created_at TEXT,
                    expires_at TEXT,
                    status TEXT
                );
                """
            )

    # ── audit log ────────────────────────────────────────────
    def log(self, kind: str, payload: dict) -> None:
        with self._conn() as c:
            c.execute(
                "INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)",
                (_utcnow(), kind, json.dumps(payload, default=str)),
            )

    def recent_events(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT ts, kind, payload FROM events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"ts": r["ts"], "kind": r["kind"], "payload": json.loads(r["payload"])}
            for r in rows
        ]

    # ── pending approvals ────────────────────────────────────
    def create_approval(
        self,
        *,
        market_id: str,
        question: str,
        side: str,
        price: float,
        size_usd: float,
        outcome_token_id: str | None,
        timeout_sec: int,
    ) -> PendingApproval:
        token = secrets.token_urlsafe(12)
        now = dt.datetime.now(dt.timezone.utc)
        expires = now + dt.timedelta(seconds=timeout_sec)
        pa = PendingApproval(
            token=token,
            market_id=market_id,
            question=question,
            side=side,
            price=price,
            size_usd=size_usd,
            outcome_token_id=outcome_token_id,
            created_at=now.isoformat(),
            expires_at=expires.isoformat(),
            status="pending",
        )
        with self._conn() as c:
            c.execute(
                """INSERT INTO approvals
                   (token, market_id, question, side, price, size_usd,
                    outcome_token_id, created_at, expires_at, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    pa.token, pa.market_id, pa.question, pa.side, pa.price,
                    pa.size_usd, pa.outcome_token_id, pa.created_at,
                    pa.expires_at, pa.status,
                ),
            )
        return pa

    def get_approval(self, token: str) -> PendingApproval | None:
        with self._conn() as c:
            r = c.execute(
                "SELECT * FROM approvals WHERE token = ?", (token,)
            ).fetchone()
        if not r:
            return None
        return PendingApproval(**{k: r[k] for k in r.keys()})

    def set_approval_status(self, token: str, status: str) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE approvals SET status = ? WHERE token = ?", (status, token)
            )

    def has_open_approval_for_market(self, market_id: str) -> bool:
        with self._conn() as c:
            r = c.execute(
                "SELECT COUNT(*) AS n FROM approvals "
                "WHERE market_id = ? AND status = 'pending'",
                (market_id,),
            ).fetchone()
        return bool(r["n"])

    def expire_stale(self) -> int:
        now = _utcnow()
        with self._conn() as c:
            cur = c.execute(
                "UPDATE approvals SET status = 'expired' "
                "WHERE status = 'pending' AND expires_at < ?",
                (now,),
            )
            return cur.rowcount

    def is_expired(self, pa: PendingApproval) -> bool:
        return dt.datetime.fromisoformat(pa.expires_at) < dt.datetime.now(
            dt.timezone.utc
        )
