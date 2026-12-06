import html
import json
import re
import time
from datetime import datetime
from urllib.parse import urljoin

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://hirehi.ru"
LIST_PATH = "/vacancies"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_LEVEL_MAP = {
    "intern": "noExperience",
    "junior": "between1And3",
    "middle": "between3And6",
    "senior": "moreThan6",
    "lead": "moreThan6",
    "teamlead": "moreThan6",
    "head": "moreThan6",
    "architect": "moreThan6",
    "principal": "moreThan6",
    "staff": "moreThan6",
}

_EMPLOYMENT_MAP = {
    "FULL_TIME": "full",
    "PART_TIME": "part",
    "CONTRACTOR": "contract",
    "TEMPORARY": "temporary",
    "INTERN": "probation",
    "VOLUNTEER": "volunteer",
}

_CARD_RE = re.compile(
    r'<a class="job-card"\s+href="(?P<href>[^"]+)"\s+data-id="(?P<id>\d+)"[^>]*>'
    r"(?P<body>.*?)</a>",
    re.DOTALL,
)
_COMPANY_RE = re.compile(r'<span class="job-company-name-text" title="([^"]*)"')
_DATE_RE = re.compile(r'class="job-published-date" data-date="([^"]*)"')
_TITLE_RE = re.compile(r'<div class="job-title">(.*?)</div>', re.DOTALL)
_SALARY_RE = re.compile(r'class="job-salary[^"]*"[^>]*data-list-salary="([^"]*)"')
_LEVEL_RE = re.compile(r'<div class="job-tag job-level">(.*?)</div>', re.DOTALL)
_FORMAT_RE = re.compile(r'<div class="job-tag job-format\s+(format-[a-z-]+)"[^>]*>(.*?)</div>', re.DOTALL)

_LDJSON_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL
)


def _strip_html(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _level_to_experience(level: str) -> str:
    return _LEVEL_MAP.get((level or "").strip().lower(), "")


def _months_to_experience(months) -> str:
    if months is None:
        return ""
    try:
        m = int(months)
    except (ValueError, TypeError):
        return ""
    if m < 12:
        return "noExperience"
    if m < 36:
        return "between1And3"
    if m < 72:
        return "between3And6"
    return "moreThan6"


def parse_salary(text: str):
    """Парсит текст зарплаты HireHi в (from, to, currency, gross)."""
    if not text:
        return None, None, "", None
    t = text.strip()
    low = t.lower()
    if not t or "не указан" in low:
        return None, None, "", None

    currency = ""
    if "₽" in t:
        currency = "RUR"
    elif "$" in t:
        currency = "USD"
    elif "€" in t:
        currency = "EUR"
    elif "₸" in t:
        currency = "KZT"
    elif "руб" in low or "rur" in low or "rub" in low:
        currency = "RUR"
    elif "usd" in low or "долл" in low:
        currency = "USD"
    elif "eur" in low or "евро" in low:
        currency = "EUR"
    elif "тенге" in low or "kzt" in low:
        currency = "KZT"

    gross = None
    if "до вычета" in low or "gross" in low or "до налогов" in low:
        gross = True
    elif "на руки" in low or "net" in low or "после вычета" in low or "чистыми" in low:
        gross = False

    from_marker = re.search(r"\bот\b", low) is not None
    to_marker = re.search(r"\bдо\b", low) is not None and "до вычета" not in low and "до налогов" not in low

    m = re.search(r"(\d[\d\s\u00a0]*(?:[.,]\d+)?)\s*(k|тыс\.?|тысяч)?", low)
    if not m:
        return None, None, currency, gross
    num_raw = m.group(1).replace(" ", "").replace("\u00a0", "")
    try:
        val = float(num_raw.replace(",", "."))
    except ValueError:
        return None, None, currency, gross
    unit = (m.group(2) or "").lower()
    if unit.startswith("k") or "тыс" in unit:
        val = int(round(val * 1000))
    else:
        val = int(val)

    if from_marker:
        return val, None, currency, gross
    if to_marker:
        return None, val, currency, gross
    return val, None, currency, gross


def _parse_format(cls: str, text: str):
    cls = (cls or "").lower()
    text = _strip_html(text)
    low = text.lower()
    remote = "remote" in cls
    schedule = ""
    if "remote" in cls:
        schedule = "remote"
    elif "hybrid" in cls:
        schedule = "hybrid"
    elif "office" in cls:
        schedule = "office"

    location = ""
    for prefix in ("гибрид", "офис"):
        if low.startswith(prefix):
            city = text[len(prefix):].strip()
            if city:
                location = city
            break
    return remote, schedule, location


def _parse_listing(page_html: str) -> list[dict]:
    cards: list[dict] = []
    for m in _CARD_RE.finditer(page_html):
        body = m.group("body")
        fmt_match = _FORMAT_RE.search(body)
        fmt_cls = ""
        fmt_text = ""
        if fmt_match:
            fmt_cls = fmt_match.group(1)
            fmt_text = fmt_match.group(2)
        remote, schedule, location = _parse_format(fmt_cls, fmt_text)

        cards.append({
            "id": m.group("id"),
            "href": m.group("href"),
            "title": _strip_html(_match1(_TITLE_RE, body)),
            "company": _match1(_COMPANY_RE, body),
            "date": _match1(_DATE_RE, body),
            "salary_text": _match1(_SALARY_RE, body),
            "level": _strip_html(_match1(_LEVEL_RE, body)),
            "schedule": schedule,
            "remote": remote,
            "location": location,
        })
    return cards


def _match1(regex: re.Pattern, text: str) -> str:
    m = regex.search(text)
    return m.group(1) if m else ""


def _extract_jobposting(page_html: str) -> dict | None:
    for m in _LDJSON_RE.finditer(page_html):
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return data
    return None


class HirehiAdapter(SourceAdapter):
    name = "hirehi"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "text/html,application/xhtml+xml"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.category = str(source_cfg.get("category") or "development").strip("/")
        self.search_string = source_cfg.get("search_string") or "java"
        self.max_pages = int(source_cfg.get("max_pages", 5))

    def _list_url(self, page: int) -> str:
        url = f"{BASE}{LIST_PATH}/{self.category}"
        params = []
        if self.search_string:
            params.append("search=" + str(self.search_string))
        if page and page > 1:
            params.append(f"page={page}")
        if params:
            url += "?" + "&".join(params)
        return url

    def fetch(self) -> list[Vacancy]:
        vacancies: list[Vacancy] = []
        for page in range(1, self.max_pages + 1):
            url = self._list_url(page)
            page_html = self._get(url)
            cards = _parse_listing(page_html)
            if not cards:
                break
            for card in cards:
                v = self._to_vacancy(card)
                if v is not None:
                    vacancies.append(v)
            if len(cards) < 50:
                break
            time.sleep(self.delay)
        return vacancies

    def _to_vacancy(self, card: dict) -> Vacancy | None:
        title = (card.get("title") or "").strip()
        if not title:
            return None
        salary_from, salary_to, currency, gross = parse_salary(card.get("salary_text") or "")
        location = (card.get("location") or "").strip()
        moscow = "москв" in location.lower()
        return Vacancy(
            id=str(card.get("id") or ""),
            source=self.name,
            title=title,
            company=(card.get("company") or "").strip(),
            description="",
            url=urljoin(BASE, card.get("href") or ""),
            salary_from=salary_from,
            salary_to=salary_to,
            currency=currency,
            gross=gross,
            experience=_level_to_experience(card.get("level") or ""),
            schedule=card.get("schedule") or "",
            remote=bool(card.get("remote")),
            location=location,
            moscow=moscow,
            published_at=_iso(card.get("date") or ""),
            raw=card,
        )

    def enrich(self, v: Vacancy) -> None:
        if not v.url:
            return
        try:
            page_html = self._get(v.url)
        except Exception:
            return
        data = _extract_jobposting(page_html)
        if not data:
            return

        desc = _strip_html(data.get("description") or "")
        if desc:
            v.description = desc

        base_salary = data.get("baseSalary") or {}
        if isinstance(base_salary, dict):
            value = base_salary.get("value") or {}
            if isinstance(value, dict):
                value = value.get("value")
            elif isinstance(value, (int, float)):
                value = value
            else:
                value = None
            if isinstance(value, (int, float)):
                v.salary_from = int(value)
                v.salary_to = None
                v.currency = str(base_salary.get("currency") or "").upper()
                if v.currency == "RUB":
                    v.currency = "RUR"

        skills_raw = data.get("skills")
        if isinstance(skills_raw, str) and skills_raw.strip():
            skills = [s.strip() for s in re.split(r"[;,|]", skills_raw) if s.strip()]
            if skills:
                v.skills = list(dict.fromkeys(v.skills + skills))

        exp = data.get("experienceRequirements") or {}
        if isinstance(exp, dict) and exp.get("monthsOfExperience") is not None:
            v.experience = _months_to_experience(exp.get("monthsOfExperience"))

        emp = _EMPLOYMENT_MAP.get(str(data.get("employmentType") or "").upper(), "")
        if emp:
            v.employment = emp

        if str(data.get("jobLocationType") or "").upper() == "TELECOMMUTE":
            v.remote = True
            if not v.schedule:
                v.schedule = "remote"

        loc = data.get("jobLocation") or {}
        if isinstance(loc, dict):
            addr = loc.get("address") or {}
            city = addr.get("addressLocality", "")
            if city and city != v.location:
                if v.location:
                    v.location = v.location + ", " + city
                else:
                    v.location = city
                if "москв" in city.lower():
                    v.moscow = True

        org = data.get("hiringOrganization") or {}
        if isinstance(org, dict) and org.get("name") and not v.company:
            v.company = str(org["name"])

    def _get(self, url: str) -> str:
        last = None
        for attempt in range(self.max_retries):
            try:
                r = self.session.get(url, timeout=self.timeout)
                if r.status_code == 200:
                    return r.text
                if r.status_code in (403, 429):
                    time.sleep(2 * (attempt + 1))
                last = f"HTTP {r.status_code}"
            except Exception as e:
                last = str(e)
                time.sleep(1 + attempt)
        raise RuntimeError(f"hirehi: failed {url}: {last}")
