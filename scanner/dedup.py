from .model import Vacancy
from .store import Store


def dedup_and_filter_seen(vacancies: list[Vacancy], store: Store) -> list[Vacancy]:
    seen_keys: set[str] = set()
    result: list[Vacancy] = []
    for v in vacancies:
        key = v.dedup_key()
        if key in seen_keys:
            continue
        if store.is_seen(key):
            continue
        seen_keys.add(key)
        result.append(v)
    return result


def dedup_prefer_career(
    vacancies: list[Vacancy], career_sources: set[str]
) -> list[Vacancy]:
    """Если одна и та же вакансия есть и на бирже, и на карьерном сайте компании,
    оставляет только версию с карьерного сайта."""
    if not career_sources:
        return list(vacancies)
    groups: dict[str, list[Vacancy]] = {}
    for v in vacancies:
        groups.setdefault(v.match_key(), []).append(v)

    result: list[Vacancy] = []
    for items in groups.values():
        career = [v for v in items if v.source in career_sources]
        if career:
            result.extend(career)
        else:
            result.extend(items)
    return result
