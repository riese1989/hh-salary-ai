import time

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://career.rwb.ru"
LIST_URL = BASE + "/hr-crm-api/api/v2/pub/vacancies"
DETAIL_URL = LIST_URL + "/{id}"
VACANCY_URL = BASE + "/vacancies/{id}"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_EXP_MAP = {
    "Без опыта": "noExperience",
    "От 1 года": "between1And3",
    "От 3 лет": "between3And6",
    "От 5 лет": "moreThan6",
}


def _title_relevant(title: str, search_cfg: dict) -> bool:
    t = (title or "").lower()
    if "java" in t:
        return True
    titles = [x for x in (search_cfg or {}).get("titles", []) if x]
    return any(x.lower() in t for x in titles)


def _schedule_from_types(types: list[dict]) -> tuple[bool, str]:
    titles = [(t.get("title") or "").lower() for t in (types or [])]
    remote = any("удаленн" in t for t in titles)
    hybrid = any("гибрид" in t for t in titles)
    office = any("офис" in t for t in titles)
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
    sections: list[str] = []
    intro = (detail.get("description") or "").strip()
    if intro:
        sections.append(intro)

    def block(title: str, key: str) -> None:
        lines = [str(x).strip() for x in (detail.get(key) or []) if x and str(x).strip()]
        if lines:
            sections.append(title + ":\n- " + "\n- ".join(lines))

    block("Обязанности", "duties_arr")
    block("Требования", "requirements_arr")
    block("Условия", "conditions_arr")
    return "\n\n".join(sections)


class RwbAdapter(SourceAdapter):
    name = "rwb"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.per_page = int(source_cfg.get("per_page", 100))
        self.max_pages = int(source_cfg.get("max_pages", 5))

    def fetch(self) -> list[Vacancy]:
        vacancies: list[Vacancy] = []
        offset = 0
        total = None
        for _ in range(self.max_pages):
            data = self._get_json(LIST_URL, params={"limit": self.per_page, "offset": offset})
            payload = data.get("data") or {}
            items = payload.get("items", [])
            if not items:
                break
            for item in items:
                if not _title_relevant(item.get("name", ""), self.search_cfg):
                    continue
                detail = {}
                vid = item.get("id")
                if vid is not None:
                    try:
                        detail = (self._get_json(DETAIL_URL.format(id=vid)).get("data") or {})
                    except Exception:
                        detail = {}
                v = self._to_vacancy(item, detail)
                if v is not None:
                    vacancies.append(v)
                    time.sleep(self.delay)
            total = int((payload.get("range") or {}).get("count", 0) or 0)
            offset += len(items)
            if offset >= total:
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

        city = detail.get("office_location_city_title") or item.get("city_title") or ""
        employment_types = detail.get("employment_types_list") or item.get("employment_types") or []
        remote, schedule = _schedule_from_types(employment_types)
        location = city or ""
        moscow = "москв" in location.lower()

        return Vacancy(
            id=str(vid),
            source=self.name,
            title=title,
            company="RWB",
            description=_build_description(detail),
            url=VACANCY_URL.format(id=vid),
            experience=_EXP_MAP.get(detail.get("experience_type_title") or item.get("experience_type_title", ""), ""),
            employment="full",
            schedule=schedule,
            remote=remote,
            location=location,
            moscow=moscow,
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
        raise RuntimeError(f"rwb: failed {url}: {last}")
