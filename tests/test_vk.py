import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.adapters.vk import VKAdapter, _strip_html


def _adapter():
    return VKAdapter(
        {"search_string": "java", "per_page": 100, "max_pages": 5},
        {"user_agent": "x", "timeout_sec": 20, "max_retries": 1, "request_delay_sec": 0},
        {"titles": ["Java"]},
    )


def test_strip_html():
    assert _strip_html("<b>Задачи:</b> пиши код<br>тест") == "Задачи: пиши код тест"


def test_to_vacancy_mapping():
    item = {
        "id": 45504,
        "title": "Старший Java-разработчик в VK Видео",
        "group": {"id": 293, "name": "VK Видео"},
        "town": {"id": 1, "name": "Москва"},
        "work_format": "гибкий",
        "tags": [{"id": 2241, "name": "java"}],
        "remote": True,
    }
    v = _adapter()._to_vacancy(item)
    assert v.id == "45504"
    assert v.source == "vk"
    assert v.title == "Старший Java-разработчик в VK Видео"
    assert v.company == "VK Видео"
    assert v.url == "https://team.vk.company/vacancy/45504/"
    assert v.location == "Москва"
    assert v.moscow is True
    assert v.remote is True
    assert v.skills == ["java"]


def test_to_vacancy_non_remote_spb():
    item = {
        "id": 45177,
        "title": "Ведущий java-разработчик",
        "group": {"id": 366, "name": "MAX"},
        "town": {"id": 7, "name": "Санкт-Петербург"},
        "work_format": "Комбинированный",
        "tags": [{"id": 2241, "name": "java"}, {"id": 2595, "name": "backend"}],
        "remote": False,
    }
    v = _adapter()._to_vacancy(item)
    assert v.moscow is False
    assert v.remote is False
    assert v.schedule == "hybrid"
    assert v.skills == ["java", "backend"]
