import json
import re
import time
from datetime import datetime

from ..model import Vacancy
from .base import SourceAdapter

LIST_URL = "https://career.habr.com/api/frontend/vacancies"
BASE = "https://career.habr.com"

_QUAL_MAP = {
    "intern": "noExperience",
    "стажер": "noExperience",
    "junior": "between1And3",
    "младший": "between1And3",
    "middle": "between3And6",
    "senior": "moreThan6",
    "старший": "moreThan6",
    "lead": "moreThan6",
    "ведущий": "moreThan6",
}

_EMP_MAP = {
    "full_time": "full",
    "part_time": "part",
    "project": "project",
    "probation": "probation",
    "volunteer": "volunteer",
}


def _iso(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s)
    except (ValueError, AttributeError):
        return None


def _title_relevant(title: str, search_cfg: dict) -> bool:
    t = (title or "").lower()
    if "java" in t:
        return True
    titles = [x for x in (search_cfg or {}).get("titles", []) if x]
    return any(x.lower() in t for x in titles)


class HabrAdapter(SourceAdapter):
    name = "habr"

    def fetch(self) -> list[Vacancy]:
        per_page = 50
        max_pages = int(self.source_cfg.get("max_pages", 5))
        vacancies: list[Vacancy] = []

        for page in range(1, max_pages + 1):
            params = {"q": "java", "per_page": per_page, "page": page}
            data = self._get_json(LIST_URL, params=params)
            items = data.get("list", [])
            if not items:
                break
            for item in items:
                v = self._to_vacancy(item)
                if v is not None and _title_relevant(v.title, self.search_cfg):
                    vacancies.append(v)
            meta = data.get("meta", {})
            if page >= meta.get("totalPages", page):
                break
            time.sleep(self.delay)

        return vacancies

    def _to_vacancy(self, item: dict) -> Vacancy | None:
        salary = item.get("salary") or {}
        company = (item.get("company") or {}).get("title", "")
        qualification = (item.get("qualification") or "").lower()
        experience = _QUAL_MAP.get(qualification, "")
        employment = _EMP_MAP.get(item.get("employment", ""), "")
        remote = bool(item.get("remoteWork"))
        locations = item.get("locations") or []
        location = ", ".join(l.get("title", "") for l in locations if l.get("title"))
        skills = [s.get("title", "") for s in (item.get("skills") or []) if s.get("title")]
        published = (item.get("publishedDate") or {}).get("date", "")

        return Vacancy(
            id=str(item.get("id")),
            source=self.name,
            title=item.get("title", ""),
            company=company,
            url=BASE + item.get("href", ""),
            salary_from=salary.get("from"),
            salary_to=salary.get("to"),
            currency=(salary.get("currency") or "").upper(),
            experience=experience,
            employment=employment,
            schedule="remote" if remote else "",
            remote=remote,
            location=location,
            skills=skills,
            published_at=_iso(published),
            raw=item,
        )

    def enrich(self, v: Vacancy) -> None:
        if v.description or not v.url:
            return
        try:
            r = self.session.get(v.url, timeout=self.timeout)
            if r.status_code != 200:
                return
            for m in re.finditer(
                r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
                r.text,
                re.DOTALL,
            ):
                try:
                    data = json.loads(m.group(1))
                except Exception:
                    continue
                desc = data.get("description")
                if isinstance(desc, str) and len(desc) > 100:
                    v.description = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", desc)).strip()
                    return
        except Exception:
            pass

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
        last = None
        for attempt in range(self.max_retries):
            try:
                r = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
                if r.status_code == 200:
                    return r.json()
                if r.status_code in (403, 429):
                    time.sleep(2 * (attempt + 1))
                last = f"HTTP {r.status_code}"
            except Exception as e:
                last = str(e)
                time.sleep(1 + attempt)
        raise RuntimeError(f"habr: failed {url}: {last}")
