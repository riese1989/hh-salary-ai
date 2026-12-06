import re
from datetime import datetime, timedelta, timezone

from .currency import merged_rates, max_salary_rur, to_rur
from .model import Vacancy


def _lower(s) -> str:
    return str(s or "").lower()


def _norm(s) -> str:
    return re.sub(r"[\s\-_/\\.,()]+", " ", _lower(s)).strip()


def _has_any(text: str, tokens: list[str]) -> bool:
    t = _lower(text)
    return any(_lower(tok) in t for tok in tokens if tok)


def _has_word(text: str, word: str) -> bool:
    return _norm(word) in set(_norm(text).split())


def _has_employment_type(text: str, types: list[str]) -> bool:
    t = _lower(text)
    for tok in types:
        tok = _lower(tok).strip()
        if not tok:
            continue
        if tok == "ип":
            if re.search(r"\bип\b", t):
                return True
        elif tok in t:
            return True
    return False


_SKILL_ALIASES = {
    "java": [r"\bjava\b"],
    "spring": [r"spring"],
    "spring boot": [r"spring"],
    "postgresql": [r"postgres"],
    "kafka": [r"kafka"],
    "kubernetes": [r"kubernetes", r"k8s"],
    "docker": [r"docker"],
    "microservices": [r"microservice"],
    "resilience4j": [r"resilience"],
    "ai": [r"\bai\b", r"gpt", r"llm", r"machine learning"],
}


def _skill_matches(skill: str, text: str) -> bool:
    key = _norm(skill)
    patterns = _SKILL_ALIASES.get(key, [re.escape(key)])
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


_HOURLY_RE = re.compile(
    r"(\d[\d\s\u00a0]*)\s*"
    r"([₽$€]|руб\.?|рублей|rur|rub|usd|eur|тенге|kzt|сум|byn)?\s*"
    r"(?:/|\s)*"
    r"(?:в\s*час|за\s*час|per\s*hour|/hour|час)\b",
    re.IGNORECASE,
)

_CURRENCY_TOKENS = {
    "₽": "RUR", "руб": "RUR", "рублей": "RUR", "rur": "RUR", "rub": "RUR",
    "$": "USD", "usd": "USD",
    "€": "EUR", "eur": "EUR",
    "тенге": "KZT", "kzt": "KZT",
    "сум": "UZS",
    "byn": "BYN",
}


def hourly_rate_rur(text: str, rates: dict | None = None) -> int | None:
    if not text:
        return None
    best: int | None = None
    for m in _HOURLY_RE.finditer(text):
        num = int(re.sub(r"[\s\u00a0]", "", m.group(1)))
        cur_raw = (m.group(2) or "").strip().lower().rstrip(".")
        cur = _CURRENCY_TOKENS.get(cur_raw, "RUR")
        rur = to_rur(num, cur, rates)
        if rur is not None and (best is None or rur > best):
            best = rur
    return best


def apply_filters(v: Vacancy, search: dict) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    title = _lower(v.title)
    title_n = _norm(v.title)

    titles = [t for t in search.get("titles", []) if t]
    if titles and not _has_word(v.title, "java") and not _has_any(title_n, titles):
        return False, ["title_not_matched"]

    if any(_norm(tok) in title_n for tok in search.get("exclude_titles", []) if tok):
        return False, ["exclude_title"]

    sal = search.get("salary", {})
    rates = merged_rates(sal.get("currency_rates"))
    min_sal = sal.get("min")
    if min_sal:
        max_rur = max_salary_rur(v.salary_from, v.salary_to, v.currency, rates)
        if max_rur and max_rur < int(min_sal):
            return False, ["salary_below_min"]

    hourly_min = sal.get("hourly_min")
    if hourly_min:
        hourly = hourly_rate_rur(f"{v.title} {v.description}", rates)
        if hourly is not None and hourly < int(hourly_min):
            return False, ["hourly_below_min"]

    exp_allowed = [e.lower() for e in search.get("experience", [])]
    if exp_allowed and v.experience and v.experience.lower() not in exp_allowed:
        return False, ["experience"]

    emp_allowed = [e.lower() for e in search.get("employment", [])]
    if emp_allowed and v.employment and v.employment.lower() not in emp_allowed:
        return False, ["employment"]

    if search.get("employment_only_tk") and _has_employment_type(
        f"{v.title} {v.description}", search.get("exclude_employment", [])
    ):
        return False, ["employment_type"]

    if v.relocation:
        return False, ["relocation"]

    if v.business_trips:
        return False, ["business_trips"]

    loc = search.get("location", {})
    area = loc.get("area")
    if area:
        in_area = v.moscow or _has_any(v.location, [area])
        remote_ok = bool(loc.get("remote")) and v.remote
        has_info = v.moscow or v.remote or bool((v.location or "").strip())
        if has_info and not in_area and not remote_ok:
            return False, ["location"]

    skills_must = [s for s in search.get("skills_must", []) if s]
    if skills_must and v.skills:
        skill_text = _norm(" ".join(v.skills) + " " + v.title + " " + v.description)
        matched = sum(1 for s in skills_must if _skill_matches(s, skill_text))
        min_matched = int(search.get("skills_must_min", 2))
        if matched < min_matched:
            return False, ["skills_must_missing"]

    return True, reasons


def has_exclude_keywords(v: Vacancy, search: dict) -> bool:
    text = _lower(f"{v.title} {v.description}")
    return _has_any(text, search.get("exclude_keywords", []))


def is_too_old(v: Vacancy, search: dict) -> bool:
    days = search.get("date_posted_days")
    if not days or not v.published_at:
        return False
    now = datetime.now(timezone.utc)
    pub = v.published_at
    if pub.tzinfo is None:
        pub = pub.replace(tzinfo=timezone.utc)
    return now - pub > timedelta(days=int(days))


_FOREIGN_LOCATION_TOKENS = [
    # Latin / English
    "london", "united kingdom", "great britain", "uk", "england", "germany", "berlin",
    "munich", "france", "paris", "spain", "madrid", "barcelona", "portugal", "lisbon",
    "netherlands", "amsterdam", "poland", "warsaw", "krakow", "czech", "prague",
    "romania", "bucharest", "iasi", "serbia", "belgrade", "cyprus", "limassol",
    "georgia", "tbilisi", "armenia", "yerevan", "turkey", "istanbul", "uae", "dubai",
    "united states", "usa", "new york", "canada", "israel", "tel aviv",
    "kazakhstan", "almaty", "astana", "uzbekistan", "tashkent", "belarus", "minsk",
    "latvia", "riga", "estonia", "tallinn", "lithuania", "vilnius", "finland",
    "sweden", "norway", "denmark", "italy", "austria", "switzerland", "singapore",
    # Cyrillic
    "лондон", "великобритани", "англи", "германи", "берлин", "мюнхен",
    "франци", "париж", "испани", "мадрид", "барселон", "португали", "лиссабон",
    "нидерланд", "амстердам", "польш", "варшав", "краков", "чехи", "праг",
    "румыни", "бухарест", "яссы", "серби", "белград", "кипр", "лимассол",
    "грузи", "тбилиси", "армени", "ереван", "турци", "стамбул", "оаэ", "дубай",
    "сша", "нью-йорк", "канад", "израил", "тель-авив",
    "казахстан", "алматы", "астана", "узбекистан", "ташкент", "беларус", "минск",
    "латви", "риг", "эстон", "таллин", "литв", "вильнюс", "финлянди",
    "швеци", "норвеги", "дани", "итали", "австри", "швейцари", "сингапур",
]


def is_foreign_location(text: str) -> bool:
    return _has_any(text, _FOREIGN_LOCATION_TOKENS)


def is_foreign_office(v: Vacancy, search: dict) -> bool:
    """True, если вакансия офисная/гибридная и за пределами целевой локации (Москва/РФ)."""
    loc = search.get("location", {})
    area = loc.get("area")
    if not area:
        return False
    if v.remote:
        return False
    if v.moscow:
        return False
    text = _lower(f"{v.location} {v.title} {v.description}")
    if "москв" in text or _has_any(v.location, [area]):
        return False
    return is_foreign_location(text)


def detect_language(text: str) -> str:
    """Грубо определяет язык вакансии: 'en' если преобладает латиница, иначе 'ru'."""
    if not text:
        return "ru"
    cyr = len(re.findall(r"[а-яё]", text, re.IGNORECASE))
    lat = len(re.findall(r"[a-z]", text, re.IGNORECASE))
    if lat > cyr and lat >= 12:
        return "en"
    return "ru"
