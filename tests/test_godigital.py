import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.adapters.godigital import (
    GodigitalAdapter,
    _parse_format,
)


def _adapter(direction="java"):
    return GodigitalAdapter(
        {"base_url": "https://spec.godigital.rocks", "direction": direction},
        {"user_agent": "x", "timeout_sec": 20, "max_retries": 1, "request_delay_sec": 0},
        {"titles": ["Java"]},
    )


def test_parse_format_remote_fulltime():
    remote, schedule, employment = _parse_format("Фуллтайм, удаленка")
    assert remote is True
    assert schedule == "remote"
    assert employment == "full"


def test_parse_format_empty():
    remote, schedule, employment = _parse_format("")
    assert remote is False
    assert schedule == ""
    assert employment == ""


def test_parse_directions_comma_list():
    assert _adapter("java,kotlin").directions == {"java", "kotlin"}


def test_parse_directions_list():
    assert _adapter(["java", "go"]).directions == {"java", "go"}


def test_to_vacancy_mapping():
    project = {
        "id": 58,
        "externalId": "e0ba8244878b9bd2",
        "url": "/p/java-razrabotchik-d68d78a85a2a33580c11497b",
        "direction": "java",
        "grade": "Lead",
        "title": "Lead Java-разработчик",
        "domain": "Банк / финтех",
        "summary": "Разработка сложных компонентов",
        "tasks": ["Код-ревью", "Декомпозиция фич"],
        "stack": ["Java Spring", "PostgreSQL", "Kafka"],
        "stackNice": ["Kubernetes"],
        "rate": "2 125 ₽/час",
        "monthMin": 348500,
        "monthMax": 348500,
        "format": "фуллтайм, удаленка",
        "isExample": False,
    }
    v = _adapter()._to_vacancy(project)
    assert v.id == "e0ba8244878b9bd2"
    assert v.source == "godigital"
    assert v.title == "Lead Java-разработчик"
    assert v.company == "GO Digital"
    assert v.url == "https://spec.godigital.rocks/p/java-razrabotchik-d68d78a85a2a33580c11497b"
    assert v.salary_from == 348500
    assert v.salary_to == 348500
    assert v.currency == "RUR"
    assert v.experience == "moreThan6"
    assert v.employment == "full"
    assert v.remote is True
    assert v.schedule == "remote"
    assert v.skills == ["Java Spring", "PostgreSQL", "Kafka", "Kubernetes"]
    assert "Банк / финтех" in v.description
    assert "Код-ревью" in v.description
