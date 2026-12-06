import html
import re
import time
from datetime import datetime

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://team.vk.company"
LIST_URL = BASE + "/career/api/v2/vacancies/"
VACANCY_URL = BASE + "/vacancy/{id}/"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_LEVEL_MAP = {
    "senior": "moreThan6",
    "lead": "moreThan6",
    "team lead": "moreThan6",
    "ведущий": "moreThan6",
    "старший": "moreThan6",
    "middle": "between3And6",
    "junior": "between1And3",
    "младший": "between1And3",
    "intern": "noExperience",
    "стажер": "noExperience",
    "стажёр": "noExperience",
}

_WORK_FORMAT_SCHEDULE = {
    "гибкий": "flexible",
    "комбинированный": "hybrid",
    "офисный": "office",
    "дистанционный": "remote",
    "удаленный": "remote",
    "удалённый": "remote",
    "полный": "fullDay",
}

_REMOTE_FORMATS = {"дистанционный", "удаленный", "удалённый"}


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


class VKAdapter(SourceAdapter):
    name = "vk"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.search_string = source_cfg.get("search_string") or "java"
        self.per_page = int(source_cfg.get("per_page", 100))
        self.max_pages = int(source_cfg.get("max_pages", 5))

    def fetch(self) -> list[Vacancy]:
        vacancies: list[Vacancy] = []
        offset = 0
        for _ in range(self.max_pages):
            data = self._get_json(
                LIST_URL, params={"title": self.search_string, "limit": self.per_page, "offset": offset}
            )
            items = data.get("results", [])
            if not items:
                break
            for item in items:
                v = self._to_vacancy(item)
                if v is not None and _title_relevant(v.title, self.search_cfg):
                    self._enrich_detail(v)
                    vacancies.append(v)
                    time.sleep(self.delay)
            total = int(data.get("count", 0) or 0)
            offset += len(items)
            if offset >= total:
                break
            time.sleep(self.delay)
        return vacancies

    def _to_vacancy(self, item: dict) -> Vacancy | None:
        title = item.get("title") or ""
        if not title:
            return None
        group = item.get("group") or {}
        town = item.get("town") or {}
        work_format = (item.get("work_format") or "").strip().lower()
        remote = bool(item.get("remote")) or work_format in _REMOTE_FORMATS
        location = town.get("name", "") or ""
        skills = [t.get("name", "") for t in (item.get("tags") or []) if t.get("name")]
        return Vacancy(
            id=str(item.get("id") or ""),
            source=self.name,
            title=title,
            company=group.get("name", ""),
            url=VACANCY_URL.format(id=item.get("id")) if item.get("id") else "",
            schedule=_WORK_FORMAT_SCHEDULE.get(work_format, work_format),
            remote=remote,
            location=location,
            moscow=(location or "").lower().startswith("москва"),
            skills=skills,
            raw=item,
        )

    def _enrich_detail(self, v: Vacancy) -> None:
        if not v.id:
            return
        try:
            text = self._get_text(VACANCY_URL.format(id=v.id))
        except Exception:
            return
        if not text:
            return

        m = re.search(r'<div class="article" itemprop="description">(.*?)<div class="page-control">', text, re.DOTALL)
        if m:
            desc = _strip_html(m.group(1))
            if desc:
                v.description = desc

        m = re.search(r'<meta itemprop="datePosted" content="([^"]+)"', text)
        if m:
            try:
                v.published_at = datetime.fromisoformat(m.group(1).strip())
            except (ValueError, TypeError):
                pass

        m = re.search(r"Уровень</h4>(.*?)График работы", text, re.DOTALL)
        if m:
            tags = re.findall(r'<div class="vacancy-tag">([^<]+)</div>', m.group(1))
            if tags:
                v.experience = _LEVEL_MAP.get(tags[0].strip().lower(), "")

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
        raise RuntimeError(f"vk: failed {url}: {last}")

    def _get_text(self, url: str) -> str:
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
        raise RuntimeError(f"vk: failed {url}: {last}")
