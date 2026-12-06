import logging

from .llm import chat_json

log = logging.getLogger("scanner")

DEFAULT_MODEL = "deepseek-chat"
DEFAULT_URL = "https://api.deepseek.com/chat/completions"


def _call(prompt: str, model: str, api_url: str, api_key: str) -> dict:
    return chat_json(prompt, model=model, api_url=api_url, api_key=api_key, max_tokens=4000)


def analyze_company(
    company: str,
    title: str = "",
    location: str = "",
    description: str = "",
    model: str = DEFAULT_MODEL,
    api_url: str = DEFAULT_URL,
    api_key: str = "",
) -> dict:
    description = (description or "")[:1500]
    prompt = (
        "Ты аналитик компаний-работодателей. Проанализируй компанию, разместившую вакансию, "
        "для кандидата уровня Senior/Lead Java.\n"
        "Используй всё, что тебе известно об этой компании из открытых источников: "
        "новости, репутация, размер, отрасль, стабильность, санкции/риски, массовые "
        "увольнения, рост или сокращение штата, известные скандалы или достижения.\n"
        "Также учитывай описание вакансии (там часто есть информация о компании).\n"
        "Если о компании мало или ничего не известно — честно укажи это и оцени по описанию.\n"
        "Оцени, насколько компания надёжна и привлекательна как работодатель, и поставь балл 0-100.\n\n"
        f"Компания: {company}\n"
        f"Вакансия: {title}\n"
        f"Локация: {location}\n"
        f"Описание вакансии:\n{description}\n\n"
        "Верни СТРОГО JSON без пояснений в формате:\n"
        '{"score": <0-100>, "summary": "<1 короткое предложение>", '
        '"reasons": ["<пункт>", ...], "news": "<одно короткое предложение или null>"}\n'
        "Отвечай КРАТКО: summary — одно предложение, reasons — не более 3 коротких пунктов, "
        "news — одно предложение (если о компании ничего не известно — null)."
    )
    data = _call(prompt, model, api_url, api_key)
    score = data.get("score")
    return {
        "score": max(0, min(100, int(score))) if score is not None else None,
        "summary": data.get("summary") or "",
        "reasons": data.get("reasons") or [],
        "news": data.get("news") or "",
    }
