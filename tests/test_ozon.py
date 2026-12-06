import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.adapters.ozon import (
    OzonAdapter,
    _map_experience,
    _map_employment,
    _map_workformats,
    _strip_html,
)


def _adapter():
    return OzonAdapter(
        {"search_string": "Java", "per_page": 50, "max_pages": 3},
        {"user_agent": "x", "timeout_sec": 20, "max_retries": 1, "request_delay_sec": 0},
        {"titles": ["Java"]},
    )


def test_strip_html():
    assert _strip_html("<p>Задачи:</p><ul><li>пиши код</li></ul>") == "Задачи: пиши код"


def test_map_experience():
    assert _map_experience("Более 6 лет") == "moreThan6"
    assert _map_experience("От 3 до 6 лет") == "between3And6"
    assert _map_experience("От 1 года до 3 лет") == "between1And3"
    assert _map_experience("Без опыта") == "noExperience"
    assert _map_experience("") == ""


def test_map_employment():
    assert _map_employment("Полная") == "full"
    assert _map_employment("Частичная занятость") == "part"
    assert _map_employment("Стажировка") == "probation"


def test_map_workformats_remote():
    remote, schedule = _map_workformats(["Удалённо", "Гибрид"])
    assert remote is True
    assert schedule == "hybrid"


def test_map_workformats_office():
    remote, schedule = _map_workformats(["На месте работодателя"])
    assert remote is False
    assert schedule == "office"


def test_to_vacancy_mapping():
    item = {
        "hhId": 0,
        "internalUuid": "f1b7aa25-25b6-4131-9dca-2734384dc1dd",
        "title": "Старший Java-разработчик",
        "department": "Ozon Tech",
        "city": "Москва",
        "experience": "Более 6 лет",
        "employment": "Полная",
        "workFormat": [],
    }
    detail = {
        "name": "Старший Java-разработчик, Инфраструктура данных",
        "department": "Ozon Tech",
        "city": "Москва",
        "description": "<p>Привет! Это команда.</p>",
        "experience": "Более 6 лет",
        "employment": "Полная",
        "techs": ["Java", "PostgreSQL", "Kafka"],
        "workFormats": ["Удалённо", "Гибрид"],
        "grade": "Старший специалист",
    }
    v = _adapter()._to_vacancy(item, detail)
    assert v.id == "f1b7aa25-25b6-4131-9dca-2734384dc1dd"
    assert v.source == "ozon"
    assert v.title == "Старший Java-разработчик, Инфраструктура данных"
    assert v.company == "Ozon Tech"
    assert v.url == "https://career.ozon.ru/vacancy/f1b7aa25-25b6-4131-9dca-2734384dc1dd"
    assert v.experience == "moreThan6"
    assert v.employment == "full"
    assert v.remote is True
    assert v.schedule == "hybrid"
    assert v.moscow is True
    assert v.skills == ["Java", "PostgreSQL", "Kafka"]
    assert "команда" in v.description


def test_to_vacancy_external_uses_hh_id():
    item = {
        "hhId": 138155449,
        "internalUuid": "a9ae4ab0-9e76-4286-8fa5-5c94a3121616",
        "title": "Frontend-разработчик",
        "department": "Ozon Tech",
        "city": "Москва",
        "experience": "От 3 до 6 лет",
        "employment": "Полная",
        "workFormat": ["Удаленно"],
    }
    v = _adapter()._to_vacancy(item, {})
    assert v.id == "138155449"
    assert v.url == "https://career.ozon.ru/vacancy/138155449"
