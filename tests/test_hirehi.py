import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.adapters.hirehi import (
    HirehiAdapter,
    parse_salary,
    _level_to_experience,
    _months_to_experience,
    _parse_format,
    _parse_listing,
)


def test_parse_salary_none():
    assert parse_salary("зп не указана") == (None, None, "", None)


def test_parse_salary_approx_k():
    assert parse_salary("~ 240k ₽") == (240000, None, "RUR", None)


def test_parse_salary_plain():
    assert parse_salary("200 000 ₽") == (200000, None, "RUR", None)


def test_parse_salary_from():
    assert parse_salary("от 130 000 ₽") == (130000, None, "RUR", None)


def test_parse_salary_to():
    assert parse_salary("до 300 000 ₽") == (None, 300000, "RUR", None)


def test_parse_salary_usd():
    assert parse_salary("$5 000") == (5000, None, "USD", None)


def test_level_to_experience():
    assert _level_to_experience("middle") == "between3And6"
    assert _level_to_experience("senior") == "moreThan6"
    assert _level_to_experience("lead") == "moreThan6"
    assert _level_to_experience("intern") == "noExperience"
    assert _level_to_experience("") == ""


def test_months_to_experience():
    assert _months_to_experience(24) == "between1And3"
    assert _months_to_experience(36) == "between3And6"
    assert _months_to_experience(72) == "moreThan6"
    assert _months_to_experience(6) == "noExperience"
    assert _months_to_experience(None) == ""


def test_parse_format_remote():
    remote, schedule, location = _parse_format("format-remote", "удалённо")
    assert remote is True
    assert schedule == "remote"
    assert location == ""


def test_parse_format_office_city():
    remote, schedule, location = _parse_format("format-office", "офис Химки")
    assert remote is False
    assert schedule == "office"
    assert location == "Химки"


def test_parse_format_hybrid_city():
    remote, schedule, location = _parse_format("format-hybrid", "гибрид Москва")
    assert remote is False
    assert schedule == "hybrid"
    assert location == "Москва"


_CARD_HTML = """
<a class="job-card"
   href="/development/java-developer-332754"
   data-id="332754" data-category="development">
    <div class="job-card-header">
        <div class="job-company-info"><div class="job-company-name job-company-name--with-icon"><span class="job-company-name-text" title="NDA">NDA</span></div></div>
        <div class="job-published-date" data-date="2026-12-03T15:10:47Z">вчера</div>
    </div>
    <div class="job-card-body">
        <div class="job-title">java developer</div>
        <div class="job-salary job-salary--empty" data-list-salary="зп не указана"><span class="job-salary-value">зп не указана</span></div>
        <div class="job-tags">
            <div class="job-tag job-level">senior</div>
            <div class="job-tag job-format format-remote">удалённо</div>
        </div>
    </div>
</a>
"""


def test_parse_listing_and_to_vacancy():
    cards = _parse_listing(_CARD_HTML)
    assert len(cards) == 1
    a = HirehiAdapter(
        {"category": "development", "search_string": "java", "max_pages": 1},
        {"user_agent": "x", "timeout_sec": 20, "max_retries": 1, "request_delay_sec": 0},
        {},
    )
    v = a._to_vacancy(cards[0])
    assert v.id == "332754"
    assert v.source == "hirehi"
    assert v.title == "java developer"
    assert v.company == "NDA"
    assert v.url == "https://hirehi.ru/development/java-developer-332754"
    assert v.experience == "moreThan6"
    assert v.remote is True
    assert v.schedule == "remote"
    assert v.salary_from is None
    assert v.published_at is not None
