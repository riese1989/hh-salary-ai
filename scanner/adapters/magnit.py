import html
import re
import time

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://magnit.tech"
LIST_URL = BASE + "/api/v1/vacancy"
DETAIL_URL = BASE + "/api/v1/vacancy/{id}"
VACANCY_URL = BASE + "/vacancies/{id}"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_LEVEL_MAP = {
    "intern": "noExperience",
    "стажер": "noExperience",
    "стажёр": "noExperience",
    "junior": "between1And3",
    "младший": "between1And3",
    "middle": "between3And6",
    "senior": "moreThan6",
    "старший": "moreThan6",
    "lead": "moreThan6",
    "главный": "moreThan6",
    "ведущий": "moreThan6",
    "team lead": "moreThan6",
    "тимлид": "moreThan6",
}

_LEVEL_PRIORITY = {
    "noExperience": 1,
    "between1And3": 2,
    "between3And6": 3,
    "moreThan6": 4,
}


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


def _experience_from_title(title: str) -> str:
    t = (title or "").lower()
    best = ""
    for key, code in _LEVEL_MAP.items():
        if key in t and _LEVEL_PRIORITY.get(code, 0) > _LEVEL_PRIORITY.get(best, 0):
            best = code
    return best


def _format_from_work_formats(work_formats: list[dict]) -> tuple[bool, str]:
    names = [(w.get("name") or "").lower() for w in (work_formats or [])]
    text = " ".join(names)
    remote = any("удаленн" in n for n in names) or any("удалённ" in n for n in names)
    hybrid = any("гибрид" in n for n in names)
    office = any("офис" in n for n in names)
    if remote:
        schedule = "remote"
    elif hybrid:
        schedule = "hybrid"
    elif office:
        schedule = "office"
    else:
        schedule = ""
    return remote, schedule


def _build_description(detail: dict) -> str:
    parts: list[str] = []
    sections = [
        ("description", ""),
        ("about_product", "О продукте"),
        ("tasks", "Задачи"),
        ("skills", "Требования"),
        ("extra_skills", "Дополнительные навыки"),
        ("offer", "Условия"),
    ]
    for key, header in sections:
        text = _strip_html(detail.get(key) or "")
        if text:
            parts.append(f"{header}:\n{text}" if header else text)
    return "\n\n".join(parts)


class MagnitAdapter(SourceAdapter):
    name = "magnit"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.per_page = int(source_cfg.get("per_page", 100))
        self.max_pages = int(source_cfg.get("max_pages", 5))

    def fetch(self) -> list[Vacancy]:
        vacancies: list[Vacancy] = []
        page = 1
        for _ in range(self.max_pages):
            data = self._get_json(LIST_URL, params={"per_page": self.per_page, "page": page})
            items = data.get("results", [])
            if not items:
                break
            for item in items:
                if not _title_relevant(item.get("title", ""), self.search_cfg):
                    continue
                detail = {}
                vid = item.get("id")
                if vid is not None:
                    try:
                        detail = self._get_json(DETAIL_URL.format(id=vid)).get("results") or {}
                    except Exception:
                        detail = {}
                    time.sleep(self.delay)
                v = self._to_vacancy(item, detail)
                if v is not None:
                    vacancies.append(v)
            meta = data.get("meta") or {}
            if not meta.get("has_more_pages", False):
                break
            page += 1
            time.sleep(self.delay)
        return vacancies

    def _to_vacancy(self, item: dict, detail: dict | None = None) -> Vacancy | None:
        detail = detail or {}
        title = detail.get("title") or item.get("title") or ""
        if not title:
            return None
        vid = detail.get("id") if detail.get("id") is not None else item.get("id")
        if vid is None:
            return None

        work_formats = detail.get("work_formats") or item.get("work_formats") or []
        wf_text = " ".join((w.get("name") or "") for w in work_formats)
        location = detail.get("location") or item.get("location") or ""
        full_loc = (location + " " + wf_text).lower()
        moscow = "москв" in full_loc

        remote, schedule = _format_from_work_formats(work_formats)

        technologies = detail.get("technologies") or item.get("technologies") or []
        skills = [str(t.get("name") or "").strip() for t in technologies if str(t.get("name") or "").strip()]
        extra = detail.get("extra_skills")
        if isinstance(extra, str) and extra.strip():
            skills.append(extra.strip())

        return Vacancy(
            id=str(vid),
            source=self.name,
            title=title,
            company="Магнит",
            description=_build_description(detail),
            url=VACANCY_URL.format(id=vid),
            experience=_experience_from_title(title),
            employment="full",
            schedule=schedule,
            remote=remote,
            location=location,
            moscow=moscow,
            skills=skills,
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
        raise RuntimeError(f"magnit: failed {url}: {last}")
