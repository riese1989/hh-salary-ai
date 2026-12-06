import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.adapters.vtb import (
    VtbAdapter,
    _schedule_from_work_formats,
)


def _adapter():
    return VtbAdapter(
        {"per_page": 100, "max_pages": 5, "search_string": "Java"},
        {"user_agent": "x", "timeout_sec": 20, "max_retries": 1, "request_delay_sec": 0},
        {"titles": ["Java"]},
    )


def test_schedule_remote():
    remote, schedule = _schedule_from_work_formats([{"id": "REMOTE", "name": "Удалённо"}])
    assert remote is True
    assert schedule == "remote"


def test_schedule_hybrid():
    remote, schedule = _schedule_from_work_formats([{"id": "HYBRID", "name": "Гибрид"}])
    assert remote is False
    assert schedule == "hybrid"


def test_schedule_office():
    remote, schedule = _schedule_from_work_formats([{"id": "ON_SITE", "name": "На месте"}])
    assert remote is False
    assert schedule == "office"


def test_to_vacancy_mapping():
    item = {
        "id": "139325465",
        "name": "Java разработчик",
        "area": {"id": "1", "name": "Москва"},
        "salary": {"from": 300000, "to": 450000, "currency": "RUR", "gross": True},
        "experience": {"id": "between3And6", "name": "От 3 до 6 лет"},
        "employment_form": {"id": "FULL", "name": "Полная занятость"},
        "work_format": [{"id": "REMOTE", "name": "Удалённо"}],
        "published_at": "2026-11-13T18:23:51+0300",
    }
    detail = {
        "id": "139325465",
        "name": "Java разработчик",
        "area": {"id": "1", "name": "Москва"},
        "salary": {"from": 300000, "to": 450000, "currency": "RUR", "gross": True},
        "experience": {"id": "between3And6", "name": "От 3 до 6 лет"},
        "employment_form": {"id": "FULL", "name": "Полная занятость"},
        "work_format": [{"id": "REMOTE", "name": "Удалённо"}],
        "key_skills": [{"name": "Java"}, {"name": "Spring"}, {"name": "PostgreSQL"}],
        "description": "<p>Разрабатывать на Java/Spring.</p>",
    }
    v = _adapter()._to_vacancy(item, detail)
    assert v.id == "139325465"
    assert v.source == "vtb"
    assert v.title == "Java разработчик"
    assert v.company == "ВТБ"
    assert v.url == "https://rabota-vtb.ru/career/139325465"
    assert v.salary_from == 300000
    assert v.salary_to == 450000
    assert v.currency == "RUR"
    assert v.gross is True
    assert v.experience == "between3And6"
    assert v.employment == "full"
    assert v.remote is True
    assert v.schedule == "remote"
    assert v.moscow is True
    assert v.skills == ["Java", "Spring", "PostgreSQL"]
    assert "Java/Spring" in v.description


def test_to_vacancy_falls_back_to_snippet():
    item = {
        "id": "42",
        "name": "Java разработчик",
        "area": {"id": "78", "name": "Санкт-Петербург"},
        "snippet": {
            "requirement": "Опыт Java от 3 лет",
            "responsibility": "Разработка сервисов",
        },
        "experience": {"id": "moreThan6", "name": "Более 6 лет"},
        "employment_form": {"id": "FULL", "name": "Полная занятость"},
        "work_format": [{"id": "ON_SITE", "name": "На месте"}],
    }
    v = _adapter()._to_vacancy(item, {})
    assert v.location == "Санкт-Петербург"
    assert v.moscow is False
    assert v.schedule == "office"
    assert v.remote is False
    assert "Опыт Java" in v.description
