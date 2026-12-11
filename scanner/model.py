from dataclasses import dataclass, field
from datetime import datetime
import re

_COMPANY_STOP = {
    "ооо", "ао", "пао", "зао", "оао", "ип", "нко",
    "group", "tech", "technology", "retail", "digital", "team",
    "software", "lab", "labs", "company", "corp", "inc", "llc", "ltd",
}


def _norm_company(name: str) -> str:
    s = re.sub(r"[^a-zа-яё0-9]+", " ", (name or "").lower()).strip()
    return " ".join(t for t in s.split() if t not in _COMPANY_STOP)


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-zа-яё0-9]+", " ", (title or "").lower()).strip()


@dataclass
class Vacancy:
    id: str
    source: str
    title: str
    company: str
    description: str = ""
    url: str = ""
    salary_from: int | None = None
    salary_to: int | None = None
    currency: str = ""
    gross: bool | None = None
    experience: str = ""
    employment: str = ""
    schedule: str = ""
    remote: bool = False
    location: str = ""
    moscow: bool = False
    relocation: bool = False
    business_trips: bool = False
    skills: list[str] = field(default_factory=list)
    published_at: datetime | None = None
    raw: dict = field(default_factory=dict)

    def dedup_key(self) -> str:
        if self.url:
            url = self.url.split("?")[0].split("#")[0].rstrip("/").lower()
            if url:
                return f"url::{url}"
        norm = lambda s: " ".join(str(s or "").lower().split())
        return f"{norm(self.company)}::{norm(self.title)}"

    def match_key(self) -> str:
        return f"{_norm_company(self.company)}::{_norm_title(self.title)}"

    def max_salary(self) -> int:
        vals = [x for x in (self.salary_from, self.salary_to) if x]
        return max(vals) if vals else 0

    def salary_text(self) -> str:
        if not self.salary_from and not self.salary_to:
            return ""
        if self.salary_from and self.salary_to:
            return f"{self.salary_from:,}–{self.salary_to:,}".replace(",", " ")
        val = self.salary_from or self.salary_to
        s = f"{val:,}".replace(",", " ")
        return s


@dataclass
class ScoreResult:
    score: int
    is_relevant: bool
    is_suspicious: bool
    meets_salary: bool = True
    estimated_salary: int | None = None
    reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    company_score: int | None = None
    company_summary: str = ""
    company_reasons: list[str] = field(default_factory=list)
    company_news: str = ""
    cover_letter: str = ""
    analysis: str = ""
    zone_reasons: list[str] = field(default_factory=list)
