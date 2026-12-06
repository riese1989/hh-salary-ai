import html
import re
import time
from datetime import datetime

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://getmatch.ru"
LIST_URL = BASE + "/api/offers"

_SALARY_BUCKETS = {"150000", "200000", "250000", "350000"}

_PERIOD_MAP = {
    1: "1d",
    3: "3d",
    7: "7d",
    30: "30d",
}


def _iso(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s)
    except (ValueError, AttributeError):
        return None


def _strip_html(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def parse_salary(desc: str):
    """Парсит текст зарплаты getmatch в (from, to, currency, gross)."""
    if not desc:
        return None, None, "", None
    low = desc.lower()
    cur = ""
    if "₽" in desc or "руб" in low or "rur" in low:
        cur = "RUR"
    elif "$" in desc or "usd" in low:
        cur = "USD"
    elif "€" in desc or "eur" in low:
        cur = "EUR"
    elif "₸" in desc or "тенге" in low or "kzt" in low or "тг" in low:
        cur = "KZT"
    elif "сум" in low or "сўм" in low or "uzs" in low:
        cur = "UZS"
    elif "белорус" in low or "byn" in low:
        cur = "BYN"
    gross = None
    if "до вычета" in low or "gross" in low or "до налогов" in low or "before tax" in low:
        gross = True
    elif "на руки" in low or "net" in low or "после вычета" in low or "after tax" in low:
        gross = False
    nums = sorted({int(re.sub(r"[\s\u00a0]", "", n)) for n in re.findall(r"\d[\d\s\u00a0]*", desc)})
    if not nums:
        return None, None, cur, gross
    from_v = to_v = None
    if len(nums) >= 2:
        from_v, to_v = nums[0], nums[-1]
    else:
        val = nums[0]
        if re.search(r"\bот\b", low) or re.search(r"\bfrom\b", low):
            from_v = val
        elif re.search(r"\bдо\b", low) and not re.search(r"\bдо\b\s*(вычета|налогов)", low):
            to_v = val
        else:
            from_v = val
    return from_v, to_v, cur, gross


class GetmatchAdapter(SourceAdapter):
    name = "getmatch"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["X-Requested-With"] = "XMLHttpRequest"
        self.session.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        )

    def fetch(self) -> list[Vacancy]:
        sc = self.source_cfg
        search = self.search_cfg
        limit = int(sc.get("per_page", 50))
        max_pages = int(sc.get("max_pages", 3))

        params = self._build_params(sc, search, limit)
        vacancies: list[Vacancy] = []
        offset = 0
        for _ in range(max_pages):
            params["offset"] = offset
            data = self._get_json(LIST_URL, params=dict(params))
            offers = data.get("offers", [])
            if not offers:
                break
            for item in offers:
                v = self._to_vacancy(item)
                if v is not None:
                    vacancies.append(v)
            total = int((data.get("meta") or {}).get("total", 0))
            offset += len(offers)
            if offset >= total:
                break
            time.sleep(self.delay)

        return vacancies

    def _build_params(self, sc: dict, search: dict, limit: int) -> dict:
        params = {
            "limit": limit,
            "sp": sc.get("specialization", "java_scala"),
        }
        seniority = sc.get("seniority") or ["senior", "lead"]
        if seniority:
            params["se"] = seniority

        locations = sc.get("locations")
        if locations is None:
            loc = search.get("location", {})
            locations = []
            if loc.get("remote"):
                locations.append("remote")
            if loc.get("area"):
                locations.append("moscow")
        if locations:
            params["l"] = locations

        salary_min = sc.get("salary_min")
        if salary_min:
            params["sa"] = str(salary_min)

        days = int(search.get("date_posted_days", 0) or 0)
        period = _PERIOD_MAP.get(days)
        if period:
            params["pa"] = period
        return params

    def _to_vacancy(self, item: dict) -> Vacancy | None:
        company = item.get("company") or {}
        from_v, to_v, currency, gross = parse_salary(item.get("salary_description") or "")
        if not currency and (item.get("salary_currency") or ""):
            currency = str(item.get("salary_currency") or "").upper()
        if gross is None:
            taxes = (item.get("salary_taxes") or "").lower()
            if taxes == "gross":
                gross = True
            elif taxes == "net":
                gross = False

        skills = [s.get("name", "") for s in (item.get("skills_objects") or []) if s.get("name")]

        location_items = item.get("location_items") or []
        labels = [l.get("label", "") for l in location_items if l.get("label")]
        formats = [l.get("format", "") for l in location_items if l.get("format")]
        remote = "remote" in formats

        schedule = ""
        if "remote" in formats:
            schedule = "remote"
        elif "hybrid" in formats:
            schedule = "hybrid"
        elif "office" in formats:
            schedule = "office"

        return Vacancy(
            id=str(item.get("id", "")),
            source=self.name,
            title=item.get("position", ""),
            company=company.get("name", ""),
            url=BASE + (item.get("url") or ""),
            salary_from=from_v,
            salary_to=to_v,
            currency=currency,
            gross=gross,
            schedule=schedule,
            remote=remote,
            location=", ".join(labels),
            skills=skills,
            description=_strip_html(item.get("offer_description") or ""),
            published_at=_iso(item.get("published_at", "")),
            raw=item,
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
        raise RuntimeError(f"getmatch: failed {url}: {last}")
