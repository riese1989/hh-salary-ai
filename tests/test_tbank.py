import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.adapters.tbank import (
    TbankAdapter,
    _parse_salary,
    _experience_from_badges,
    _format_from_tags,
    _strip_html,
    _description_from_blocks,
    _extract_skills,
)


def _adapter():
    return TbankAdapter(
        {"per_page": 50, "max_pages": 3, "categories": ["tcareer_it", "tcareer_back_office"]},
        {"user_agent": "x", "timeout_sec": 20, "max_retries": 1, "request_delay_sec": 0},
        {"titles": ["Java"]},
    )


def test_parse_salary_from():
    assert _parse_salary("от 38 600 ₽") == (38600, None, "RUR")


def test_parse_salary_to():
    assert _parse_salary("до 116 000 ₽") == (None, 116000, "RUR")


def test_parse_salary_range():
    assert _parse_salary("от 100 000 до 150 000 ₽") == (100000, 150000, "RUR")


def test_parse_salary_empty():
    assert _parse_salary(None) == (None, None, "")


def test_experience_from_badges():
    assert _experience_from_badges(["Вакансия", "Senior"]) == "moreThan6"
    assert _experience_from_badges(["Вакансия", "Middle"]) == "between3And6"
    assert _experience_from_badges(["Вакансия", "Middle", "Senior", "Lead"]) == "moreThan6"
    assert _experience_from_badges(["Вакансия"]) == ""


def test_format_remote():
    remote, schedule = _format_from_tags(
        [{"slug": "tcareer-it-work-format-home", "title": "Удаленно"}]
    )
    assert remote is True
    assert schedule == "remote"


def test_format_office():
    remote, schedule = _format_from_tags(
        [{"slug": "tcareer-it-work-format-office", "title": "Офис"}]
    )
    assert remote is False
    assert schedule == "office"


def test_strip_html():
    assert _strip_html("<p>Задачи:</p><ul><li>пиши код</li></ul>") == "Задачи: пиши код"


def test_description_from_blocks():
    blocks = [
        {
            "header": "Требования",
            "type": "Description",
            "content": [{"description": "<p>Java 3 года</p>"}, {"description": "Spring Boot"}],
        }
    ]
    desc = _description_from_blocks(blocks)
    assert "Требования" in desc
    assert "Java 3 года" in desc
    assert "Spring Boot" in desc


def test_extract_skills():
    skills = _extract_skills("Разработка на Java, Spring Boot, Kafka и PostgreSQL.")
    assert "java" in skills
    assert "spring" in skills or "spring boot" in skills
    assert "kafka" in skills


def test_to_vacancy_mapping():
    item = {
        "id": "d11d80e1-7723-4c47-b9e1-27609b3ae4e4",
        "title": "Java-разработчик",
        "salary": None,
        "locationName": "Москва",
        "seoSlug": "java",
        "segmentType": "HQ",
        "category": "tcareer_it",
        "badgeNames": ["Вакансия", "Senior"],
        "tags": [
            {"slug": "tcareer-it-work-format-home", "title": "Удаленно"},
            {"slug": "tcareer-it-experience-senior", "title": "Senior"},
        ],
        "descriptionBlocks": [
            {"header": "Задачи", "type": "TextField", "content": [{"description": "<p>Разработка на Java/Spring.</p>"}]}
        ],
    }
    v = _adapter()._to_vacancy(item)
    assert v.id == "d11d80e1-7723-4c47-b9e1-27609b3ae4e4"
    assert v.source == "tbank"
    assert v.title == "Java-разработчик"
    assert v.company == "Т-Банк"
    assert v.experience == "moreThan6"
    assert v.remote is True
    assert v.schedule == "remote"
    assert v.moscow is True
    assert v.url == "https://www.tbank.ru/career/it/vacancy/moscow/java/d11d80e1-7723-4c47-b9e1-27609b3ae4e4/"
    assert "Java/Spring" in v.description
