import json
import logging
import re
import time

import requests

log = logging.getLogger("scanner")

_JSON_STRICT_HINT = "\n\nВАЖНО: ответь ТОЛЬКО валидным JSON без пояснений, без переносов строк внутри строк и без неэкранированных кавычек."


def _extract_json(content: str) -> dict:
    text = (content or "").strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if m:
        text = m.group(1).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    dec = json.JSONDecoder()
    try:
        obj, _ = dec.raw_decode(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass

    raise ValueError(f"invalid JSON from LLM: {text[:200]!r}")


def _backoff(attempt: int) -> float:
    return min(2.0 ** attempt, 30.0)


def _post_chat(payload: dict, headers: dict, api_url: str, timeout: int, max_attempts: int) -> str:
    last_err: Exception | None = None
    for attempt in range(max_attempts):
        try:
            r = requests.post(api_url, json=payload, headers=headers, timeout=timeout)
        except requests.exceptions.ConnectionError as e:
            last_err = e
            log.warning("LLM недоступен (сеть/DNS): %s", e)
            break
        except requests.exceptions.RequestException as e:
            last_err = e
            log.warning("LLM запрос не удался (попытка %d/%d): %s", attempt + 1, max_attempts, e)
        else:
            if r.status_code == 429 or r.status_code >= 500:
                last_err = RuntimeError(f"HTTP {r.status_code}")
                delay: float
                retry_after = r.headers.get("Retry-After")
                try:
                    delay = float(retry_after)
                except (TypeError, ValueError):
                    delay = _backoff(attempt)
                log.warning("LLM HTTP %s (попытка %d/%d), повтор через %.0f с", r.status_code, attempt + 1, max_attempts, delay)
                time.sleep(delay)
                continue
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        if attempt < max_attempts - 1:
            time.sleep(_backoff(attempt))
    raise last_err if last_err else RuntimeError("LLM request failed")


def chat_json(prompt: str, *, model: str, api_url: str, api_key: str, max_tokens: int = 2000, retries: int = 2, temperature: float = 0) -> dict:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {api_key}"}

    content = _post_chat(payload, headers, api_url, timeout=60, max_attempts=5)

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return _extract_json(content)
        except ValueError as e:
            last_err = e
            log.warning("Разбор JSON от LLM не удался (попытка %d): %s", attempt + 1, e)
            prompt = prompt + _JSON_STRICT_HINT
            payload["messages"][0]["content"] = prompt
            content = _post_chat(payload, headers, api_url, timeout=60, max_attempts=3)
    raise last_err if last_err else RuntimeError("LLM JSON parse failed")
