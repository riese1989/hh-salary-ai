import html
import re
import time
from datetime import datetime

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://backend.honeyleads.ru"
LIST_URL = BASE + "/vtb-federal-campaign/vacancies"
DETAIL_URL = LIST_URL + "/{id}"
VACANCY_URL = "https://rabota-vtb.ru/career/{id}"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_EMP_MAP = {
    "FULL": "full",
    "PART": "part",
    "PROJECT": "project",
    "FLY_IN_FLY_OUT": "flyInFlyOut",
}

_WF_SCHEDULE = {
    "ON_SITE": "office",
    "REMOTE": "remote",
    "HYBRID": "hybrid",
    "FIELD_WORK": "office",
}


def _iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _strip_html(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _title_relevant(title: str, search_cfg: dict) -> bool:
    t = (title or "").lower()
    if "java" in t:
        return True
    titles = [x for x in (search_cfg or {}).get("titles", []) if x]
    return any(x.lower() in t for x in titles)


def _schedule_from_work_formats(formats: list[dict]) -> tuple[bool, str]:
    ids = [(f.get("id") or "").upper() for f in (formats or [])]
    remote = "REMOTE" in ids
    schedule = ""
    if remote:
        schedule = "remote"
    elif "HYBRID" in ids:
        schedule = "hybrid"
    elif "ON_SITE" in ids or "FIELD_WORK" in ids:
        schedule = "office"
    return remote, schedule


class VtbAdapter(SourceAdapter):
    name = "vtb"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.search_string = source_cfg.get("search_string") or "Java"
        self.per_page = int(source_cfg.get("per_page", 100))
        self.max_pages = int(source_cfg.get("max_pages", 5))

    def fetch(self) -> list[Vacancy]:
        vacancies: list[Vacancy] = []
        page = 0
        total_pages = None
        for _ in range(self.max_pages):
            data = self._get_json(
                LIST_URL,
                params={"text": self.search_string, "perPage": self.per_page, "page": page},
            )
            items = data.get("items", [])
            if not items:
                break
            for item in items:
                if not _title_relevant(item.get("name", ""), self.search_cfg):
                    continue
                detail = {}
                vid = item.get("id")
                if vid is not None:
                    try:
                        detail = self._get_json(DETAIL_URL.format(id=vid))
                    except Exception:
                        detail = {}
                v = self._to_vacancy(item, detail)
                if v is not None:
                    vacancies.append(v)
                    time.sleep(self.delay)
            total_pages = int(data.get("pages", 1) or 1)
            page += 1
            if page >= total_pages:
                break
            time.sleep(self.delay)
        return vacancies

    def _to_vacancy(self, item: dict, detail: dict | None = None) -> Vacancy | None:
        detail = detail or {}
        title = detail.get("name") or item.get("name") or ""
        if not title:
            return None
        vid = detail.get("id") if detail.get("id") is not None else item.get("id")
        if vid is None:
            return None

        area = detail.get("area") or item.get("area") or {}
        location = area.get("name") or ""
        moscow = str(area.get("id") or "") == "1" or "москв" in location.lower()

        salary = detail.get("salary") or item.get("salary") or None
        if salary is None:
            salary = detail.get("salary_range") or item.get("salary_range") or None

        experience = detail.get("experience") or item.get("experience") or {}
        employment = detail.get("employment_form") or item.get("employment_form") or {}
        work_formats = detail.get("work_format") or item.get("work_format") or []

        remote, schedule = _schedule_from_work_formats(work_formats)
        skills = [s.get("name", "") for s in (detail.get("key_skills") or []) if s.get("name")]

        description = _strip_html(detail.get("description") or "")
        if not description:
            snip = item.get("snippet") or {}
            parts = [snip.get("requirement"), snip.get("responsibility")]
            description = _strip_html("\n".join(str(p).strip() for p in parts if p and str(p).strip()))

        return Vacancy(
            id=str(vid),
            source=self.name,
            title=title,
            company="ВТБ",
            description=description,
            url=VACANCY_URL.format(id=vid),
            salary_from=salary.get("from") if salary else None,
            salary_to=salary.get("to") if salary else None,
            currency=salary.get("currency", "") if salary else "",
            gross=salary.get("gross") if salary else None,
            experience=(experience or {}).get("id", ""),
            employment=_EMP_MAP.get((employment or {}).get("id", ""), ""),
            schedule=schedule,
            remote=remote,
            location=location,
            moscow=moscow,
            skills=skills,
            published_at=_iso(item.get("published_at") or detail.get("published_at") or ""),
            raw={**item, "detail": detail},
        )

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
        raise RuntimeError(f"vtb: failed {url}: {last}")
