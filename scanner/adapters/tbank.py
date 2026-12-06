import html
import re
import ssl
import time

from requests.adapters import HTTPAdapter

from ..model import Vacancy
from .base import SourceAdapter

GRAPHQL_URL = "https://candy-publisher.tbank.ru/api/public/graphql"
BASE = "https://www.tbank.ru"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

CATEGORY_SEGMENTS = {
    "tcareer_it": "it",
    "tcareer_back_office": "back-office",
    "tcareer_work_with_clients": "service",
}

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
    "ведущий": "moreThan6",
    "head": "moreThan6",
    "тимлид": "moreThan6",
    "team lead": "moreThan6",
}

_LEVEL_PRIORITY = {
    "noExperience": 1,
    "between1And3": 2,
    "between3And6": 3,
    "moreThan6": 4,
}

_TECH_KEYWORDS = [
    "java", "kotlin", "scala", "spring", "spring boot", "spring cloud",
    "quarkus", "micronaut", "vert.x", "kafka", "rabbitmq", "postgresql",
    "postgres", "mysql", "oracle", "mongodb", "redis", "cassandra",
    "elasticsearch", "kubernetes", "k8s", "docker", "openshift",
    "microservices", "microservice", "rest", "grpc", "aws", "gcp",
    "azure", "ci/cd", "jenkins", "gitlab", "terraform", "ansible",
    "hibernate", "jpa", "maven", "gradle", "sql", "nosql", "ai",
    "machine learning", "llm", "gpt", "kafka streams", "spark", "hadoop",
]

_REMOTE_TAGS = ("home", "remote", "удаленн", "удалённ")
_OFFICE_TAGS = ("office", "офис", "на месте")
_HYBRID_TAGS = ("hybrid", "гибрид")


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


def _parse_salary(raw: str | None) -> tuple[int | None, int | None, str]:
    if not raw:
        return None, None, ""
    s = str(raw).lower().replace("\u00a0", " ").replace("\u202f", " ")
    nums = [int(x.replace(" ", "")) for x in re.findall(r"\d[\d\s]*", s)]
    if not nums:
        return None, None, ""
    if "до" in s and "от" in s:
        lo, hi = nums[0], nums[-1]
        return lo, hi, "RUR"
    if "от" in s:
        return nums[0], None, "RUR"
    if "до" in s:
        return None, nums[0], "RUR"
    return nums[0], nums[0], "RUR"


def _experience_from_badges(badges: list[str]) -> str:
    best = ""
    for b in badges or []:
        code = _LEVEL_MAP.get(str(b).strip().lower(), "")
        if code and _LEVEL_PRIORITY.get(code, 0) > _LEVEL_PRIORITY.get(best, 0):
            best = code
    return best


def _format_from_tags(tags: list[dict]) -> tuple[bool, str]:
    slugs = [(t.get("slug") or "").lower() for t in (tags or [])]
    titles = [(t.get("title") or "").lower() for t in (tags or [])]
    all_text = " ".join(slugs + titles)
    remote = any(any(w in s for w in _REMOTE_TAGS) for s in slugs + titles)
    if remote:
        return True, "remote"
    hybrid = any(any(w in s for w in _HYBRID_TAGS) for s in slugs + titles)
    if hybrid:
        return False, "hybrid"
    office = any(any(w in s for w in _OFFICE_TAGS) for s in slugs + titles)
    if office:
        return False, "office"
    return False, ""


def _description_from_blocks(blocks: list[dict]) -> str:
    parts: list[str] = []
    for b in blocks or []:
        header = str(b.get("header") or "").strip()
        content = b.get("content") or []
        lines = []
        for c in content:
            if isinstance(c, dict):
                txt = c.get("description")
            else:
                txt = c
            txt = _strip_html(str(txt))
            if txt:
                lines.append(txt)
        if lines:
            if header:
                parts.append(header + ":\n" + "\n".join(lines))
            else:
                parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _extract_skills(description: str) -> list[str]:
    if not description:
        return []
    text = description.lower()
    found = []
    for kw in _TECH_KEYWORDS:
        if kw in text and kw not in found:
            found.append(kw)
    return found


class _SystemTrustAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = ssl.create_default_context()
        return super().init_poolmanager(*args, **kwargs)


def _city_slug(location: str, remote: bool) -> str:
    loc = (location or "").strip().lower()
    if not loc or remote:
        return "moscow"
    if "москв" in loc:
        return "moscow"
    if "санкт-петербург" in loc or "питер" in loc:
        return "saint-petersburg"
    return "moscow"


class TbankAdapter(SourceAdapter):
    name = "tbank"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "application/json"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.session.mount("https://", _SystemTrustAdapter())
        self.search_string = source_cfg.get("search_string") or "Java"
        self.per_page = int(source_cfg.get("per_page", 50))
        self.max_pages = int(source_cfg.get("max_pages", 10))
        self.categories = source_cfg.get("categories") or ["tcareer_it", "tcareer_back_office"]

    def fetch(self) -> list[Vacancy]:
        vacancies: list[Vacancy] = []
        skip = 0
        total = None
        for _ in range(self.max_pages):
            data = self._graphql(
                self._list_query(self.search_string, self.categories, self.per_page, skip)
            )
            payload = (data or {}).get("data") or {}
            pv2 = payload.get("publicationsV2") or {}
            items = pv2.get("items") or []
            if not items:
                break
            for item in items:
                v = self._to_vacancy(item)
                if v is not None and _title_relevant(v.title, self.search_cfg):
                    vacancies.append(v)
            total = int(pv2.get("totalCount") or 0)
            skip += len(items)
            if skip >= total:
                break
            time.sleep(self.delay)
        return vacancies

    def _to_vacancy(self, item: dict) -> Vacancy | None:
        vid = item.get("id") or ""
        title = item.get("title") or ""
        if not vid or not title:
            return None

        category = item.get("category") or ""
        seo_slug = item.get("seoSlug") or ""
        badges = list(item.get("badgeNames") or [])
        tags = item.get("tags") or []
        location = item.get("locationName") or ""

        remote, schedule = _format_from_tags(tags)
        experience = _experience_from_badges(badges)
        tag_skills = [str(t.get("title") or "").strip() for t in tags if str(t.get("title") or "").strip()]
        description = _description_from_blocks(item.get("descriptionBlocks") or [])
        skills = _extract_skills(description)
        if not skills:
            skills = tag_skills
        salary_from, salary_to, currency = _parse_salary(item.get("salary"))

        cat_seg = CATEGORY_SEGMENTS.get(category, "it")
        city = _city_slug(location, remote)
        url = f"{BASE}/career/{cat_seg}/vacancy/{city}/{seo_slug}/{vid}/"

        moscow = bool(location and "москв" in location.lower())

        return Vacancy(
            id=vid,
            source=self.name,
            title=title.strip(),
            company="Т-Банк",
            description=description,
            url=url,
            salary_from=salary_from,
            salary_to=salary_to,
            currency=currency,
            experience=experience,
            employment="full",
            schedule=schedule,
            remote=remote,
            location=location,
            moscow=moscow,
            skills=skills,
            raw=item,
        )

    @staticmethod
    def _list_query(search_query: str, categories: list[str], per_page: int, skip: int) -> str:
        or_clauses = ", ".join(f'{{ category: "{c}" }}' for c in categories)
        fparts = ['type: T_CAREER', 'status: ACTIVE', f'or: [{or_clauses}]']
        if search_query:
            fparts.append(f'searchQuery: "{search_query}"')
        filter_str = ", ".join(fparts)
        return (
            'query { publicationsV2(filter: { %s }, pageOptions: { pageSize: %d, skip: %d }) {'
            " totalCount items { __typename id"
            " ... on TCareerPublication {"
            " title salary locationName seoSlug segmentType category badgeNames"
            " tags { slug title }"
            " descriptionBlocks { header type content { description } }"
            " }"
            " } } }"
            % (filter_str, per_page, skip)
        )

    def _graphql(self, query: str) -> dict:
        last = None
        for attempt in range(self.max_retries):
            try:
                r = self.session.post(
                    GRAPHQL_URL,
                    json={"query": query},
                    timeout=self.timeout,
                )
                if r.status_code == 200:
                    return r.json()
                if r.status_code in (403, 429):
                    time.sleep(2 * (attempt + 1))
                last = f"HTTP {r.status_code}: {r.text[:200]}"
            except Exception as e:
                last = str(e)
                time.sleep(1 + attempt)
        raise RuntimeError(f"tbank: failed {GRAPHQL_URL}: {last}")
