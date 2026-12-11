import json
import os
import sqlite3
import threading
from datetime import datetime

from .model import ScoreResult, Vacancy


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
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS vacancy_quiz (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dedup_key TEXT NOT NULL,
                question TEXT NOT NULL,
                options TEXT NOT NULL,
                correct INTEGER NOT NULL,
                explanation TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS saved_vacancies (
                dedup_key TEXT PRIMARY KEY,
                vacancy_json TEXT NOT NULL,
                score_json TEXT NOT NULL,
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

    def add_quiz_questions(self, dedup_key: str, questions: list[dict]) -> None:
        with self._lock:
            for q in questions:
                self.conn.execute(
                    """INSERT INTO vacancy_quiz
                       (dedup_key, question, options, correct, explanation, created_at)
                       VALUES (?, ?, ?, ?, ?, datetime('now', 'localtime'))""",
                    (
                        dedup_key,
                        q.get("question", ""),
                        json.dumps(q.get("options", []), ensure_ascii=False),
                        int(q.get("correct", 0)),
                        q.get("explanation", ""),
                    ),
                )
            self.conn.commit()

    def recent_quiz_questions(self, dedup_key: str, limit: int = 80) -> list[str]:
        with self._lock:
            cur = self.conn.execute(
                "SELECT question FROM vacancy_quiz WHERE dedup_key = ? ORDER BY id DESC LIMIT ?",
                (dedup_key, limit),
            )
            return [row[0] for row in cur.fetchall()]

    def save_vacancy(self, v: Vacancy, s: ScoreResult) -> None:
        vd = _vacancy_to_dict(v)
        sd = _score_to_dict(s)
        with self._lock:
            self.conn.execute(
                """INSERT INTO saved_vacancies (dedup_key, vacancy_json, score_json, updated_at)
                   VALUES (?, ?, ?, datetime('now', 'localtime'))
                   ON CONFLICT(dedup_key) DO UPDATE SET
                     vacancy_json = excluded.vacancy_json,
                     score_json = excluded.score_json,
                     updated_at = excluded.updated_at""",
                (v.dedup_key(), json.dumps(vd, ensure_ascii=False), json.dumps(sd, ensure_ascii=False)),
            )
            self.conn.commit()

    def get_saved_vacancy(self, dedup_key: str):
        with self._lock:
            cur = self.conn.execute(
                "SELECT vacancy_json, score_json FROM saved_vacancies WHERE dedup_key = ?",
                (dedup_key,),
            )
            row = cur.fetchone()
            if not row:
                return None
            try:
                v = _dict_to_vacancy(json.loads(row[0]))
                s = _dict_to_score(json.loads(row[1]))
            except Exception:
                return None
            return v, s

    def saved_keys(self) -> set[str]:
        with self._lock:
            cur = self.conn.execute("SELECT dedup_key FROM saved_vacancies")
            return {row[0] for row in cur.fetchall()}

    def close(self) -> None:
        with self._lock:
            self.conn.close()


def _ser_datetime(dt) -> str | None:
    return dt.isoformat() if dt else None


def _parse_datetime(s: str):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def _vacancy_to_dict(v: Vacancy) -> dict:
    return {
        "id": v.id, "source": v.source, "title": v.title, "company": v.company,
        "description": v.description, "url": v.url,
        "salary_from": v.salary_from, "salary_to": v.salary_to, "currency": v.currency,
        "gross": v.gross, "experience": v.experience, "employment": v.employment,
        "schedule": v.schedule, "remote": v.remote, "location": v.location,
        "moscow": v.moscow, "relocation": v.relocation, "business_trips": v.business_trips,
        "skills": list(v.skills),
        "published_at": _ser_datetime(v.published_at),
    }


def _score_to_dict(s: ScoreResult) -> dict:
    return {
        "score": s.score, "is_relevant": s.is_relevant, "is_suspicious": s.is_suspicious,
        "meets_salary": s.meets_salary, "estimated_salary": s.estimated_salary,
        "reasons": list(s.reasons), "flags": list(s.flags),
        "company_score": s.company_score, "company_summary": s.company_summary,
        "company_reasons": list(s.company_reasons), "company_news": s.company_news,
        "cover_letter": s.cover_letter, "analysis": s.analysis,
        "zone_reasons": list(s.zone_reasons),
    }


def _dict_to_vacancy(d: dict) -> Vacancy:
    return Vacancy(
        id=d.get("id", ""), source=d.get("source", ""), title=d.get("title", ""),
        company=d.get("company", ""), description=d.get("description", ""),
        url=d.get("url", ""), salary_from=d.get("salary_from"), salary_to=d.get("salary_to"),
        currency=d.get("currency", ""), gross=d.get("gross"),
        experience=d.get("experience", ""), employment=d.get("employment", ""),
        schedule=d.get("schedule", ""), remote=bool(d.get("remote", False)),
        location=d.get("location", ""), moscow=bool(d.get("moscow", False)),
        relocation=bool(d.get("relocation", False)), business_trips=bool(d.get("business_trips", False)),
        skills=list(d.get("skills", [])), published_at=_parse_datetime(d.get("published_at")),
    )


def _dict_to_score(d: dict) -> ScoreResult:
    return ScoreResult(
        score=int(d.get("score", 0)), is_relevant=bool(d.get("is_relevant", False)),
        is_suspicious=bool(d.get("is_suspicious", False)), meets_salary=bool(d.get("meets_salary", True)),
        estimated_salary=d.get("estimated_salary"), reasons=list(d.get("reasons", [])),
        flags=list(d.get("flags", [])), company_score=d.get("company_score"),
        company_summary=d.get("company_summary", ""), company_reasons=list(d.get("company_reasons", [])),
        company_news=d.get("company_news", ""), cover_letter=d.get("cover_letter", ""),
        analysis=d.get("analysis", ""), zone_reasons=list(d.get("zone_reasons", [])),
    )
