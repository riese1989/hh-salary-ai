import logging

from .filters import detect_language
from .llm import chat_json

log = logging.getLogger("scanner")

DEFAULT_MODEL = "deepseek-chat"
DEFAULT_URL = "https://api.deepseek.com/chat/completions"


def _normalize_cover(text: str, lang: str = "ru") -> str:
    text = (text or "").strip()
    if not text:
        return ""
    if lang == "en":
        return text
    greeting = "Добрый день!"
    if text.startswith(greeting):
        body = text[len(greeting):].lstrip()
        return f"{greeting}\n\n{body}" if body else greeting
    return text


def generate_cover_letter(
    company: str,
    title: str,
    description: str,
    skills: list[str] | None = None,
    experience: str = "",
    location: str = "",
    must_skills: list[str] | None = None,
    nice_skills: list[str] | None = None,
    model: str = DEFAULT_MODEL,
    api_url: str = DEFAULT_URL,
    api_key: str = "",
    lang: str = "",
) -> str:
    if not lang:
        lang = detect_language(f"{title} {(description or '')[:1500]}")

    must = ", ".join(must_skills or [])
    nice = ", ".join(nice_skills or [])
    skills_text = ", ".join(skills or [])

    if lang == "en":
        prompt = (
            "Write a short cover letter for applying to this job "
            "on behalf of a Senior/Lead Java developer candidate.\n"
            "Requirements:\n"
            "- starts strictly with 'Dear Hiring Manager,';\n"
            "- 3-4 sentences;\n"
            "- tailored to the specific job (title, stack, tasks);\n"
            "- includes key words/skills from the vacancy (to pass ATS filters);\n"
            "- no cliches, no fabricated personal data.\n"
            f"Candidate profile: Senior/Lead Java. Must-have skills: {must}. Nice-to-have: {nice}.\n\n"
            f"Company: {company}\n"
            f"Job title: {title}\n"
            f"Location: {location}\n"
            f"Required experience: {experience}\n"
            f"Skills from the vacancy: {skills_text}\n"
            f"Job description:\n{(description or '')[:2000]}\n\n"
            "Return STRICT JSON only, no extra text, in the format:\n"
            '{"cover_letter": "<letter text>"}\n'
        )
    else:
        prompt = (
            "Составь короткое сопроводительное письмо для отклика на вакансию "
            "от имени кандидата уровня Senior/Lead Java-разработчика.\n"
            "Требования к письму:\n"
            "- начинается строго со слов 'Добрый день!';\n"
            "- 3-4 предложения;\n"
            "- адаптировано под конкретную вакансию (должность, стек, задачи);\n"
            "- содержит ключевые слова/навыки из вакансии (для прохождения ATS-фильтра HR);\n"
            "- без общих фраз-клише, без выдуманных личных данных.\n"
            f"Профиль кандидата: Senior/Lead Java. Обязательные навыки: {must}. Желательно: {nice}.\n\n"
            f"Компания: {company}\n"
            f"Вакансия: {title}\n"
            f"Локация: {location}\n"
            f"Требуемый опыт: {experience}\n"
            f"Навыки из вакансии: {skills_text}\n"
            f"Описание вакансии:\n{(description or '')[:2000]}\n\n"
            "Верни СТРОГО JSON без пояснений в формате:\n"
            '{"cover_letter": "<текст письма>"}\n'
        )

    data = chat_json(prompt, model=model, api_url=api_url, api_key=api_key, max_tokens=1000)
    return _normalize_cover(data.get("cover_letter") or "", lang=lang)
