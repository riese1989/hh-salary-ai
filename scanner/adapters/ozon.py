import html
import re
import time

from ..model import Vacancy
from .base import SourceAdapter

LIST_URL = "https://job-api.ozon.ru/v2/vacancy"
DETAIL_URL = "https://job-api.ozon.ru/v2/vacancy/{uuid}"
VACANCY_URL = "https://career.ozon.ru/vacancy/{id}"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_REMOTE_WORDS = ("удаленн", "удалённ")


def _strip_html(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _title_relevant(title: str, search_cfg: dict) -> bool:
    t = (title or "").lower()
    if re.search(r"\bjava\b", t):
        return True
    titles = [x for x in (search_cfg or {}).get("titles", []) if x]
    return any(x.lower() in t for x in titles)


def _map_experience(s: str) -> str:
    t = (s or "").lower()
    if "без опыта" in t or "нет опыта" in t or "не требуется" in t:
        return "noExperience"
    if "более 6" in t or "свыше 6" in t or re.search(r"\bот 6", t):
        return "moreThan6"
    if "3" in t and "6" in t:
        return "between3And6"
    if "1" in t and "3" in t:
        return "between1And3"
    return ""


def _map_employment(s: str) -> str:
    t = (s or "").lower()
    if "стажиров" in t:
        return "probation"
    if "проект" in t:
        return "project"
    if "частичн" in t:
        return "part"
    if "полн" in t:
        return "full"
    return ""


def _map_workformats(formats: list[str]) -> tuple[bool, str]:
    fms = [(f or "").lower() for f in (formats or [])]
    remote = any(any(w in f for w in _REMOTE_WORDS) for f in fms)
    schedule = ""
    if remote:
        schedule = "remote"
    if any("гибрид" in f for f in fms):
        schedule = "hybrid"
    elif remote:
        schedule = "remote"
    elif any("офис" in f or "на месте" in f for f in fms):
        schedule = "office"
    elif any("гибк" in f for f in fms):
        schedule = "flexible"
    return remote, schedule


class OzonAdapter(SourceAdapter):
    name = "ozon"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.search_string = source_cfg.get("search_string") or "Java"
        self.per_page = int(source_cfg.get("per_page", 50))
        self.max_pages = int(source_cfg.get("max_pages", 5))

    def fetch(self) -> list[Vacancy]:
        vacancies: list[Vacancy] = []
        page = 1
        total_pages = None
        for _ in range(self.max_pages):
            data = self._get_json(
                LIST_URL,
                params={"query": self.search_string, "meta.page": page, "meta.limit": self.per_page},
            )
            items = data.get("items", [])
            if not items:
                break
            for item in items:
                if not _title_relevant(item.get("title", ""), self.search_cfg):
                    continue
                detail = {}
                uuid = item.get("internalUuid") or ""
                if uuid:
                    try:
                        detail = self._get_json(DETAIL_URL.format(uuid=uuid))
                    except Exception:
                        detail = {}
                v = self._to_vacancy(item, detail)
                if v is not None:
                    vacancies.append(v)
            meta = data.get("meta", {})
            total_pages = int(meta.get("totalPages") or 1)
            if page >= total_pages:
                break
            page += 1
            time.sleep(self.delay)
        return vacancies

    def _to_vacancy(self, item: dict, detail: dict | None = None) -> Vacancy | None:
        detail = detail or {}
        hh_id = item.get("hhId") or 0
        uuid = item.get("internalUuid") or ""
        vid = str(hh_id) if hh_id else uuid
        if not vid:
            return None

        title = detail.get("name") or item.get("title") or ""
        if not title:
            return None

        company = detail.get("department") or item.get("department") or "Ozon"
        city = detail.get("city") or item.get("city") or ""
        experience = detail.get("experience") or item.get("experience") or ""
        employment = detail.get("employment") or item.get("employment") or ""
        work_formats = detail.get("workFormats") or item.get("workFormat") or []
        techs = detail.get("techs") or []

        remote, schedule = _map_workformats(work_formats)
        description = _strip_html(detail.get("description") or "")

        return Vacancy(
            id=vid,
            source=self.name,
            title=title,
            company=company,
            description=description,
            url=VACANCY_URL.format(id=vid),
            experience=_map_experience(experience),
            employment=_map_employment(employment),
            schedule=schedule,
            remote=remote,
            location=city,
            moscow="москв" in (city or "").lower(),
            skills=[str(t).strip() for t in techs if str(t).strip()],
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
        raise RuntimeError(f"ozon: failed {url}: {last}")
