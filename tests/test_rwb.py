import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.adapters.rwb import (
    RwbAdapter,
    _build_description,
    _schedule_from_types,
)


def _adapter():
    return RwbAdapter(
        {"per_page": 100, "max_pages": 5},
        {"user_agent": "x", "timeout_sec": 20, "max_retries": 1, "request_delay_sec": 0},
        {"titles": ["Java"]},
    )


def test_schedule_remote():
    remote, schedule = _schedule_from_types([{"id": 2, "title": "Удаленно"}])
    assert remote is True
    assert schedule == "remote"


def test_schedule_hybrid():
    remote, schedule = _schedule_from_types(
        [{"id": 1, "title": "Гибрид"}, {"id": 3, "title": "Офис"}]
    )
    assert remote is False
    assert schedule == "hybrid"


def test_schedule_office():
    remote, schedule = _schedule_from_types([{"id": 3, "title": "Офис"}])
    assert remote is False
    assert schedule == "office"


def test_build_description():
    detail = {
        "description": "RWB — технологическая группа компаний.",
        "duties_arr": ["Писать код на Java", "Поддерживать сервисы"],
        "requirements_arr": ["Опыт Java от 3 лет", "PostgreSQL"],
        "conditions_arr": ["ДМС", "Удалёнка"],
    }
    desc = _build_description(detail)
    assert "RWB" in desc
    assert "Обязанности" in desc
    assert "Писать код на Java" in desc
    assert "Требования" in desc
    assert "Условия" in desc


def test_to_vacancy_mapping():
    item = {
        "id": 26519,
        "name": "Java разработчик в Wildberries Банк",
        "city_title": "",
        "direction_title": "Разработка",
        "experience_type_title": "От 3 лет",
        "employment_types": [{"id": 2, "title": "Удаленно"}],
    }
    detail = {
        "id": 26519,
        "name": "Java разработчик в Wildberries Банк",
        "office_location_city_title": "",
        "direction_name": "Разработка",
        "experience_type_title": "От 3 лет",
        "employment_types_list": [{"id": 2, "title": "Удаленно"}],
        "description": "RWB — технологическая компания.",
        "duties_arr": ["Разрабатывать на Java/Kotlin"],
        "requirements_arr": ["Опыт Java/Kotlin от 3 лет", "PostgreSQL"],
        "conditions_arr": ["ДМС"],
    }
    v = _adapter()._to_vacancy(item, detail)
    assert v.id == "26519"
    assert v.source == "rwb"
    assert v.title == "Java разработчик в Wildberries Банк"
    assert v.company == "RWB"
    assert v.url == "https://career.rwb.ru/vacancies/26519"
    assert v.experience == "between3And6"
    assert v.employment == "full"
    assert v.remote is True
    assert v.schedule == "remote"
    assert v.moscow is False
    assert "Java/Kotlin" in v.description


def test_to_vacancy_moscow_hybrid():
    item = {
        "id": 41150,
        "name": "Разработчик 1С",
        "city_title": "Москва",
        "experience_type_title": "Без опыта",
        "employment_types": [{"id": 1, "title": "Гибрид"}, {"id": 2, "title": "Удаленно"}],
    }
    v = _adapter()._to_vacancy(item, {})
    assert v.moscow is True
    assert v.location == "Москва"
    assert v.experience == "noExperience"
    assert v.remote is True


def test_to_vacancy_uses_item_city_when_detail_missing():
    item = {
        "id": 40231,
        "name": "Менеджер по работе с ключевыми клиентами",
        "city_title": "Санкт-Петербург",
        "experience_type_title": "От 5 лет",
        "employment_types": [{"id": 3, "title": "Офис"}],
    }
    v = _adapter()._to_vacancy(item, {})
    assert v.location == "Санкт-Петербург"
    assert v.moscow is False
    assert v.schedule == "office"
