import json
import re
import time

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://spec.godigital.rocks"

_GF_RE = re.compile(r"window\.GF\s*=\s*(\{.*?\});\s*</script>", re.DOTALL)

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_GRADE_MAP = {
    "middle": "between3And6",
    "middle+": "between3And6",
    "senior": "moreThan6",
    "lead": "moreThan6",
    "staff": "moreThan6",
    "principal": "moreThan6",
    "team lead": "moreThan6",
}


def _parse_format(text: str) -> tuple[bool, str, str]:
    t = (text or "").lower()
    remote = any(k in t for k in ("удален", "удалён", "remote", "дистанцион"))
    hybrid = "гибрид" in t or "hybrid" in t
    full = any(k in t for k in ("фуллтайм", "полная", "полный", "full"))
    schedule = "remote" if remote else ("hybrid" if hybrid else "")
    employment = "full" if full else ""
    return remote, schedule, employment


class GodigitalAdapter(SourceAdapter):
    name = "godigital"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "text/html,application/xhtml+xml"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.base_url = str(source_cfg.get("base_url") or BASE).rstrip("/")
        self.directions = self._parse_directions(source_cfg.get("direction", "java"))

    @staticmethod
    def _parse_directions(value) -> set[str]:
        if isinstance(value, (list, tuple, set)):
            return {str(v).strip().lower() for v in value if str(v).strip()}
        return {s.strip().lower() for s in str(value or "java").split(",") if s.strip()}

    def fetch(self) -> list[Vacancy]:
        vacancies: list[Vacancy] = []
        for p in self._load_projects():
            if p.get("isExample"):
                continue
            if self.directions and (p.get("direction") or "").lower() not in self.directions:
                continue
            v = self._to_vacancy(p)
            if v is not None:
                vacancies.append(v)
        return vacancies

    def _load_projects(self) -> list[dict]:
        first = next(iter(self.directions), "java")
        url = f"{self.base_url}/{first}/"
        data = self._get_gf(url)
        return (data.get("page") or {}).get("projects") or []

    def _to_vacancy(self, p: dict) -> Vacancy | None:
        title = p.get("title") or ""
        if not title:
            return None
        pid = p.get("externalId") or str(p.get("id") or "")
        grade = (p.get("grade") or "").strip().lower()
        experience = _GRADE_MAP.get(grade, "")

        remote, schedule, employment = _parse_format(p.get("format") or p.get("workload") or "")

        description_parts = []
        if p.get("domain"):
            description_parts.append("Домен: " + str(p["domain"]))
        if p.get("summary"):
            description_parts.append(str(p["summary"]))
        for t in p.get("tasks") or []:
            description_parts.append("- " + str(t))
        for key, label in (
            ("rate", "Ставка"),
            ("format", "Формат"),
            ("workload", "Нагрузка"),
            ("duration", "Срок"),
        ):
            if p.get(key):
                description_parts.append(f"{label}: {p[key]}")

        stack = [str(s) for s in (p.get("stack") or []) if str(s)]
        stack_nice = [str(s) for s in (p.get("stackNice") or []) if str(s)]

        has_salary = bool(p.get("monthMin") or p.get("monthMax"))
        return Vacancy(
            id=pid,
            source=self.name,
            title=title,
            company="GO Digital",
            description="\n".join(description_parts),
            url=self.base_url + (p.get("url") or ""),
            salary_from=p.get("monthMin"),
            salary_to=p.get("monthMax"),
            currency="RUR" if has_salary else "",
            experience=experience,
            employment=employment,
            schedule=schedule,
            remote=remote,
            location="",
            skills=stack + stack_nice,
            published_at=None,
            raw=p,
        )

    def _get_gf(self, url: str) -> dict:
        last = None
        for attempt in range(self.max_retries):
            try:
                r = self.session.get(url, timeout=self.timeout)
                if r.status_code == 200:
                    m = _GF_RE.search(r.text)
                    if m:
                        return json.loads(m.group(1))
                    last = "no window.GF data"
                else:
                    last = f"HTTP {r.status_code}"
                if r.status_code in (403, 429):
                    time.sleep(2 * (attempt + 1))
            except Exception as e:
                last = str(e)
                time.sleep(1 + attempt)
        raise RuntimeError(f"godigital: failed {url}: {last}")
