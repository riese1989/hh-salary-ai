import os
import sqlite3
import threading

from .model import Vacancy


class Store:
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self._lock = threading.Lock()
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS seen_vacancies (
                dedup_key TEXT PRIMARY KEY,
                source TEXT,
                title TEXT,
                company TEXT,
                url TEXT,
                score INTEGER,
                first_seen TEXT,
                sent_at TEXT
            )"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT,
                finished_at TEXT,
                stats TEXT
            )"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS viewed_vacancies (
                dedup_key TEXT PRIMARY KEY,
                viewed_at TEXT
            )"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS vacancy_statuses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dedup_key TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        self.conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_vacancy_statuses_key
               ON vacancy_statuses (dedup_key, id)"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS vacancy_interviews (
                dedup_key TEXT PRIMARY KEY,
                url TEXT,
                scheduled_at TEXT,
                notes TEXT,
                updated_at TEXT
            )"""
        )
        self.conn.commit()

    def is_seen(self, dedup_key: str) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "SELECT 1 FROM seen_vacancies WHERE dedup_key = ?", (dedup_key,)
            )
            return cur.fetchone() is not None

    def mark_seen(self, v: Vacancy, score: int) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT OR IGNORE INTO seen_vacancies
                   (dedup_key, source, title, company, url, score, first_seen, sent_at)
                   VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))""",
                (v.dedup_key(), v.source, v.title, v.company, v.url, score),
            )
            self.conn.commit()

    def mark_viewed(self, dedup_key: str) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO viewed_vacancies (dedup_key, viewed_at) VALUES (?, datetime('now'))",
                (dedup_key,),
            )
            self.conn.commit()

    def is_viewed(self, dedup_key: str) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "SELECT 1 FROM viewed_vacancies WHERE dedup_key = ?", (dedup_key,)
            )
            return cur.fetchone() is not None

    def viewed_keys(self) -> set[str]:
        with self._lock:
            cur = self.conn.execute("SELECT dedup_key FROM viewed_vacancies")
            return {row[0] for row in cur.fetchall()}

    def set_status(self, dedup_key: str, status: str) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO vacancy_statuses (dedup_key, status, created_at) "
                "VALUES (?, ?, datetime('now', 'localtime'))",
                (dedup_key, status),
            )
            self.conn.commit()

    def current_status(self, dedup_key: str) -> str | None:
        with self._lock:
            cur = self.conn.execute(
                "SELECT status FROM vacancy_statuses WHERE dedup_key = ? ORDER BY id DESC LIMIT 1",
                (dedup_key,),
            )
            row = cur.fetchone()
            return row[0] if row else None

    def current_statuses(self) -> dict[str, str]:
        with self._lock:
            cur = self.conn.execute(
                """SELECT vs.dedup_key, vs.status
                   FROM vacancy_statuses vs
                   JOIN (SELECT dedup_key, MAX(id) AS mid FROM vacancy_statuses GROUP BY dedup_key) m
                     ON vs.id = m.mid"""
            )
            return {row[0]: row[1] for row in cur.fetchall()}

    def status_history(self, dedup_key: str) -> list[dict]:
        with self._lock:
            cur = self.conn.execute(
                "SELECT status, created_at FROM vacancy_statuses WHERE dedup_key = ? ORDER BY id ASC",
                (dedup_key,),
            )
            return [{"status": row[0], "created_at": row[1]} for row in cur.fetchall()]

    def status_info(self, dedup_key: str) -> dict:
        from .statuses import DEFAULT_STATUS

        return {
            "status": self.current_status(dedup_key) or DEFAULT_STATUS,
            "history": self.status_history(dedup_key),
        }

    def get_interview(self, dedup_key: str) -> dict:
        with self._lock:
            cur = self.conn.execute(
                "SELECT url, scheduled_at, notes FROM vacancy_interviews WHERE dedup_key = ?",
                (dedup_key,),
            )
            row = cur.fetchone()
            if not row:
                return {"url": "", "scheduled_at": "", "notes": ""}
            return {"url": row[0] or "", "scheduled_at": row[1] or "", "notes": row[2] or ""}

    def save_interview(self, dedup_key: str, url: str, scheduled_at: str) -> dict:
        with self._lock:
            self.conn.execute(
                """INSERT INTO vacancy_interviews (dedup_key, url, scheduled_at, notes, updated_at)
                   VALUES (?, ?, ?, '', datetime('now', 'localtime'))
                   ON CONFLICT(dedup_key) DO UPDATE SET
                     url = excluded.url,
                     scheduled_at = excluded.scheduled_at,
                     updated_at = excluded.updated_at""",
                (dedup_key, url or "", scheduled_at or ""),
            )
            self.conn.commit()
        return self.get_interview(dedup_key)

    def save_notes(self, dedup_key: str, notes: str) -> dict:
        with self._lock:
            self.conn.execute(
                """INSERT INTO vacancy_interviews (dedup_key, url, scheduled_at, notes, updated_at)
                   VALUES (?, '', '', ?, datetime('now', 'localtime'))
                   ON CONFLICT(dedup_key) DO UPDATE SET
                     notes = excluded.notes,
                     updated_at = excluded.updated_at""",
                (dedup_key, notes or ""),
            )
            self.conn.commit()
        return self.get_interview(dedup_key)

    def close(self) -> None:
        with self._lock:
            self.conn.close()
