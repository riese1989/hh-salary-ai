DEFAULT_RATES = {
    "RUR": 1.0,
    "RUB": 1.0,
    "USD": 90.0,
    "EUR": 100.0,
    "KZT": 0.18,
    "UZS": 0.007,
    "BYN": 29.0,
}


def merged_rates(extra: dict | None = None) -> dict:
    rates = dict(DEFAULT_RATES)
    if extra:
        rates.update({str(k).upper(): float(v) for k, v in extra.items()})
    return rates


def rate_for(currency: str, rates: dict | None = None) -> float | None:
    c = (currency or "").upper().strip()
    return (rates or DEFAULT_RATES).get(c)


def to_rur(value, currency: str, rates: dict | None = None) -> int | None:
    if value is None:
        return None
    rate = rate_for(currency, rates)
    if rate is None:
        return int(value)
    return int(round(float(value) * rate))


def max_salary_rur(salary_from, salary_to, currency: str, rates: dict | None = None) -> int:
    vals = [x for x in (to_rur(salary_from, currency, rates), to_rur(salary_to, currency, rates)) if x is not None]
    return max(vals) if vals else 0
