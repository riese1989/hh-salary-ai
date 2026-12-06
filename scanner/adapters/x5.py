import time
from datetime import datetime

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://x5.tech"
LIST_URL = BASE + "/api/v1/public/career-sites/x5-tech-careers/vacancies"
DETAIL_URL = BASE + "/api/v1/public/career-sites/x5-tech-careers/vacancies/{id}"
VACANCY_URL = BASE + "/vacancy/{id}"

_EMP_MAP = {
    "full_time": "full",
    "part_time": "part",
    "side_job": "project",
    "civil_contract": "project",
    "internship": "probation",
}


def _iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _title_relevant(title: str, search_cfg: dict) -> bool:
    t = (title or "").lower()
    if "java" in t:
        return True
    titles = [x for x in (search_cfg or {}).get("titles", []) if x]
    return any(x.lower() in t for x in titles)


class X5Adapter(SourceAdapter):
    name = "x5"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        )

    def fetch(self) -> list[Vacancy]:
        per_page = int(self.source_cfg.get("per_page", 100))
        max_pages = int(self.source_cfg.get("max_pages", 5))
        vacancies: list[Vacancy] = []

        for page in range(1, max_pages + 1):
            data = self._get_json(LIST_URL, params={"page": page, "page_size": per_page})
            items = data.get("items", [])
            if not items:
                break
            for item in items:
                v = self._to_vacancy(item)
                if v is not None and _title_relevant(v.title, self.search_cfg):
                    self._enrich_detail(v)
                    vacancies.append(v)
            if page >= data.get("pages", page):
                break
            time.sleep(self.delay)

        return vacancies

    def _to_vacancy(self, item: dict) -> Vacancy | None:
        title = item.get("name") or ""
        if not title:
            return None
        company = ""
        units = item.get("business_units") or []
        if units:
            company = (units[0].get("business_unit") or {}).get("name", "") or company
        company = company or "X5 Tech"

        work_format = (item.get("work_format") or "").lower()
        schedule = work_format
        remote = work_format == "remote"

        return Vacancy(
            id=str(item.get("id") or ""),
            source=self.name,
            title=title,
            company=company,
            url=VACANCY_URL.format(id=item.get("id")) if item.get("id") else "",
            salary_from=item.get("salary_min"),
            salary_to=item.get("salary_max"),
            currency="RUR" if item.get("salary_min") or item.get("salary_max") else "",
            employment=_EMP_MAP.get(item.get("employment_type", ""), ""),
            schedule=schedule,
            remote=remote,
            location=item.get("city") or "",
            moscow=(item.get("city") or "").lower().startswith("москва"),
            skills=list(item.get("key_features") or []),
            published_at=_iso(item.get("published_at", "")),
            raw=item,
        )

    def _enrich_detail(self, v: Vacancy) -> None:
        if not v.id:
            return
        try:
            data = self._get_json(DETAIL_URL.format(id=v.id))
        except Exception:
            return
        content = data.get("content") or {}
        blocks = [
            content.get("description"),
            content.get("main_responsibilities"),
            content.get("professional_skills"),
            content.get("working_conditions"),
            content.get("personal_qualities"),
            content.get("other_requirements"),
        ]
        description = "\n\n".join(str(b).strip() for b in blocks if b and str(b).strip())
        if description:
            v.description = description

        sw = content.get("software_skills")
        if isinstance(sw, list):
            v.skills = list(v.skills) + [str(s).strip() for s in sw if str(s).strip()]
        elif isinstance(sw, str) and sw.strip():
            v.skills = list(v.skills) + [sw.strip()]

        for src, dst in (("salary_min", "salary_from"), ("salary_max", "salary_to")):
            val = data.get(src)
            if val is not None:
                setattr(v, dst, val)
        if v.salary_from or v.salary_to:
            v.currency = "RUR"
        v.raw = data

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        last = None
        for attempt in range(self.max_retries):
            try:
                r = self.session.get(url, params=params, timeout=self.timeout)
                if r.status_code == 200:
                    return r.json()
                if r.status_code in (403, 429):
                    time.sleep(2 * (attempt + 1))
                last = f"HTTP {r.status_code}"
            except Exception as e:
                last = str(e)
                time.sleep(1 + attempt)
        raise RuntimeError(f"x5: failed {url}: {last}")
