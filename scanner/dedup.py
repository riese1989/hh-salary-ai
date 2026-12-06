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
