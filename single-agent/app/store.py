"""SQLite persistence for single-agent runs, incremental events, sessions, nonces, and FTS5 wiki."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SingleAgentStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._fts_available = False
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS runs (
                        run_id TEXT PRIMARY KEY,
                        idempotency_key TEXT UNIQUE,
                        trace_id TEXT NOT NULL DEFAULT '',
                        profile TEXT NOT NULL,
                        session_key TEXT,
                        acp_session_id TEXT,
                        prompt TEXT NOT NULL,
                        context_json TEXT NOT NULL DEFAULT '{}',
                        output_schema_json TEXT NOT NULL DEFAULT '{}',
                        memory_mode TEXT NOT NULL DEFAULT 'read_only',
                        timeout_sec INTEGER NOT NULL DEFAULT 180,
                        status TEXT NOT NULL,
                        result_text TEXT,
                        structured_output_json TEXT,
                        usage_json TEXT,
                        error_code TEXT,
                        error_message TEXT,
                        last_seq INTEGER NOT NULL DEFAULT 0,
                        duration_ms INTEGER,
                        created_at TEXT NOT NULL,
                        started_at TEXT,
                        finished_at TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_runs_status_created ON runs(status, created_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_runs_session_key ON runs(session_key, created_at DESC);

                    CREATE TABLE IF NOT EXISTS run_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL,
                        seq INTEGER NOT NULL,
                        event TEXT NOT NULL,
                        data_json TEXT NOT NULL DEFAULT '{}',
                        ts TEXT NOT NULL,
                        UNIQUE(run_id, seq),
                        FOREIGN KEY(run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_run_events_lookup ON run_events(run_id, seq);

                    CREATE TABLE IF NOT EXISTS sessions (
                        session_key TEXT PRIMARY KEY,
                        profile TEXT NOT NULL,
                        last_acp_session_id TEXT,
                        turn_count INTEGER NOT NULL DEFAULT 0,
                        last_prompt_preview TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS replay_nonces (
                        nonce TEXT PRIMARY KEY,
                        expires_at INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS wiki_files (
                        rel_path TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        category TEXT NOT NULL,
                        mtime_ns INTEGER NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        summary TEXT NOT NULL DEFAULT ''
                    );
                    """
                )
                try:
                    conn.execute(
                        """
                        CREATE VIRTUAL TABLE IF NOT EXISTS wiki_fts USING fts5(
                            rel_path UNINDEXED,
                            title,
                            category,
                            body,
                            tokenize='unicode61'
                        )
                        """
                    )
                    self._fts_available = True
                except sqlite3.OperationalError:
                    self._fts_available = False
                conn.commit()
            finally:
                conn.close()

    # ---------- Nonce anti-replay ----------

    def consume_nonce(self, nonce: str, now_ts: int, ttl_sec: int = 120) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM replay_nonces WHERE expires_at < ?", (now_ts,))
                existing = conn.execute("SELECT 1 FROM replay_nonces WHERE nonce = ?", (nonce,)).fetchone()
                if existing:
                    return False
                conn.execute(
                    "INSERT INTO replay_nonces (nonce, expires_at) VALUES (?, ?)",
                    (nonce, now_ts + ttl_sec),
                )
                conn.commit()
                return True
            finally:
                conn.close()

    # ---------- Runs & Events ----------

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "run_id": row["run_id"],
            "idempotency_key": row["idempotency_key"],
            "trace_id": row["trace_id"],
            "profile": row["profile"],
            "session_key": row["session_key"],
            "acp_session_id": row["acp_session_id"],
            "prompt": row["prompt"],
            "context": json.loads(row["context_json"] or "{}"),
            "output_schema": json.loads(row["output_schema_json"] or "{}"),
            "memory_mode": row["memory_mode"],
            "timeout_sec": row["timeout_sec"],
            "status": row["status"],
            "result_text": row["result_text"],
            "structured_output": (
                json.loads(row["structured_output_json"])
                if row["structured_output_json"] is not None
                else None
            ),
            "usage": json.loads(row["usage_json"] or "{}") if row["usage_json"] else {},
            "error_code": row["error_code"],
            "error_message": row["error_message"],
            "last_seq": row["last_seq"],
            "duration_ms": row["duration_ms"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }

    def get_run_by_idempotency(self, idem_key: str) -> Optional[Dict[str, Any]]:
        if not idem_key:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM runs WHERE idempotency_key = ?",
                    (idem_key,),
                ).fetchone()
                return self._row_to_run(row) if row else None
            finally:
                conn.close()

    def insert_run(self, record: Dict[str, Any]) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO runs (
                        run_id, idempotency_key, trace_id, profile, session_key,
                        acp_session_id, prompt, context_json, output_schema_json,
                        memory_mode, timeout_sec, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record["run_id"],
                        record.get("idempotency_key"),
                        record.get("trace_id", ""),
                        record["profile"],
                        record.get("session_key"),
                        record.get("acp_session_id"),
                        record["prompt"],
                        json.dumps(record.get("context") or {}, ensure_ascii=False),
                        json.dumps(record.get("output_schema") or {}, ensure_ascii=False),
                        record.get("memory_mode", "read_only"),
                        int(record.get("timeout_sec") or 180),
                        record["status"],
                        record["created_at"],
                    ),
                )
                if record.get("session_key"):
                    skey = record["session_key"]
                    now = record["created_at"]
                    preview = record["prompt"].strip().splitlines()[0][:140] if record["prompt"].strip() else ""
                    conn.execute(
                        """
                        INSERT INTO sessions (session_key, profile, turn_count, last_prompt_preview, created_at, updated_at)
                        VALUES (?, ?, 1, ?, ?, ?)
                        ON CONFLICT(session_key) DO UPDATE SET
                            turn_count = sessions.turn_count + 1,
                            last_prompt_preview = excluded.last_prompt_preview,
                            updated_at = excluded.updated_at
                        """,
                        (skey, record["profile"], preview, now, now),
                    )
                conn.commit()
            finally:
                conn.close()

    def update_run(self, run_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed_json = {
            "context": "context_json",
            "output_schema": "output_schema_json",
            "structured_output": "structured_output_json",
            "usage": "usage_json",
        }
        allowed_direct = {
            "acp_session_id",
            "status",
            "result_text",
            "error_code",
            "error_message",
            "last_seq",
            "duration_ms",
            "started_at",
            "finished_at",
        }
        sets: List[str] = []
        params: List[Any] = []
        for k, v in fields.items():
            if k in allowed_json:
                sets.append(f"{allowed_json[k]} = ?")
                params.append(None if v is None else json.dumps(v, ensure_ascii=False))
            elif k in allowed_direct:
                sets.append(f"{k} = ?")
                params.append(v)
        if not sets:
            return self.get_run(run_id)
        params.append(run_id)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id = ?", params)
                row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                conn.commit()
                return self._row_to_run(row) if row else None
            finally:
                conn.close()

    def append_run_event(self, run_id: str, event: str, data: Dict[str, Any]) -> Dict[str, Any]:
        ts = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM run_events WHERE run_id = ?", (run_id,)).fetchone()
                next_seq = int(row["m"] if row else 0) + 1
                conn.execute(
                    "INSERT INTO run_events (run_id, seq, event, data_json, ts) VALUES (?, ?, ?, ?, ?)",
                    (run_id, next_seq, event, json.dumps(data, ensure_ascii=False), ts),
                )
                conn.execute("UPDATE runs SET last_seq = ? WHERE run_id = ?", (next_seq, run_id))
                conn.commit()
                return {"seq": next_seq, "event": event, "data": data, "ts": ts}
            finally:
                conn.close()

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                return self._row_to_run(row) if row else None
            finally:
                conn.close()

    def get_run_events(self, run_id: str, after_seq: int = 0, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT seq, event, data_json, ts FROM run_events WHERE run_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?",
                    (run_id, max(0, int(after_seq)), max(1, min(1000, int(limit)))),
                ).fetchall()
                return [
                    {
                        "seq": r["seq"],
                        "event": r["event"],
                        "data": json.loads(r["data_json"] or "{}"),
                        "ts": r["ts"],
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    def list_runs(
        self,
        *,
        status: Optional[str] = None,
        session_key: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        where: List[str] = []
        params: List[Any] = []
        if status:
            where.append("status = ?")
            params.append(status.strip())
        if session_key:
            where.append("session_key = ?")
            params.append(session_key.strip())
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        lim = max(1, min(200, int(limit)))
        off = max(0, int(offset))
        with self._lock:
            conn = self._connect()
            try:
                total = int(conn.execute(f"SELECT COUNT(*) FROM runs {clause}", params).fetchone()[0])
                rows = conn.execute(
                    f"SELECT * FROM runs {clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    [*params, lim, off],
                ).fetchall()
                return {
                    "total": total,
                    "limit": lim,
                    "offset": off,
                    "items": [self._row_to_run(r) for r in rows],
                }
            finally:
                conn.close()

    # ---------- Sessions ----------

    def update_session_acp_id(self, session_key: str, acp_session_id: str) -> None:
        if not session_key or not acp_session_id:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE sessions SET last_acp_session_id = ?, updated_at = ? WHERE session_key = ?",
                    (acp_session_id, _now_iso(), session_key),
                )
                conn.commit()
            finally:
                conn.close()

    def list_sessions(self, limit: int = 50, offset: int = 0) -> Dict[str, Any]:
        lim = max(1, min(200, int(limit)))
        off = max(0, int(offset))
        with self._lock:
            conn = self._connect()
            try:
                total = int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
                rows = conn.execute(
                    "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                    (lim, off),
                ).fetchall()
                return {
                    "total": total,
                    "items": [dict(r) for r in rows],
                }
            finally:
                conn.close()

    def get_session(self, session_key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM sessions WHERE session_key = ?", (session_key,)).fetchone()
                if not row:
                    return None
                runs = conn.execute(
                    "SELECT * FROM runs WHERE session_key = ? ORDER BY created_at ASC",
                    (session_key,),
                ).fetchall()
                return {
                    **dict(row),
                    "runs": [self._row_to_run(r) for r in runs],
                }
            finally:
                conn.close()

    def get_recent_session_turns(self, session_key: str, limit: int = 6) -> List[Dict[str, str]]:
        if not session_key:
            return []
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT prompt, result_text, status
                    FROM runs
                    WHERE session_key = ? AND status = 'succeeded' AND result_text IS NOT NULL
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (session_key, max(1, limit)),
                ).fetchall()
                out = [
                    {"prompt": r["prompt"], "result_text": r["result_text"] or ""}
                    for r in reversed(rows)
                ]
                return out
            finally:
                conn.close()

    # ---------- Wiki FTS5 Index ----------

    def sync_wiki_documents(self, docs: List[Dict[str, Any]]) -> None:
        """Synchronize local llm-wiki markdown files into SQLite metadata & FTS5 index."""
        with self._lock:
            conn = self._connect()
            try:
                existing = {
                    r["rel_path"]: r["mtime_ns"]
                    for r in conn.execute("SELECT rel_path, mtime_ns FROM wiki_files").fetchall()
                }
                current_paths = {d["rel_path"] for d in docs}
                removed = [p for p in existing if p not in current_paths]
                for p in removed:
                    conn.execute("DELETE FROM wiki_files WHERE rel_path = ?", (p,))
                    if self._fts_available:
                        conn.execute("DELETE FROM wiki_fts WHERE rel_path = ?", (p,))

                for doc in docs:
                    rp = doc["rel_path"]
                    if existing.get(rp) == doc["mtime_ns"]:
                        continue
                    conn.execute(
                        """
                        INSERT INTO wiki_files (rel_path, title, category, mtime_ns, size_bytes, summary)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(rel_path) DO UPDATE SET
                            title = excluded.title,
                            category = excluded.category,
                            mtime_ns = excluded.mtime_ns,
                            size_bytes = excluded.size_bytes,
                            summary = excluded.summary
                        """,
                        (rp, doc["title"], doc["category"], doc["mtime_ns"], doc["size_bytes"], doc["summary"]),
                    )
                    if self._fts_available:
                        conn.execute("DELETE FROM wiki_fts WHERE rel_path = ?", (rp,))
                        conn.execute(
                            "INSERT INTO wiki_fts (rel_path, title, category, body) VALUES (?, ?, ?, ?)",
                            (rp, doc["title"], doc["category"], doc["body"]),
                        )
                conn.commit()
            finally:
                conn.close()

    def list_wiki_metadata(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if category:
                    rows = conn.execute(
                        "SELECT rel_path, title, category, size_bytes, summary FROM wiki_files WHERE category = ? ORDER BY rel_path ASC",
                        (category,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT rel_path, title, category, size_bytes, summary FROM wiki_files ORDER BY rel_path ASC"
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def search_wiki_fts(self, query: str, top_k: int = 8) -> List[Dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return self.list_wiki_metadata()[:top_k]
        tokens = [t.strip() for t in q.replace('"', " ").split() if t.strip()]
        if not tokens:
            return []
        with self._lock:
            conn = self._connect()
            try:
                if self._fts_available:
                    # Quote each token safely for FTS5 MATCH OR query
                    fts_expr = " OR ".join('"' + tok.replace('"', '""') + '"' for tok in tokens[:8])
                    try:
                        rows = conn.execute(
                            """
                            SELECT f.rel_path, f.title, f.category,
                                   snippet(wiki_fts, 3, '', '', '...', 32) AS snippet,
                                   bm25(wiki_fts) AS rank_score
                            FROM wiki_fts
                            JOIN wiki_files f ON f.rel_path = wiki_fts.rel_path
                            WHERE wiki_fts MATCH ?
                            ORDER BY rank_score ASC
                            LIMIT ?
                            """,
                            (fts_expr, max(1, min(50, int(top_k)))),
                        ).fetchall()
                        if rows:
                            return [
                                {
                                    "ref": r["rel_path"],
                                    "title": r["title"],
                                    "category": r["category"],
                                    "snippet": r["snippet"],
                                    "score": round(max(0.01, 1.0 / (1.0 + abs(float(r["rank_score"] or 0.0)))), 3),
                                }
                                for r in rows
                            ]
                    except sqlite3.OperationalError:
                        pass

                # Substring fallback for CJK phrases without spaces or non-FTS builds
                like_pat = f"%{q}%"
                rows = conn.execute(
                    """
                    SELECT rel_path, title, category, summary
                    FROM wiki_files
                    WHERE title LIKE ? OR summary LIKE ? OR rel_path LIKE ?
                    ORDER BY rel_path ASC LIMIT ?
                    """,
                    (like_pat, like_pat, like_pat, max(1, min(50, int(top_k)))),
                ).fetchall()
                return [
                    {
                        "ref": r["rel_path"],
                        "title": r["title"],
                        "category": r["category"],
                        "snippet": r["summary"],
                        "score": 0.5,
                    }
                    for r in rows
                ]
            finally:
                conn.close()
