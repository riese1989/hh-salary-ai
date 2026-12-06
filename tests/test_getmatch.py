import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.adapters.getmatch import GetmatchAdapter, parse_salary, _strip_html


def test_parse_salary_from_rur_gross():
    assert parse_salary("от 475 000 ₽/мес до налогов, совокупно") == (475000, None, "RUR", True)


def test_parse_salary_from_usd():
    assert parse_salary("from 8 000 $/month gross") == (8000, None, "USD", True)


def test_parse_salary_to():
    assert parse_salary("до 300 000 ₽") == (None, 300000, "RUR", None)


def test_parse_salary_range():
    assert parse_salary("200 000 – 350 000 ₽ на руки") == (200000, 350000, "RUR", False)


def test_strip_html():
    assert _strip_html("<b>Что делать:</b> пиши код\n<br>тест") == "Что делать: пиши код тест"


def _adapter():
    return GetmatchAdapter(
        {"specialization": "java_scala", "seniority": ["senior", "lead"]},
        {"user_agent": "x", "timeout_sec": 20, "max_retries": 1, "request_delay_sec": 0},
        {"location": {"area": "Москва", "remote": True}, "date_posted_days": 7},
    )


def test_to_vacancy_mapping():
    item = {
        "id": 35243,
        "position": "Старший разработчик Java",
        "salary_description": "от 475 000 ₽/мес до налогов, совокупно",
        "salary_currency": None,
        "salary_taxes": "gross",
        "skills_objects": [{"name": "Java"}, {"name": "Kafka"}],
        "location_items": [
            {"label": "Москва", "format": "hybrid"},
            {"label": "Россия", "format": "remote"},
        ],
        "offer_description": "<b>Что делать:</b> разработка",
        "published_at": "2026-10-07T12:08:36.177039",
        "url": "/vacancies/35243-test",
        "company": {"name": "Ozon"},
    }
    v = _adapter()._to_vacancy(item)
    assert v.id == "35243"
    assert v.source == "getmatch"
    assert v.title == "Старший разработчик Java"
    assert v.company == "Ozon"
    assert v.salary_from == 475000
    assert v.currency == "RUR"
    assert v.gross is True
    assert v.remote is True
    assert v.skills == ["Java", "Kafka"]
    assert v.url == "https://getmatch.ru/vacancies/35243-test"
    assert v.published_at is not None


def test_build_params_defaults():
    a = _adapter()
    p = a._build_params(a.source_cfg, a.search_cfg, 50)
    assert p["sp"] == "java_scala"
    assert p["se"] == ["senior", "lead"]
    assert p["l"] == ["remote", "moscow"]
    assert p["pa"] == "7d"
