import json
import logging

from .company import analyze_company
from .cover import generate_cover_letter
from .llm import chat_json
from .model import ScoreResult, Vacancy

log = logging.getLogger("scanner")

SUSPICIOUS_PHRASES = [
    "сбор резюме",
    "кадровый резерв",
    "расширение базы",
    "база кандидатов",
    "работа мечты",
    "на постоянную основу",
    "в кадровый резерв",
]


class Scorer:
    def __init__(self, scoring_cfg: dict, search_cfg: dict):
        self.cfg = scoring_cfg or {}
        self.search = search_cfg or {}
        self.api_key = self.cfg.get("api_key", "") or ""
        self.model = self.cfg.get("model", "deepseek-chat")
        self.api_url = self.cfg.get("api_url", "https://api.deepseek.com/chat/completions")
        self.min_score = int(self.cfg.get("min_score", 70))
        self.llm_enabled = bool(self.cfg.get("llm_enabled", True)) and bool(self.api_key)
        self.company_enabled = bool(self.cfg.get("company_analysis", True)) and bool(self.api_key)
        self.cover_enabled = bool(self.cfg.get("cover_letter", True)) and bool(self.api_key)
        self._company_cache: dict[str, dict] = {}
        self.llm_failed = False

    def analyze_company(self, v: Vacancy) -> dict:
        if not self.company_enabled or self.llm_failed:
            return {}
        key = (v.company or "").strip().lower()
        if not key:
            return {}
        if key in self._company_cache:
            return self._company_cache[key]
        try:
            res = analyze_company(
                v.company,
                v.title,
                v.location,
                v.description,
                model=self.model,
                api_url=self.api_url,
                api_key=self.api_key,
            )
        except Exception as e:
            log.warning("Анализ компании не удался для %s: %s", v.company, e)
            self._company_cache[key] = {}
            return {}
        self._company_cache[key] = res
        return res

    def make_cover_letter(self, v: Vacancy) -> str:
        if not self.cover_enabled or self.llm_failed:
            return ""
        try:
            return generate_cover_letter(
                v.company,
                v.title,
                v.description,
                v.skills,
                v.experience,
                v.location,
                must_skills=self.search.get("skills_must", []),
                nice_skills=self.search.get("skills_nice", []),
                model=self.model,
                api_url=self.api_url,
                api_key=self.api_key,
            )
        except Exception as e:
            log.warning("Генерация сопроводительного письма не удалась для %s: %s", v.company, e)
            return ""

    def score(self, v: Vacancy) -> ScoreResult:
        if self.llm_enabled and not self.llm_failed:
            try:
                return self._llm_score(v)
            except Exception as e:
                self.llm_failed = True
                log.warning("LLM scoring failed, using heuristic: %s", e)
        return self._heuristic(v)

    def _llm_score(self, v: Vacancy) -> ScoreResult:
        skills_must = ", ".join(self.search.get("skills_must", []))
        skills_nice = ", ".join(self.search.get("skills_nice", []))
        sal = self.search.get("salary", {})
        min_sal = sal.get("min", "")
        cur = sal.get("currency", "")
        salary_unknown = not v.salary_from and not v.salary_to
        user_msg = {
            "title": v.title,
            "company": v.company,
            "salary": v.salary_text(),
            "currency": v.currency,
            "location": v.location,
            "remote": v.remote,
            "experience": v.experience,
            "skills": v.skills,
            "description": (v.description or "")[:2000],
        }
        prompt = (
            "Ты рекрутер, оцениваешь вакансию для Java Senior/Lead-разработчика "
            "(стек: Java, Spring Boot, PostgreSQL, Kafka). "
            "Обязательные навыки: " + skills_must + ". "
            "Желательные: " + skills_nice + ". "
            "Ожидаемый доход кандидата: от " + str(min_sal) + " " + str(cur) + ". "
            "Ориентир рыночной ЗП по уровню (gross, ₽/мес, РФ): Senior 350–500 тыс., "
            "Lead/Tech Lead/Team Lead 500–700 тыс. — оцени estimated_salary по уровню из названия. "
            "Оценивай консервативно: рынок РФ под давлением (война, санкции), внедрение ИИ "
            "снижает ставки — давай реалистичную медиану, а не оптимистичный максимум. "
            "Оцени, насколько вакансия реально подходит, и является ли она 'мусорной' "
            "(размещена ради сбора резюме/изучения рынка, без конкретики, дубль, "
            "неадекватная зарплата, скопированное описание).\n"
            "ВАЖНО: отсутствие зарплаты или короткое описание НЕ делает вакансию 'мусорной'. "
            "is_suspicious=true только при явных признаках сбора резюме, дублей, нереальных требований.\n"
            "Если в вакансии зарплата НЕ указана (" + str(salary_unknown) + "), "
            "оцени по описанию, уровню, стеке и компании, соответствует ли она "
            "ожидаемому доходу от " + str(min_sal) + " " + str(cur) + " — верни meets_salary.\n\n"
            "Вакансия (JSON):\n" + json.dumps(user_msg, ensure_ascii=False) + "\n\n"
            "Верни СТРОГО JSON без пояснений в формате:\n"
            '{"score": <0-100>, "is_relevant": <true|false>, "is_suspicious": <true|false>, '
            '"meets_salary": <true|false>, "estimated_salary": <число в RUR или null>, '
            '"reasons": ["..."], "analysis": "<краткий анализ вакансии 1-3 предложения>", '
            '"flags": ["..."]}\n'
            "flags — короткие метки вида: fake_collection, low_salary, vague, duplicate, good_match, mismatch."
        )
        data = chat_json(prompt, model=self.model, api_url=self.api_url, api_key=self.api_key)
        meets_salary = data.get("meets_salary", True)
        if not isinstance(meets_salary, bool):
            meets_salary = bool(meets_salary)
        est = data.get("estimated_salary")
        return ScoreResult(
            score=max(0, min(100, int(data.get("score", 0)))),
            is_relevant=bool(data.get("is_relevant", False)),
            is_suspicious=bool(data.get("is_suspicious", False)),
            meets_salary=meets_salary,
            estimated_salary=int(est) if est else None,
            reasons=data.get("reasons", []),
            analysis=data.get("analysis", ""),
            flags=data.get("flags", []),
        )

    def _heuristic(self, v: Vacancy) -> ScoreResult:
        score = 50
        flags: list[str] = []
        reasons: list[str] = []
        text = f"{v.title} {v.description}".lower()

        for phrase in SUSPICIOUS_PHRASES:
            if phrase in text:
                flags.append("fake_collection")
                score -= 30
                break

        if not v.salary_from and not v.salary_to:
            flags.append("no_salary")
            score -= 5
        if len((v.description or "").strip()) < 60:
            flags.append("vague")
            score -= 10

        skill_text = " ".join(s.lower() for s in v.skills) + " " + text
        for s in self.search.get("skills_must", []):
            if s.lower() in skill_text:
                score += 6
        for s in self.search.get("skills_nice", []):
            if s.lower() in skill_text:
                score += 3

        score = max(0, min(100, score))
        is_suspicious = bool(flags and "fake_collection" in flags)
        return ScoreResult(score=score, is_relevant=score >= self.min_score,
                           is_suspicious=is_suspicious, reasons=reasons, flags=flags)
