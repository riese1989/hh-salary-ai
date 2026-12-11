import logging

from .llm import chat_json

log = logging.getLogger("scanner")

DEFAULT_API_URL = "https://api.deepseek.com/chat/completions"
DEFAULT_MODEL = "deepseek-chat"


def _split_points(notes: str) -> list[str]:
    points: list[str] = []
    for line in (notes or "").splitlines():
        line = line.strip()
        if not line:
            continue
        line = line.lstrip("-•*–·1234567890.) \t").strip()
        if line:
            points.append(line)
    return points


def generate_quiz(
    notes: str,
    *,
    api_key: str,
    model: str = DEFAULT_MODEL,
    api_url: str = DEFAULT_API_URL,
    questions_per_point: int = 4,
    options_per_question: int = 4,
    previous_questions: list[str] | None = None,
) -> dict:
    if not api_key:
        return {"questions": [], "error": "Ключ ИИ для тестов не задан (QUIZ_DEEPSEEK_API_KEY)."}

    points = _split_points(notes)
    if not points:
        return {
            "questions": [],
            "error": "Нет заметок для составления теста. Добавьте заметки после собеседования.",
        }

    points_text = "\n".join(f"{i + 1}. {p}" for i, p in enumerate(points))
    prev_text = ""
    if previous_questions:
        prev_text = (
            "\nРанее заданные вопросы (НЕ повторяй их — придумай новые):\n"
            + "\n".join(f"- {q}" for q in previous_questions)
            + "\n"
        )

    prompt = (
        "Ты составитель технических тестов для подготовки кандидата (Java Senior/Lead) "
        "к собеседованию. Ниже — заметки кандидата с темами/вопросами, которые он хочет подтянуть.\n\n"
        "Заметки (пункты):\n" + points_text + "\n\n"
        + prev_text + "\n"
        f"По КАЖДОМУ пункту заметок составь ровно {questions_per_point} вопроса. "
        f"У каждого вопроса ровно {options_per_question} варианта ответа, ТОЛЬКО ОДИН правильный. "
        "Варианты должны быть правдоподобными, но верный — только один. "
        "К каждому вопросу дай краткое пояснение (1-2 предложения), почему правильный вариант верен. "
        "Все вопросы в тесте должны быть неповторяющиеся (не дублировать друг друга и ранее заданные). "
        "Правильный вариант размещай на случайной позиции.\n\n"
        "Верни СТРОГО JSON без пояснений в формате:\n"
        '{"questions": [{"question": "...", "options": ["...", "...", "...", "..."], '
        '"correct": <0-3>, "explanation": "..."}]}'
    )

    data = chat_json(
        prompt,
        model=model,
        api_url=api_url,
        api_key=api_key,
        max_tokens=6000,
        temperature=0.8,
    )

    result: list[dict] = []
    for q in data.get("questions", []):
        opts = q.get("options") or []
        if len(opts) != options_per_question:
            continue
        try:
            correct = int(q.get("correct"))
        except (TypeError, ValueError):
            continue
        if correct < 0 or correct >= len(opts):
            continue
        question = str(q.get("question", "")).strip()
        if not question:
            continue
        result.append(
            {
                "question": question,
                "options": [str(o).strip() for o in opts],
                "correct": correct,
                "explanation": str(q.get("explanation", "")).strip(),
            }
        )

    if not result:
        return {"questions": [], "error": "ИИ не смог сформировать вопросы. Попробуйте ещё раз."}

    return {"questions": result}
