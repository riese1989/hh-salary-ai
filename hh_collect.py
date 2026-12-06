"""Сбор вакансий hh.ru через браузер (Playwright) вместо недоступного API.

Сценарий:
1. Скрипт открывает реальный браузер с постоянным профилем (сохранённая авторизация hh.ru).
2. Дожидается загрузки результатов поиска и автоматически собирает ссылки со страницы,
   открывает каждую вакансию и вытаскивает полный текст + метаданные.
3. Применяет фильтр и сохраняет результат в JSON-файл и HTML-отчёт.
Первый запуск (если нет авторизации) — с флагом --interactive для ручного входа.
"""

import argparse
import html
import json
import re
import sys
import time
from datetime import datetime, timedelta
from urllib.parse import quote

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

from scanner.config import Config
from scanner.company import analyze_company
from scanner.cover import generate_cover_letter
from scanner.currency import merged_rates, max_salary_rur
from scanner.filters import _has_any, _has_employment_type, _norm, _skill_matches, hourly_rate_rur
from scanner.llm import chat_json

PROFILE_DIR = "hh_profile"
DEFAULT_OUT = "hh_vacancies.json"
DEFAULT_HTML = "hh_report.html"

RU_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}

SELECTORS = {
    "title": ["h1[data-qa='vacancy-title']", "h1"],
    "company": [
        "a[data-qa='vacancy-company-name']",
        "span[data-qa='vacancy-company-name']",
        "[data-qa='vacancy-company-name']",
    ],
    "salary": [".vacancy-salary", "[data-qa='vacancy-salary']", ".vacancy-salary-redesigned"],
    "description": ["[data-qa='vacancy-description']", ".g-content", "[data-qa='vacancy-description'] *"],
    "skills": ["[data-qa='skills-element']", ".bloko-tag"],
    "address": [
        "[data-qa='vacancy-view-location']",
        "[data-qa='vacancy-view-raw-address']",
        ".vacancy-address-text",
    ],
}

SEARCH_URL_TEMPLATE = "https://hh.ru/search/vacancy"


def build_search_url(search: dict) -> str:
    params = [
        ("text", "Java"),
        ("search_field", "name"),
        ("order_by", "publication_time"),
        ("search_period", str(search.get("date_posted_days", 7))),
    ]
    for key in ("experience", "employment"):
        for value in search.get(key, []):
            params.append((key, value))
    query = "&".join(f"{k}={quote(str(v))}" for k, v in params)
    return f"{SEARCH_URL_TEMPLATE}?{query}"


def parse_salary(raw: str):
    raw = (raw or "").strip()
    low = raw.lower()
    if not raw or "договор" in low:
        return None, None, "", None
    cur = ""
    if "₽" in raw or "руб" in low or "rur" in low:
        cur = "RUR"
    elif "$" in raw or "usd" in low:
        cur = "USD"
    elif "€" in raw or "eur" in low:
        cur = "EUR"
    elif "₸" in raw or "тенге" in low or "kzt" in low or "тг" in low:
        cur = "KZT"
    elif "сум" in low or "сўм" in low or "uzs" in low:
        cur = "UZS"
    elif "белорус" in low or "byn" in low:
        cur = "BYN"
    gross = None
    if "до вычета" in low or "gross" in low:
        gross = True
    elif "на руки" in low or "net" in low:
        gross = False
    nums = sorted({int(re.sub(r"[\s\u00a0]", "", n)) for n in re.findall(r"\d[\d\s\u00a0]*", raw)})
    if not nums:
        return None, None, cur, gross
    from_v = to_v = None
    if len(nums) >= 2:
        from_v, to_v = nums[0], nums[-1]
    else:
        val = nums[0]
        if re.search(r"\bот\b", low):
            from_v = val
        elif re.search(r"\bдо\b", low) and not re.search(r"\bдо\b\s*(вычета|налогов)", low):
            to_v = val
        else:
            from_v = val
    return from_v, to_v, cur, gross


def detect_experience(text: str) -> str:
    m = re.search(r"(?:требуемый опыт работы|опыт работы)[:\s]*([^\n]+)", text, re.I)
    s = (m.group(1) if m else text).lower()
    if re.search(r"нет опыта|без опыта", s):
        return "noExperience"
    if re.search(r"1\s*[–-]\s*3", s):
        return "between1And3"
    if re.search(r"3\s*[–-]\s*6", s):
        return "between3And6"
    if re.search(r"более\s*6|свыше\s*6", s):
        return "moreThan6"
    return ""


def detect_employment(text: str) -> str:
    s = text.lower()
    if "полная занятость" in s:
        return "full"
    if "частичная занятость" in s:
        return "part"
    if "проектная работа" in s or "проектная занятость" in s:
        return "project"
    if "стажировка" in s:
        return "probation"
    if "волонтерство" in s or "волонтёрство" in s:
        return "volunteer"
    return ""


_REMOTE_NEG_BEFORE = re.compile(r"\b(?:без|не|исключ\w*)\b")
_REMOTE_NEG_AFTER = re.compile(r"\bне\s+(?:предусмотрен\w*|рассматрива\w*|предполага\w*)")
_HYBRID_RE = re.compile(r"\bгибрид\w*|\bhybrid\b")


def _has_remote(text: str) -> bool:
    s = (text or "").lower()
    if _HYBRID_RE.search(s):
        return False
    if re.search(r"\bremote\b", s):
        return True
    for m in re.finditer(r"удал[её]нн\w*", s):
        before = s[max(0, m.start() - 50):m.start()]
        after = s[m.end():m.end() + 60]
        if _REMOTE_NEG_BEFORE.search(before) or _REMOTE_NEG_AFTER.search(after):
            continue
        return True
    return False


def detect_schedule(text: str) -> list[str]:
    s = text.lower()
    out = []
    if _HYBRID_RE.search(s):
        out.append("hybrid")
    if _has_remote(s):
        out.append("remote")
    if "на месте работодателя" in s or "в офисе" in s:
        out.append("office")
    if "гибкий график" in s:
        out.append("flexible")
    if "полный день" in s:
        out.append("fullDay")
    if "сменный график" in s:
        out.append("shift")
    return out


def detect_location(text: str, address: str, published_raw: str = ""):
    city_src = ((address or "") + " " + (published_raw or "")).lower()
    full = (city_src + " " + (text or "")).lower()
    moscow = "москв" in city_src
    remote = _has_remote(full)
    relocation = "релокац" in full
    business_trips = "командировк" in full
    return moscow, remote, relocation, business_trips


def parse_published(body: str):
    m = re.search(r"опубликована\s*(.+?)(?:\n|$)", body, re.I)
    if not m:
        return None, ""
    raw = m.group(1).strip()
    low = raw.lower()
    now = datetime.now()
    if "сегодня" in low:
        return now, raw
    if "вчера" in low:
        return now - timedelta(days=1), raw
    mm = re.search(r"(\d{1,2})\s+([а-яё]+)\s+(\d{4})", low)
    if mm:
        month = RU_MONTHS.get(mm.group(2))
        if month:
            return datetime(int(mm.group(3)), month, int(mm.group(1))), raw
    return None, raw


def title_ok(title: str, search: dict):
    tn = _norm(title)
    has_java = "java" in title.lower()
    has_title = any(_norm(t) in tn for t in search.get("titles", []) if t)
    if not has_java and not has_title:
        return False, "title_not_matched"
    for tok in search.get("exclude_titles", []):
        if tok and _norm(tok) in tn:
            return False, "exclude_title"
    return True, ""


def classify(d: dict, search: dict):
    reasons: list[str] = []
    flags: list[str] = []

    ok, reason = title_ok(d["title"], search)
    if not ok:
        reasons.append(reason)

    text = f"{d['title']} {d['description']}".lower()
    if _has_any(text, search.get("exclude_keywords", [])):
        reasons.append("exclude_keywords")

    sal_cfg = search.get("salary", {})
    rates = merged_rates(sal_cfg.get("currency_rates"))
    sal_min = int(sal_cfg.get("min", 300000))
    if d["salary_from"] or d["salary_to"]:
        mx = max_salary_rur(d["salary_from"], d["salary_to"], d["currency"], rates)
        if mx < sal_min:
            reasons.append("salary_below_min")
    else:
        flags.append("salary_unknown")

    hourly_min = sal_cfg.get("hourly_min")
    if hourly_min:
        hourly = hourly_rate_rur(
            f"{d['title']} {d.get('description', '')} {d.get('salary_raw', '')}", rates
        )
        if hourly is not None and hourly < int(hourly_min):
            reasons.append("hourly_below_min")

    exp = (d["experience"] or "").lower()
    allowed_exp = [e.lower() for e in search.get("experience", [])]
    if exp and allowed_exp and exp not in allowed_exp:
        reasons.append("experience")

    emp = (d["employment"] or "").lower()
    allowed_emp = [e.lower() for e in search.get("employment", [])]
    if emp and allowed_emp and emp not in allowed_emp:
        reasons.append("employment")

    if search.get("employment_only_tk") and _has_employment_type(text, search.get("exclude_employment", [])):
        reasons.append("employment_type")

    if d["relocation"]:
        reasons.append("relocation")
    if d["business_trips"]:
        reasons.append("business_trips")

    loc = search.get("location", {})
    if loc.get("area") and not d["moscow"] and not (loc.get("remote") and d["remote"]):
        reasons.append("location")

    pub = d["published_at"]
    if isinstance(pub, str):
        try:
            pub = datetime.fromisoformat(pub)
        except Exception:
            pub = None
    if pub:
        age = (datetime.now() - pub).days
        if age > int(search.get("date_posted_days", 7)):
            reasons.append("too_old")
    else:
        flags.append("freshness_unknown")

    skills_must = [s for s in search.get("skills_must", []) if s]
    if skills_must:
        skill_text = _norm(" ".join(d["skills"]) + " " + d["title"] + " " + d["description"])
        matched = sum(1 for s in skills_must if _skill_matches(s, skill_text))
        if matched < int(search.get("skills_must_min", 2)):
            reasons.append("skills_must_missing")

    if d["remote"]:
        flags.append("remote")

    return reasons, flags


def _estimate_salary_one(d: dict, model: str, api_url: str, api_key: str, search: dict) -> dict:
    payload_info = {
        "title": d.get("title") or "",
        "company": d.get("company") or "",
        "salary": d.get("salary_raw") or "",
        "experience": d.get("experience") or "",
        "location": d.get("location") or "",
        "remote": d.get("remote") or False,
        "skills": d.get("skills") or [],
        "description": (d.get("description") or "")[:2000],
    }
    loc_cfg = search.get("location", {}) or {}
    sal_cfg = search.get("salary", {}) or {}
    prompt = (
        "Ты аналитик рынка труда, оцениваешь вакансию Java-разработчика уровня Senior/Lead.\n"
        "Критерии поиска пользователя:\n"
        f"- целевая локация: {loc_cfg.get('area', 'Москва')} (Россия);\n"
        f"- удалённая работа допустима: {'да' if loc_cfg.get('remote', True) else 'нет'};\n"
        f"- ожидаемая зарплата: от {sal_cfg.get('min', 300000)} {sal_cfg.get('currency', 'RUR')}.\n\n"
        "Твои задачи:\n"
        "1) Определи город и страну вакансии и формат работы (офис / удалённо).\n"
        "2) Оцени рыночную месячную зарплату (gross) В РОССИЙСКИХ РУБЛЯХ (RUR).\n"
        "   Если зарплата в вакансии указана в иностранной валюте (казахстанский тенге ₸, "
        "узбекский сум, белорусский рубль, доллар $, евро €) — ОБЯЗАТЕЛЬНО конвертируй её "
        "в российские рубли по приблизительному текущему курсу.\n"
        "   НИКОГДА не выдавай сумму в иностранной валюте как рубли без конвертации "
        "(например, 1 300 000 тенге ≈ 260 000 руб., а не 1 300 000 руб.).\n"
        "   Учитывай уровень позиции при оценке ЗП (gross, ₽/мес, РФ):\n"
        "   - Senior: 350–500 тыс.;\n"
        "   - Lead / Tech Lead / Team Lead: 500–700 тыс. (выше Senior).\n"
        "   Если в названии или описании есть 'Lead' / 'Tech Lead' / 'Team Lead' — оценивай "
        "по верхней вилке, а не как Senior.\n"
        "   Оценивай КОНСЕРВАТИВНО: рынок РФ сейчас под давлением (война, санкции, сокращения), "
        "а массовое внедрение ИИ-инструментов в разработку снижает ставки. "
        "Давай реалистичную медиану, а не оптимистичный максимум.\n"
        "3) Если вакансия офисная (не удалённая) и находится НЕ в России/Москве "
        "(например Алматы, Ташкент, Минск) — она НЕ подходит: rejected=true. "
        "Если вакансия удалённая или в России/Москве — rejected=false.\n"
        "   Даже если rejected=true, всё равно верни estimated_salary в RUR (оценочно, с конвертацией).\n"
        "Верни СТРОГО JSON без пояснений в формате:\n"
        '{"estimated_salary": <число в RUR>, "salary_currency": "<валюта источника или null>", '
        '"location_detected": "<город, страна>", "is_remote": <true|false>, '
        '"rejected": <true|false>, "reject_reason": "<причина или null>"}\n\n'
        "Вакансия (JSON):\n" + json.dumps(payload_info, ensure_ascii=False)
    )
    data = chat_json(prompt, model=model, api_url=api_url, api_key=api_key)
    est = data.get("estimated_salary")
    return {
        "estimated_salary": int(est) if est else None,
        "salary_currency": data.get("salary_currency"),
        "location_detected": data.get("location_detected"),
        "is_remote": bool(data.get("is_remote", False)),
        "rejected": bool(data.get("rejected", False)),
        "reject_reason": data.get("reject_reason"),
    }


def estimate_salaries(vacancies: list[dict], scoring_cfg: dict, search: dict) -> None:
    api_key = scoring_cfg.get("api_key", "") or ""
    if not api_key:
        print("DeepSeek API key не задан — пропуск оценки зарплаты.")
        return
    model = scoring_cfg.get("model", "deepseek-chat")
    api_url = scoring_cfg.get("api_url", "https://api.deepseek.com/chat/completions")
    todo = [v for v in vacancies if not v.get("estimated_salary")]
    if not todo:
        return
    print(f"Оценка зарплаты (DeepSeek) для {len(todo)} вакансий...")
    for i, v in enumerate(todo, 1):
        try:
            res = _estimate_salary_one(v, model, api_url, api_key, search)
        except Exception as e:
            print(f"  [{i}/{len(todo)}] ошибка для {v.get('title', '')[:40]}: {e}")
            continue
        v["estimated_salary"] = res["estimated_salary"]
        if res["rejected"]:
            reason = res["reject_reason"] or "не подходит по локации/формату"
            if reason not in v.setdefault("reasons", []):
                v["reasons"].append(reason)
            v["pass"] = False
        cur = res.get("salary_currency")
        loc = res.get("location_detected") or ""
        est = res["estimated_salary"]
        extra = f" ({cur})" if cur else ""
        status = "REJ" if res["rejected"] else "OK "
        print(f"  [{i}/{len(todo)}] {status} {v.get('title', '')[:46]} -> {est if est else '—'}{extra} | {loc}")


def _analyze_company(v: dict, model: str, api_url: str, api_key: str) -> dict:
    return analyze_company(
        v.get("company") or "",
        v.get("title") or "",
        v.get("location") or "",
        v.get("description") or "",
        model=model,
        api_url=api_url,
        api_key=api_key,
    )


def analyze_companies(vacancies: list[dict], scoring_cfg: dict) -> None:
    api_key = scoring_cfg.get("api_key", "") or ""
    if not api_key:
        print("DeepSeek API key не задан — пропуск анализа компаний.")
        return
    model = scoring_cfg.get("model", "deepseek-chat")
    api_url = scoring_cfg.get("api_url", "https://api.deepseek.com/chat/completions")
    cache: dict[str, dict] = {}
    pending: list[dict] = []
    for v in vacancies:
        comp = (v.get("company") or "").strip()
        if not comp:
            continue
        if v.get("company_score") is not None:
            cache[comp.lower()] = v
        else:
            pending.append(v)
    if not pending:
        return
    print(f"Анализ компаний (DeepSeek) для {len(pending)} вакансий...")
    for i, v in enumerate(pending, 1):
        comp = (v.get("company") or "").strip()
        key = comp.lower()
        if key in cache:
            src = cache[key]
            for f in ("company_score", "company_summary", "company_reasons", "company_news"):
                if src.get(f) is not None:
                    v[f] = src[f]
            continue
        try:
            res = _analyze_company(v, model, api_url, api_key)
        except Exception as e:
            print(f"  [{i}/{len(pending)}] ошибка для {comp[:40]}: {e}")
            continue
        v["company_score"] = res["score"]
        v["company_summary"] = res["summary"]
        v["company_reasons"] = res["reasons"]
        v["company_news"] = res["news"]
        cache[key] = v
        print(f"  [{i}/{len(pending)}] {comp[:40]} -> балл {res['score']}")


def generate_cover_letters(vacancies: list[dict], scoring_cfg: dict, search: dict) -> None:
    api_key = scoring_cfg.get("api_key", "") or ""
    if not api_key:
        print("DeepSeek API key не задан — пропуск генерации сопроводительных писем.")
        return
    model = scoring_cfg.get("model", "deepseek-chat")
    api_url = scoring_cfg.get("api_url", "https://api.deepseek.com/chat/completions")
    todo = [v for v in vacancies if v.get("pass") and not v.get("cover_letter")]
    if not todo:
        return
    print(f"Генерация сопроводительных писем (DeepSeek) для {len(todo)} вакансий...")
    for i, v in enumerate(todo, 1):
        try:
            v["cover_letter"] = generate_cover_letter(
                v.get("company") or "",
                v.get("title") or "",
                v.get("description") or "",
                v.get("skills") or [],
                v.get("experience") or "",
                v.get("location") or "",
                must_skills=search.get("skills_must", []),
                nice_skills=search.get("skills_nice", []),
                model=model,
                api_url=api_url,
                api_key=api_key,
            )
            print(f"  [{i}/{len(todo)}] {v.get('title', '')[:50]}")
        except Exception as e:
            print(f"  [{i}/{len(todo)}] ошибка для {v.get('title', '')[:40]}: {e}")


def get_text(page, selectors: list[str]) -> str:
    for sel in selectors:
        try:
            el = page.query_selector(sel)
            if el:
                txt = (el.inner_text() or "").strip()
                if txt:
                    return txt
        except Exception:
            continue
    return ""


def _set_page_param(url: str, page_num: int) -> str:
    clean = re.sub(r"[?&]page=\d+", "", url.split("#")[0])
    sep = "&" if "?" in clean else "?"
    return f"{clean}{sep}page={page_num}"


def _links_on_page(page) -> dict[str, str]:
    found: dict[str, str] = {}
    try:
        for a in page.query_selector_all("a[href*='/vacancy/']"):
            href = a.get_attribute("href") or ""
            m = re.search(r"/vacancy/(\d+)", href)
            if m:
                found[m.group(1)] = "https://hh.ru/vacancy/" + m.group(1)
    except Exception:
        pass
    return found


def collect_links(context, max_pages: int = 100) -> dict[str, str]:
    search_url = ""
    for page in context.pages:
        if "/search/vacancy" in page.url:
            search_url = page.url
            break
    if not search_url:
        return {}

    found: dict[str, str] = {}
    pager = context.new_page()
    try:
        for page_num in range(max_pages):
            url = _set_page_param(search_url, page_num)
            try:
                pager.goto(url, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                break
            try:
                pager.wait_for_selector("a[href*='/vacancy/']", timeout=15000)
            except Exception:
                pass
            pager.wait_for_timeout(800)
            page_ids = _links_on_page(pager)
            if not page_ids:
                break
            new = 0
            for vid, link in page_ids.items():
                if vid not in found:
                    found[vid] = link
                    new += 1
            if new == 0:
                break
    finally:
        pager.close()
    return found


def extract_detail(page) -> dict:
    url = page.url
    body = ""
    try:
        body = page.inner_text("body")
    except Exception:
        body = ""

    title = get_text(page, SELECTORS["title"])
    company = get_text(page, SELECTORS["company"])
    salary_raw = get_text(page, SELECTORS["salary"])
    description = get_text(page, SELECTORS["description"])
    address = get_text(page, SELECTORS["address"])

    skills: list[str] = []
    for sel in SELECTORS["skills"]:
        try:
            els = page.query_selector_all(sel)
            for e in els:
                t = (e.inner_text() or "").strip()
                if t:
                    skills.append(t)
            if skills:
                break
        except Exception:
            continue
    skills = list(dict.fromkeys(skills))

    salary_from, salary_to, currency, gross = parse_salary(salary_raw)
    experience = detect_experience(body)
    employment = detect_employment(body)
    schedule = detect_schedule(body)
    published_at, published_raw = parse_published(body)
    moscow, remote, relocation, business_trips = detect_location(description, address, published_raw)
    remote = remote or "remote" in schedule
    match = re.search(r"/vacancy/(\d+)", url)

    return {
        "id": match.group(1) if match else "",
        "url": url,
        "source": "hh",
        "title": title,
        "company": company,
        "salary_from": salary_from,
        "salary_to": salary_to,
        "currency": currency,
        "gross": gross,
        "salary_raw": salary_raw,
        "estimated_salary": None,
        "experience": experience,
        "employment": employment,
        "schedule": schedule,
        "moscow": moscow,
        "remote": remote,
        "relocation": relocation,
        "business_trips": business_trips,
        "location": address,
        "published_at": published_at.isoformat() if published_at else None,
        "published_raw": published_raw,
        "skills": skills,
        "description": description,
    }


def extract_one(context, url: str) -> dict | None:
    time.sleep(0.5)
    page = context.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_selector("h1, [data-qa='vacancy-description']", timeout=15000)
        except Exception:
            pass
        time.sleep(0.5)
        if "/account/login" in page.url or "/account/signup" in page.url:
            print("  ⚠ требуется авторизация — войдите в hh.ru в открытом браузере.")
            return None
        return extract_detail(page)
    finally:
        page.close()


def save_json(path: str, vacancies: list[dict], only_pass: bool) -> None:
    items = [v for v in vacancies if v["pass"]] if only_pass else vacancies
    out = {
        "generated_at": datetime.now().isoformat(),
        "source": "hh.ru (browser)",
        "total": len(items),
        "passed": sum(1 for v in items if v["pass"]),
        "vacancies": items,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"Сохранено {len(items)} вакансий в {path}")


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Отчёт по вакансиям</title>
<style>
body {{ font-family: 'Segoe UI', Arial, sans-serif; margin: 24px; color: #222; background: #f5f6f8; }}
h1 {{ font-size: 22px; margin-bottom: 4px; }}
.meta {{ color: #666; margin-bottom: 16px; font-size: 14px; }}
table {{ border-collapse: collapse; width: 100%; background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,.12); }}
th, td {{ border: 1px solid #e2e4e8; padding: 8px 12px; text-align: left; font-size: 14px; vertical-align: top; }}
th {{ background: #f0f2f5; }}
th.sortable {{ cursor: pointer; user-select: none; white-space: nowrap; }}
th.asc::after {{ content: ' ↑'; }}
th.desc::after {{ content: ' ↓'; }}
tr.pass {{ background: #f2fff4; }}
tr.warning {{ background: #fff8e1; }}
tr.reject {{ background: #fff7f7; color: #888; }}
a {{ color: #0066cc; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
</style>
</head>
<body>
<h1>Отчёт по вакансиям</h1>
<div class="meta">Сформирован: {generated_at} · Всего: {total} · Подошли по фильтру: {passed}</div>
<table>
<thead>
<tr><th data-type="string">Ссылка</th><th data-type="string">Название вакансии</th><th data-type="string">Компания</th><th data-type="string">Источник</th><th data-type="number">Оценка ЗП (ИИ)</th><th data-type="string">Причины</th><th data-type="string">Сопроводительное письмо</th><th data-type="date">Дата публикации</th></tr>
</thead>
<tbody>
{rows}
</tbody>
</table>
<script>
document.addEventListener('DOMContentLoaded', function () {{
  var table = document.querySelector('table');
  var tbody = table.querySelector('tbody');
  var headers = table.querySelectorAll('th[data-type]');
  var state = {{ key: null, dir: 1 }};

  function cellValue(row, index, type) {{
    var cell = row.cells[index];
    var order = cell.getAttribute('data-order');
    if (order !== null && order !== '') {{
      if (type === 'number') {{ return parseFloat(order); }}
      return order;
    }}
    var text = (cell.textContent || '').trim().toLowerCase();
    if (type === 'number') {{
      var n = parseFloat(text.replace(/[^\\d.-]/g, ''));
      return isNaN(n) ? -Infinity : n;
    }}
    return text;
  }}

  function sortColumn(index, type, dir) {{
    var rows = Array.prototype.slice.call(tbody.rows);
    var pass = rows.filter(function (r) {{ return r.classList.contains('pass'); }});
    var warning = rows.filter(function (r) {{ return r.classList.contains('warning'); }});
    var reject = rows.filter(function (r) {{ return r.classList.contains('reject'); }});
    [pass, warning, reject].forEach(function (group) {{
      group.sort(function (a, b) {{
        var av = cellValue(a, index, type);
        var bv = cellValue(b, index, type);
        if (av < bv) {{ return -dir; }}
        if (av > bv) {{ return dir; }}
        return 0;
      }});
    }});
    pass.concat(warning).concat(reject).forEach(function (r) {{ tbody.appendChild(r); }});
  }}

  headers.forEach(function (th, index) {{
    th.classList.add('sortable');
    th.addEventListener('click', function () {{
      var type = th.getAttribute('data-type');
      var dir = (state.key === index && state.dir === 1) ? -1 : 1;
      state.key = index;
      state.dir = dir;
      sortColumn(index, type, dir);
      headers.forEach(function (h) {{ h.classList.remove('asc', 'desc'); }});
      th.classList.add(dir === 1 ? 'asc' : 'desc');
    }});
  }});
}});
</script>
</body>
</html>
"""


def format_published(v: dict) -> str:
    if v.get("published_at"):
        try:
            return datetime.fromisoformat(v["published_at"]).strftime("%d.%m.%Y")
        except Exception:
            pass
    return v.get("published_raw") or "—"


def format_salary_estimate(v: dict) -> str:
    est = v.get("estimated_salary")
    if not est:
        return "—"
    return f"{int(est):,}".replace(",", " ")


def format_company_analysis(v: dict) -> str:
    score = v.get("company_score")
    reasons = v.get("company_reasons") or []
    news = v.get("company_news") or ""
    parts: list[str] = []
    if score is not None:
        parts.append(f"Балл: {score}")
    parts.extend(str(r) for r in reasons)
    if news:
        parts.append(f"Новости: {news}")
    return "\n".join(parts)


def format_cover_letter(v: dict) -> str:
    return v.get("cover_letter") or ""


def build_html(vacancies: list[dict], only_pass: bool = False) -> str:
    items = [v for v in vacancies if v["pass"]] if only_pass else vacancies

    def _priority(v: dict) -> int:
        if v.get("warning"):
            return 1
        return 0 if v.get("pass") else 2

    items = sorted(items, key=lambda v: (_priority(v), v.get("published_at") or ""))
    rows = []
    for v in items:
        title = html.escape(v.get("title") or "—")
        company = html.escape(v.get("company") or "—")
        source = html.escape(v.get("source") or "—")
        estimate = html.escape(format_salary_estimate(v))
        date = html.escape(format_published(v))
        company_analysis = html.escape(format_company_analysis(v)).replace("\n", "<br>")
        cover_letter = html.escape(format_cover_letter(v)).replace("\n", "<br>")
        cls = "warning" if v.get("warning") else ("pass" if v.get("pass") else "reject")
        url = v.get("url") or ""
        link = f'<a href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">Открыть</a>' if url else "—"
        est_raw = v.get("estimated_salary")
        est_order = str(int(est_raw)) if est_raw else ""
        date_order = v.get("published_at") or ""
        link_order = html.escape(url, quote=True)
        rows.append(
            f'<tr class="{cls}">'
            f'<td data-order="{link_order}">{link}</td>'
            f'<td>{title}</td><td>{company}</td><td>{source}</td>'
            f'<td data-order="{est_order}">{estimate}</td>'
            f'<td>{company_analysis}</td>'
            f'<td>{cover_letter}</td>'
            f'<td data-order="{date_order}">{date}</td></tr>'
        )
    total = len(items)
    passed = sum(1 for v in items if v.get("pass"))
    return _HTML_TEMPLATE.format(
        generated_at=datetime.now().strftime("%d.%m.%Y %H:%M"),
        total=total,
        passed=passed,
        rows="\n".join(rows),
    )


def save_html(path: str, vacancies: list[dict], only_pass: bool) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(build_html(vacancies, only_pass))
    print(f"Отчёт сохранён в {path}")


def save_all(args, vacancies: list[dict], scoring_cfg: dict, search: dict) -> None:
    if args.estimate_salary:
        estimate_salaries(vacancies, scoring_cfg, search)
    if args.analyze_company:
        analyze_companies(vacancies, scoring_cfg)
    if args.cover_letter:
        generate_cover_letters(vacancies, scoring_cfg, search)
    save_json(args.out, vacancies, args.only_pass)
    save_html(args.out_html, vacancies, args.only_pass)


def wait_for_results(page, timeout=60) -> bool:
    print("Ждём загрузки результатов поиска hh.ru...")
    try:
        page.wait_for_selector("a[href*='/vacancy/']", timeout=timeout * 1000)
        return True
    except Exception:
        return False


def run_interactive(args, search: dict, scoring_cfg: dict, headless: bool = False):
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=args.profile,
            headless=headless,
            viewport={"width": 1366, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        start_url = args.open_url or build_search_url(search)
        page.goto(start_url, wait_until="domcontentloaded", timeout=60000)

        vacancies: dict[str, dict] = {}

        def collect_and_extract():
            links = collect_links(context)
            if not links:
                print("Не найдено ссылок. Откройте страницу результатов поиска hh.ru.")
                return
            print(f"Найдено ссылок: {len(links)}")
            for vid, url in links.items():
                if vid in vacancies:
                    continue
                d = extract_one(context, url)
                if not d:
                    continue
                reasons, flags = classify(d, search)
                d["reasons"] = reasons
                d["flags"] = flags
                d["pass"] = not reasons
                vacancies[vid] = d
                status = "OK " if d["pass"] else "REJ"
                print(f"  [{status}] {d['title'][:60]} | {d['salary_raw'][:40]}")
            save_all(args, list(vacancies.values()), scoring_cfg, search)

        if not args.interactive:
            print("\n=== Сбор вакансий hh.ru (браузер, авторежим) ===")
            if not wait_for_results(page):
                print("Не найдены вакансии на странице поиска. Возможно, требуется вход в аккаунт hh.ru.")
                print("Запустите с флагом --interactive, чтобы войти вручную.")
                context.close()
                return
            collect_and_extract()
            context.close()
            save_all(args, list(vacancies.values()), scoring_cfg, search)
            return

        print("\n=== Сбор вакансий hh.ru (браузер) ===")
        print("Если нужно — войдите в аккаунт hh.ru и настройте/откройте результаты поиска.")
        print("Команды:")
        print("  <Enter>   собрать ссылки со страницы поиска и вытащить тексты")
        print("  u <файл>  загрузить URL вакансий из файла (по одной в строке)")
        print("  s         сохранить результат сейчас")
        print("  q         выйти и сохранить\n")

        while True:
            try:
                cmd = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if cmd.lower() in ("q", "quit", "exit", "выход"):
                break
            if cmd.lower() in ("s", "save", "сохранить"):
                save_all(args, list(vacancies.values()), scoring_cfg, search)
            elif cmd.lower().startswith("u "):
                path = cmd[2:].strip()
                try:
                    with open(path, encoding="utf-8") as f:
                        urls = [line.strip() for line in f if line.strip()]
                except OSError as e:
                    print(f"Не удалось открыть файл: {e}")
                    continue
                print(f"URL в файле: {len(urls)}")
                for url in urls:
                    m = re.search(r"/vacancy/(\d+)", url)
                    vid = m.group(1) if m else url
                    if vid in vacancies:
                        continue
                    d = extract_one(context, url)
                    if not d:
                        continue
                    reasons, flags = classify(d, search)
                    d["reasons"] = reasons
                    d["flags"] = flags
                    d["pass"] = not reasons
                    vacancies[vid] = d
                    print(f"  [{'OK ' if d['pass'] else 'REJ'}] {d['title'][:60]}")
                save_all(args, list(vacancies.values()), scoring_cfg, search)
            elif cmd == "":
                collect_and_extract()
            else:
                print("Команды: <Enter> — собрать, s — сохранить, u <файл> — URL из файла, q — выйти.")

        context.close()
        save_all(args, list(vacancies.values()), scoring_cfg, search)


def _draw_status(done: int, total: int, current: str, width: int = 30) -> None:
    ratio = done / total if total else 0
    filled = int(width * ratio)
    bar = "█" * filled + "░" * (width - filled)
    pct = int(ratio * 100)
    text = current if len(current) <= 58 else current[:55] + "..."
    sys.stdout.write(f"\rПарсинг hh: [{bar}] {done}/{total} ({pct}%) · {text}")
    sys.stdout.flush()


def collect_vacancies(
    search: dict,
    profile_dir: str = PROFILE_DIR,
    open_url: str = "",
    max_pages: int = 100,
    headless: bool = True,
) -> list[dict]:
    """Автосбор вакансий hh.ru через браузер. Возвращает список словарей."""
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            headless=headless,
            viewport={"width": 1366, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(open_url or build_search_url(search), wait_until="domcontentloaded", timeout=60000)

        if not wait_for_results(page):
            print("Не найдены вакансии на странице поиска. Возможно, требуется вход в аккаунт hh.ru.")
            context.close()
            return []

        links = collect_links(context, max_pages=max_pages)
        total = len(links)
        print(f"Найдено ссылок: {total}")
        vacancies: dict[str, dict] = {}
        for i, (vid, url) in enumerate(links.items(), 1):
            _draw_status(i - 1, total, url)
            d = extract_one(context, url)
            if d:
                vacancies[vid] = d
        _draw_status(total, total, "")
        print(f"\nСобрано вакансий: {len(vacancies)}")
        context.close()
        return list(vacancies.values())


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    load_dotenv()

    parser = argparse.ArgumentParser(description="Сбор вакансий hh.ru через браузер")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--profile", default=PROFILE_DIR, help="Папка профиля браузера (хранит авторизацию)")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Выходной JSON-файл")
    parser.add_argument("--out-html", default=DEFAULT_HTML, help="Выходной HTML-отчёт")
    parser.add_argument("--open-url", default="", help="URL для открытия (по умолчанию — поиск по фильтрам из конфига)")
    parser.add_argument("--only-pass", action="store_true", help="Сохранять только прошедшие фильтр")
    parser.add_argument("--print-search-url", action="store_true", help="Вывести URL поиска и выйти")
    parser.add_argument("--interactive", action="store_true", help="Интерактивный режим с ручным управлением")
    parser.add_argument("--show-browser", action="store_true", help="Показать окно браузера в авторежиме (отключить headless)")
    parser.add_argument("--estimate-salary", action="store_true", help="Оценивать зарплату через DeepSeek для каждой вакансии")
    parser.add_argument("--no-estimate-salary", action="store_true", help="Отключить ИИ-оценку зарплаты в авторежиме")
    parser.add_argument("--analyze-company", action="store_true", help="Анализировать компанию через DeepSeek (балл + новости)")
    parser.add_argument("--no-analyze-company", action="store_true", help="Отключить ИИ-анализ компаний в авторежиме")
    parser.add_argument("--cover-letter", action="store_true", help="Генерировать сопроводительное письмо через DeepSeek")
    parser.add_argument("--no-cover-letter", action="store_true", help="Отключить генерацию сопроводительных писем в авторежиме")
    args = parser.parse_args()

    if not args.interactive and not args.no_estimate_salary:
        args.estimate_salary = True
    if not args.interactive and not args.no_analyze_company:
        args.analyze_company = True
    if not args.interactive and not args.no_cover_letter:
        args.cover_letter = True

    cfg = Config(args.config)
    search = cfg.search

    if args.print_search_url:
        print(build_search_url(search))
        return

    headless = not args.interactive and not args.show_browser
    run_interactive(args, search, cfg.scoring, headless=headless)


if __name__ == "__main__":
    main()
