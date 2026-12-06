import time
from datetime import datetime

from ..model import Vacancy
from .base import SourceAdapter

LIST_URL = "https://api.hh.ru/vacancies"
DETAIL_URL = "https://api.hh.ru/vacancies/{id}"
TOKEN_URL = "https://hh.ru/oauth/token"


def _iso(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


class HHAdapter(SourceAdapter):
    name = "hh"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.client_id = source_cfg.get("client_id", "") or ""
        self.client_secret = source_cfg.get("client_secret", "") or ""
        self._token: str | None = None
        self._token_expiry = 0.0

    def _ensure_token(self) -> None:
        if not self.client_id or not self.client_secret:
            return
        if self._token and time.time() < self._token_expiry - 60:
            return
        r = self.session.post(
            TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            timeout=self.timeout,
        )
        if r.status_code != 200:
            raise RuntimeError(f"hh: token request failed: HTTP {r.status_code}: {r.text[:200]}")
        data = r.json()
        self._token = data.get("access_token")
        self._token_expiry = time.time() + int(data.get("expires_in", 1209600))

    def fetch(self) -> list[Vacancy]:
        search = self.search_cfg
        per_page = 100
        max_pages = int(self.source_cfg.get("max_pages", 5))
        params = self._build_params(search, per_page)

        vacancies: list[Vacancy] = []
        for page in range(max_pages):
            params["page"] = page
            data = self._get_json(LIST_URL, params=params)
            items = data.get("items", [])
            if not items:
                break
            for item in items:
                v = self._list_to_vacancy(item)
                if v is not None:
                    self._enrich_detail(v)
                    vacancies.append(v)
            if page + 1 >= data.get("pages", 1):
                break
            time.sleep(self.delay)

        return vacancies

    def _build_params(self, search: dict, per_page: int) -> dict:
        sal = search.get("salary", {})
        params = {
            "text": "Java",
            "search_field": "name",
            "per_page": per_page,
            "order_by": "publication_time",
        }
        exp = search.get("experience", [])
        if exp:
            params["experience"] = exp
        emp = search.get("employment", [])
        if emp:
            params["employment"] = emp
        if sal.get("only_with_salary", True):
            params["only_with_salary"] = "true"
        if sal.get("min"):
            params["salary"] = sal["min"]
        if sal.get("currency"):
            params["currency"] = sal["currency"]
        days = search.get("date_posted_days")
        if days:
            params["period"] = days
        return params

    def _list_to_vacancy(self, item: dict) -> Vacancy | None:
        salary = item.get("salary") or {}
        schedule = (item.get("schedule") or {}).get("id", "")
        return Vacancy(
            id=str(item.get("id")),
            source=self.name,
            title=item.get("name", ""),
            company=(item.get("employer") or {}).get("name", ""),
            url=item.get("alternate_url", ""),
            salary_from=salary.get("from"),
            salary_to=salary.get("to"),
            currency=salary.get("currency", ""),
            gross=salary.get("gross"),
            experience=(item.get("experience") or {}).get("id", ""),
            employment=(item.get("employment") or {}).get("id", ""),
            schedule=schedule,
            remote=schedule == "remote",
            location=(item.get("area") or {}).get("name", ""),
            published_at=_iso(item.get("published_at", "")),
            raw=item,
        )

    def _enrich_detail(self, v: Vacancy) -> None:
        if not v.id:
            return
        try:
            data = self._get_json(DETAIL_URL.format(id=v.id))
        except Exception:
            return
        v.description = data.get("description", "") or ""
        skills = data.get("key_skills") or []
        v.skills = [s.get("name", "") for s in skills if s.get("name")]
        v.raw = data

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        last = None
        for attempt in range(self.max_retries):
            try:
                self._ensure_token()
                headers = {}
                if self._token:
                    headers["Authorization"] = f"Bearer {self._token}"
                r = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
                if r.status_code == 200:
                    return r.json()
                body = r.text[:400]
                if r.status_code in (403, 423, 429):
                    wait = 5 * (attempt + 1)
                    retry_after = r.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        wait = int(retry_after)
                    last = f"HTTP {r.status_code}: {body}"
                    time.sleep(wait)
                    continue
                last = f"HTTP {r.status_code}: {body}"
                break
            except Exception as e:
                last = str(e)
                time.sleep(1 + attempt)
        raise RuntimeError(f"hh: failed {url}: {last}")
