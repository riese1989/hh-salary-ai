import ssl
import time

from requests.adapters import HTTPAdapter

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://job.alfabank.ru"
LIST_URL = BASE + "/api/vacancies"
DETAIL_URL = BASE + "/api/vacancies/{id}"

_EXP_MAP = {
    "custom_voc_5_entry_1": "noExperience",
    "custom_voc_5_entry_2": "between1And3",
    "custom_voc_5_entry_5": "between1And3",
    "custom_voc_5_entry_6": "between3And6",
    "custom_voc_5_entry_4": "moreThan6",
}

_ARCH_SCHEDULE = {
    "1001": "office",
    "1002": "hybrid",
    "1003": "remote",
    "1004": "remote",
}

_REMOTE_SEGMENTS = {"remote-job", "remotework"}


def _title_relevant(title: str, search_cfg: dict) -> bool:
    t = (title or "").lower()
    if "java" in t:
        return True
    titles = [x for x in (search_cfg or {}).get("titles", []) if x]
    return any(x.lower() in t for x in titles)


def _slug_parts(slug: str) -> tuple[str, str]:
    parts = (slug or "").strip("/").split("/")
    city = parts[0] if len(parts) > 0 else ""
    fmt = parts[1] if len(parts) > 1 else ""
    return city, fmt


class _SystemTrustAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = ssl.create_default_context()
        return super().init_poolmanager(*args, **kwargs)


class AlfaAdapter(SourceAdapter):
    name = "alfa"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        )
        self.session.mount("https://", _SystemTrustAdapter())

    def fetch(self) -> list[Vacancy]:
        per_page = int(self.source_cfg.get("per_page", 100))
        max_pages = int(self.source_cfg.get("max_pages", 5))
        query = self.source_cfg.get("search_string") or "java"

        vacancies: list[Vacancy] = []
        skip = 0
        total = None
        for _ in range(max_pages):
            data = self._get_json(
                LIST_URL, params={"text": query, "take": per_page, "skip": skip}
            )
            items = data.get("items", [])
            if not items:
                break
            for item in items:
                v = self._to_vacancy(item)
                if v is not None and _title_relevant(v.title, self.search_cfg):
                    vacancies.append(v)
            total = int(data.get("total", 0) or 0)
            skip += len(items)
            if skip >= total:
                break
            time.sleep(self.delay)

        return vacancies

    def _to_vacancy(self, item: dict) -> Vacancy | None:
        title = item.get("name") or ""
        if not title:
            return None
        slug = item.get("slug") or ""
        city, fmt = _slug_parts(slug)
        archetype = str(item.get("archetypeId") or "")

        remote = fmt in _REMOTE_SEGMENTS or archetype == "1003"
        schedule = "remote" if remote else _ARCH_SCHEDULE.get(archetype, "")
        moscow = str(item.get("cityId") or "") == "0100" or city == "moskva"
        location = "Москва" if moscow else ""

        blocks = [
            item.get("descriptionText"),
            item.get("requirements"),
            item.get("duties"),
            item.get("conditions"),
        ]
        description = "\n\n".join(str(b).strip() for b in blocks if b and str(b).strip())

        return Vacancy(
            id=str(item.get("id") or ""),
            source=self.name,
            title=title,
            company="Альфа-Банк",
            url=BASE + "/vacancies" + slug if slug else "",
            experience=_EXP_MAP.get(item.get("experienceId", ""), ""),
            schedule=schedule,
            remote=remote,
            location=location,
            moscow=moscow,
            description=description,
            raw=item,
        )

    def enrich(self, v: Vacancy) -> None:
        if not v.id:
            return
        try:
            data = self._get_json(DETAIL_URL.format(id=v.id))
        except Exception:
            return
        city = data.get("city")
        if isinstance(city, str) and city.strip():
            v.location = city.strip()
            v.moscow = v.moscow or city.strip().lower().startswith("москва")
        if not v.company or v.company == "Альфа-Банк":
            bl = data.get("businessLine")
            if isinstance(bl, str) and bl.strip():
                v.raw["businessLine"] = bl.strip()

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
        raise RuntimeError(f"alfa: failed {url}: {last}")
