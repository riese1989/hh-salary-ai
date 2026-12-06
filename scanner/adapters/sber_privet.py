import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://privet.sber.ru"
GRAPHQL_URL = BASE + "/api-web/app-external-candidate-bff/graphql"
VACANCY_URL = BASE + "/platform/candidate/vacancy-search/{}"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

QUERY_GET_VACANCIES = """
query GetVacancies(
  $searchString: String
  $locations: [String!]
  $companies: [String!]
  $profAreas: [String!]
  $skip: Int!
  $take: Int!
) {
  getVacancies(
    searchString: $searchString
    locations: $locations
    companies: $companies
    profAreas: $profAreas
    skip: $skip
    take: $take
  ) {
    total
    vacancies {
      internalId
      requisitionId
      title
      company
      companyShortName
      publicationId
      publicationDate
      city
      region
      introduction
      duties
      requirements
      conditions
      specialization
      specializationId
      acceptHandicappedFlag
    }
  }
}
"""


def _iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _digits(phone: str) -> str:
    return re.sub(r"\D", "", str(phone or ""))


_code_provider = None


def set_code_provider(fn):
    global _code_provider
    _code_provider = fn


class SberPrivetAdapter(SourceAdapter):
    name = "sber_privet"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["User-Agent"] = BROWSER_UA
        self.phone = source_cfg.get("phone", "")
        self.search_string = source_cfg.get("search_string", "Java")
        self.per_page = int(source_cfg.get("per_page", 50))
        self.max_pages = int(source_cfg.get("max_pages", 20))

        session_file = source_cfg.get("session_file", "sber_privet_session.json")
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.session_file = (
            session_file if os.path.isabs(session_file) else os.path.join(root, session_file)
        )

    # --- session persistence ---
    def _save_cookies(self) -> None:
        cookies = [
            {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
            for c in self.session.cookies
        ]
        try:
            with open(self.session_file, "w", encoding="utf-8") as f:
                json.dump(cookies, f)
        except OSError:
            pass

    def _load_cookies(self) -> bool:
        if not os.path.exists(self.session_file):
            return False
        try:
            with open(self.session_file, "r", encoding="utf-8") as f:
                cookies = json.load(f)
        except (OSError, ValueError):
            return False
        for c in cookies:
            self.session.cookies.set(
                c.get("name"), c.get("value"), domain=c.get("domain"), path=c.get("path")
            )
        return True

    def _graphql(self, query: str, variables: dict) -> dict:
        last = None
        for attempt in range(self.max_retries):
            try:
                r = self.session.post(
                    GRAPHQL_URL,
                    json={"query": query, "variables": variables},
                    headers={"Accept": "application/json"},
                    timeout=self.timeout,
                    allow_redirects=False,
                )
                if r.status_code == 200:
                    data = r.json()
                    self._save_cookies()
                    if "errors" in data:
                        raise RuntimeError(f"sber_privet: graphql errors: {data['errors']}")
                    return data
                last = f"HTTP {r.status_code}"
                if r.status_code in (401, 403, 429):
                    time.sleep(2 * (attempt + 1))
                    continue
                last = f"HTTP {r.status_code}: {r.text[:200]}"
                break
            except RuntimeError:
                raise
            except Exception as e:
                last = str(e)
                time.sleep(1 + attempt)
        raise RuntimeError(f"sber_privet: graphql failed: {last}")

    def _session_valid(self) -> bool:
        try:
            data = self._graphql(
                QUERY_GET_VACANCIES,
                {"skip": 0, "take": 1},
            )
            return "data" in data
        except Exception:
            return False

    def _ensure_session(self) -> None:
        if self._load_cookies() and self._session_valid():
            return
        self.session.cookies.clear()
        self._login()

    def _login(self) -> None:
        sc = self.source_cfg
        phone_digits = _digits(self.phone)
        if phone_digits.startswith("8"):
            phone_digits = "7" + phone_digits[1:]

        r = self.session.get(BASE + "/platform/candidate", allow_redirects=True, timeout=self.timeout)
        m = re.search(r'action="([^"]+)"', r.text)
        if not m:
            raise RuntimeError("sber_privet: не удалось получить форму входа")

        action = m.group(1).replace("&amp;", "&")

        r2 = self.session.post(
            action,
            data={
                "radio-phone-email": "phone",
                "phone": phone_digits,
                "login": "Send the code",
            },
            allow_redirects=True,
            timeout=self.timeout,
        )
        m2 = re.search(r'action="([^"]+)"', r2.text)
        if not m2:
            raise RuntimeError("sber_privet: не удалось отправить номер телефона")

        code_action = m2.group(1).replace("&amp;", "&")

        code = sc.get("sms_code") or os.environ.get("SBER_PRIVET_SMS_CODE")
        if not code:
            if _code_provider is not None:
                code = (_code_provider(self.phone) or "").strip()
            else:
                try:
                    code = input(f"Введите код из SMS на {self.phone}: ").strip()
                except EOFError:
                    code = ""

        if not code:
            raise RuntimeError("sber_privet: код из SMS не указан")

        self.session.post(
            code_action,
            data={"password": code, "kc-sms-send": ""},
            allow_redirects=True,
            timeout=self.timeout,
        )
        self._save_cookies()
        if not any(c.name == "KEYCLOAK_IDENTITY" for c in self.session.cookies):
            raise RuntimeError(
                "sber_privet: вход не выполнен (неверный или истёкший SMS-код)"
            )

    # --- fetch ---
    def fetch(self) -> list[Vacancy]:
        self._ensure_session()
        sc = self.source_cfg
        days = int(
            sc.get("date_posted_days") or self.search_cfg.get("date_posted_days") or 0
        )
        variables = {
            "skip": 0,
            "take": self.per_page,
        }
        if self.search_string:
            variables["searchString"] = self.search_string
        for key in ("locations", "companies", "profAreas"):
            val = sc.get(key)
            if val:
                variables[key] = val

        vacancies: list[Vacancy] = []
        total = None
        for _ in range(self.max_pages):
            data = self._graphql(QUERY_GET_VACANCIES, variables)
            gv = (data.get("data") or {}).get("getVacancies") or {}
            total = int(gv.get("total") or 0)
            items = gv.get("vacancies") or []
            if not items:
                break
            for item in items:
                v = self._to_vacancy(item)
                if v is None:
                    continue
                if days and v.published_at:
                    pub = v.published_at
                    if pub.tzinfo is None:
                        pub = pub.replace(tzinfo=timezone.utc)
                    if datetime.now(timezone.utc) - pub > timedelta(days=days):
                        continue
                vacancies.append(v)
            variables["skip"] += len(items)
            if variables["skip"] >= total:
                break
            time.sleep(self.delay)

        return vacancies

    def _to_vacancy(self, item: dict) -> Vacancy | None:
        title = item.get("title") or ""
        if not title:
            return None
        internal_id = item.get("internalId") or ""
        description = "\n\n".join(
            x
            for x in (
                item.get("introduction"),
                item.get("duties"),
                item.get("requirements"),
                item.get("conditions"),
            )
            if x
        )
        location = ", ".join(x for x in (item.get("city"), item.get("region")) if x)
        return Vacancy(
            id=str(internal_id),
            source=self.name,
            title=title,
            company=item.get("company") or "",
            description=description,
            url=VACANCY_URL.format(internal_id) if internal_id else "",
            location=location,
            published_at=_iso(item.get("publicationDate")),
            raw=item,
        )
