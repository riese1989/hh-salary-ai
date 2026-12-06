import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.filters import apply_filters, has_exclude_keywords
from scanner.model import Vacancy

SEARCH = {
    "titles": ["Java разработчик", "Java developer", "Senior Java", "Lead Java", "Backend Java"],
    "exclude_titles": ["Junior", "Стажер", "1С", "QA", "Тестировщик", "Аналитик", "PHP", ".NET", "C#"],
    "salary": {"min": 300000, "currency": "RUR", "only_with_salary": True},
    "experience": ["between3And6", "moreThan6"],
    "employment": ["full"],
    "employment_only_tk": True,
    "exclude_employment": ["ГПХ", "ИП", "самозанят", "договор подряда"],
    "date_posted_days": 7,
    "skills_must": ["Java", "Spring Boot", "PostgreSQL", "Kafka"],
    "skills_nice": [],
    "exclude_keywords": ["1С", "PHP", ".NET", "C#", "QA", "тестирование", "поддержка", "Jira", "Confluence", "администрирование"],
}


def v(**kw):
    base = dict(
        id="1", source="hh", title="Senior Java developer", company="ACME",
        salary_from=350000, currency="RUR", experience="moreThan6",
        employment="full", schedule="fullDay", location="Москва",
        skills=["Java", "Spring Boot", "PostgreSQL", "Kafka"],
    )
    base.update(kw)
    return Vacancy(**base)


def test_ok():
    ok, _ = apply_filters(v(), SEARCH)
    assert ok


def test_exclude_title():
    ok, _ = apply_filters(v(title="Junior Java developer"), SEARCH)
    assert not ok


def test_exclude_keyword():
    vv = v(description="Требуется поддержка и администрирование Jira")
    ok, _ = apply_filters(vv, SEARCH)
    assert ok
    assert has_exclude_keywords(vv, SEARCH)


def test_no_salary_passes_to_ai():
    ok, _ = apply_filters(v(salary_from=None, salary_to=None), SEARCH)
    assert ok


def test_salary_below_min():
    ok, _ = apply_filters(v(salary_from=150000, salary_to=200000), SEARCH)
    assert not ok


def test_wrong_experience():
    ok, _ = apply_filters(v(experience="between1And3"), SEARCH)
    assert not ok


def test_missing_must_skill():
    ok, _ = apply_filters(v(skills=["Java"]), SEARCH)
    assert not ok


def test_employment_type_gph():
    ok, reasons = apply_filters(v(description="Оформление по договору ГПХ"), SEARCH)
    assert not ok
    assert "employment_type" in reasons


def test_employment_type_ip():
    ok, _ = apply_filters(v(description="Работа как ИП / самозанятый"), SEARCH)
    assert not ok


def test_employment_type_tk_ok():
    ok, _ = apply_filters(v(description="Оформление по ТК РФ, официальное трудоустройство"), SEARCH)
    assert ok


def test_employment_type_no_ip_false_positive():
    ok, _ = apply_filters(v(description="Полная занятость, тип занятости — полный день"), SEARCH)
    assert ok
