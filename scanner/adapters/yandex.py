import html
import json
import re
from datetime import datetime
from urllib.parse import urljoin

from ..model import Vacancy
from .base import SourceAdapter

BASE = "https://yandex.ru"
SEARCH_URL = BASE + "/jobs/vacancies"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

_ID_RE = re.compile(r"-(\d+)(?:[?#]|$)")


def _strip_html(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _detect_experience(text: str) -> str:
    t = (text or "").lower()
    if "без опыта" in t or "нет опыта" in t:
        return "noExperience"
    m = re.search(r"\bот\s+(\d+)\s*лет", t)
    if m:
        years = int(m.group(1))
        if years >= 6:
            return "moreThan6"
        if years >= 3:
            return "between3And6"
        return "between1And3"
    if re.search(r"\bот\s+(\d+)\s*год", t):
        return "between1And3"
    return ""


def _map_work_mode(text: str) -> tuple[bool, str]:
    t = (text or "").lower()
    remote = "удал" in t
    if "гибрид" in t:
        return remote, "hybrid"
    if remote:
        return True, "remote"
    if "офис" in t:
        return False, "office"
    return remote, ""


def _card_meta_to_fields(meta: list[list[dict]]) -> tuple[str, bool, str, bool, list[str]]:
    location = ""
    moscow = False
    remote = False
    schedule = ""
    skills: list[str] = []

    for group in meta:
        if not group:
            continue
        hrefs = [g.get("href", "") for g in group]
        joined = " ".join(hrefs)
        texts = [g.get("text", "") for g in group]
        if "city" in joined:
            parts = []
            for g in group:
                aria = g.get("aria_label", "")
                if aria:
                    m = re.search(r"в городах:\s*(.+)", aria)
                    if m:
                        parts.extend(p.strip() for p in m.group(1).split(",") if p.strip())
                else:
                    t = g.get("text", "").strip()
                    if t and not re.match(r"^и ещё", t):
                        parts.append(t)
            parts = list(dict.fromkeys(p for p in parts if p))
            location = ", ".join(parts)
            moscow = "москв" in location.lower()
        elif "work_modes" in joined:
            remote, schedule = _map_work_mode(" ".join(texts))
        elif "skills" in joined:
            for g in group:
                aria = g.get("aria_label", "")
                if aria:
                    m = re.search(r"с навыками:\s*(.+)", aria)
                    if m:
                        skills.extend(s.strip() for s in m.group(1).split(",") if s.strip())
                else:
                    t = g.get("text", "").strip()
                    if t and not re.match(r"^и ещё", t):
                        skills.append(t)

    skills = list(dict.fromkeys(s for s in skills if s))
    return location, moscow, remote, schedule, skills


def _extract_cards(page) -> list[dict]:
    return page.evaluate(
        """
        () => Array.from(document.querySelectorAll("article.VacancySnippet-module__wEt6Qq__wrapper")).map(card => {
            const titleEl = card.querySelector("a.VacancySnippet-module__wEt6Qq__titleLink");
            const serviceEl = card.querySelector(".VacancySnippetHeader-module__31JJ1q__headerTitle");
            const descEl = card.querySelector("p.Text_color_secondary.Text_typography_bodyM");
            const meta = Array.from(card.querySelectorAll(".VacancyMetaTags-module__orvNMa__tagGroup")).map(g =>
                Array.from(g.querySelectorAll("a")).map(a => ({
                    text: a.textContent.trim(),
                    href: a.getAttribute("href") || "",
                    aria_label: a.getAttribute("aria-label") || ""
                }))
            );
            return {
                title: titleEl ? titleEl.textContent.trim() : "",
                href: titleEl ? titleEl.getAttribute("href") || "" : "",
                service: serviceEl ? serviceEl.textContent.trim() : "",
                description: descEl ? descEl.textContent.trim() : "",
                meta: meta
            };
        })
        """
    )


class YandexAdapter(SourceAdapter):
    name = "yandex"

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        super().__init__(source_cfg, runtime, search_cfg)
        self.session.headers["Accept"] = "text/html,application/xhtml+xml"
        self.session.headers["User-Agent"] = BROWSER_UA
        self.search_string = source_cfg.get("search_string") or "java"
        self.profile = source_cfg.get("profile") or "yandex_profile"
        self.headless = bool(source_cfg.get("headless", True))
        self.max_scrolls = int(source_cfg.get("max_scrolls", 20))
        self.scroll_delay_ms = int(source_cfg.get("scroll_delay_ms", 800))

    def fetch(self) -> list[Vacancy]:
        from playwright.sync_api import sync_playwright

        url = f"{SEARCH_URL}?from=jobs&text={self.search_string}"
        cards: list[dict] = []

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=self.profile,
                headless=self.headless,
                viewport={"width": 1366, "height": 900},
                args=["--disable-blink-features=AutomationControlled"],
            )
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_selector(
                    "article.VacancySnippet-module__wEt6Qq__wrapper", timeout=20000
                )
                seen = 0
                for _ in range(self.max_scrolls):
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    page.wait_for_timeout(self.scroll_delay_ms)
                    current = page.query_selector_all(
                        "article.VacancySnippet-module__wEt6Qq__wrapper"
                    )
                    if len(current) == seen:
                        break
                    seen = len(current)
                cards = _extract_cards(page)
            finally:
                context.close()

        vacancies: list[Vacancy] = []
        for c in cards:
            title = (c.get("title") or "").strip()
            if not title:
                continue
            href = (c.get("href") or "").strip()
            m = _ID_RE.search(href)
            vid = m.group(1) if m else ""
            location, moscow, remote, schedule, skills = _card_meta_to_fields(
                c.get("meta") or []
            )
            service = (c.get("service") or "").strip()
            v = Vacancy(
                id=vid,
                source=self.name,
                title=title,
                company="Яндекс",
                description=(c.get("description") or "").strip(),
                url=urljoin(BASE, href.split("?")[0]),
                schedule=schedule,
                remote=remote,
                location=location,
                moscow=moscow,
                skills=skills,
                raw={"service": service, "href": href},
            )
            self.enrich(v)
            vacancies.append(v)
        return vacancies

    def enrich(self, v: Vacancy) -> None:
        if v.description and v.published_at and v.experience:
            return
        if not v.url:
            return
        try:
            r = self.session.get(v.url, timeout=self.timeout)
            if r.status_code != 200:
                return
            text = r.text
        except Exception:
            return

        data = None
        for m in re.finditer(
            r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
            text,
            re.DOTALL,
        ):
            try:
                d = json.loads(m.group(1))
            except Exception:
                continue
            if isinstance(d, dict) and d.get("@type") == "JobPosting":
                data = d
                break

        if not data:
            return

        desc = _strip_html(data.get("description") or "")
        if not desc:
            desc = _strip_html(data.get("responsibilities") or "")
        quals = _strip_html(data.get("qualifications") or "")
        if quals:
            desc = (desc + "\nТребования:\n" + quals).strip()

        if desc:
            v.description = desc

        ident = data.get("identifier") or {}
        if isinstance(ident, dict) and ident.get("value") and not v.id:
            v.id = str(ident["value"])

        org = data.get("hiringOrganization") or {}
        if isinstance(org, dict) and org.get("name"):
            v.raw["organization"] = org["name"]

        locs = data.get("jobLocation") or []
        if isinstance(locs, dict):
            locs = [locs]
        cities = []
        for loc in locs:
            if not isinstance(loc, dict):
                continue
            addr = loc.get("address") or {}
            city = addr.get("addressLocality", "")
            if city:
                cities.append(city)
        if cities:
            v.location = ", ".join(cities)
            v.moscow = v.moscow or any("москв" in c.lower() for c in cities)

        skills_raw = data.get("skills")
        if isinstance(skills_raw, str) and skills_raw.strip():
            v.skills = list(dict.fromkeys(list(v.skills) + [skills_raw.strip()]))
        elif isinstance(skills_raw, list):
            v.skills = list(dict.fromkeys(list(v.skills) + [str(s).strip() for s in skills_raw if str(s).strip()]))

        exp = _detect_experience(text)
        if not exp:
            exp = _detect_experience(_strip_html(data.get("description") or "") + " " + desc)
        if not exp:
            exp = _detect_experience(desc)
        if exp:
            v.experience = exp

        posted = data.get("datePosted")
        if posted and not v.published_at:
            try:
                v.published_at = datetime.fromisoformat(str(posted))
            except ValueError:
                pass

        service = v.raw.get("service", "")
        if service and service != "Яндекс" and "Подразделение" not in v.description:
            v.description = f"Подразделение: {service}\n" + v.description
