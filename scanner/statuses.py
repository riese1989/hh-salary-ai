DEFAULT_STATUS = "not_sent"

STATUSES = [
    {"key": "not_sent", "label": "Резюме не отправлено", "color": "#6b778c"},
    {"key": "sent", "label": "Резюме отправлено", "color": "#0052cc"},
    {"key": "tech_interview", "label": "Техсобес", "color": "#6554c0"},
    {"key": "final", "label": "Финалка", "color": "#ff8b00"},
    {"key": "offer", "label": "Оффер", "color": "#00875a"},
    {"key": "onboarding", "label": "Выход на работу", "color": "#00b8d9"},
    {"key": "rejected", "label": "Отказ", "color": "#de350b"},
]

STATUS_BY_KEY = {s["key"]: s for s in STATUSES}

# Статусы, при которых вакансия НЕ сохраняется в отчёте между обновлениями
DROPPED_STATUSES = {"not_sent", "rejected"}


def is_active_status(key: str) -> bool:
    return (key or DEFAULT_STATUS) not in DROPPED_STATUSES


def status_label(key: str) -> str:
    return STATUS_BY_KEY.get(key, STATUS_BY_KEY[DEFAULT_STATUS])["label"]


def status_color(key: str) -> str:
    return STATUS_BY_KEY.get(key, STATUS_BY_KEY[DEFAULT_STATUS])["color"]
