import os
import sys
from datetime import datetime

from ..model import Vacancy
from .base import SourceAdapter

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


def _iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s))
    except (ValueError, TypeError):
        return None


class HHBrowserAdapter(SourceAdapter):
    name = "hh"

    def fetch(self) -> list[Vacancy]:
        import hh_collect

        profile = self.source_cfg.get("profile", "hh_profile")
        max_pages = int(self.source_cfg.get("max_pages", 100))
        headless = bool(self.source_cfg.get("headless", True))
        items = hh_collect.collect_vacancies(
            self.search_cfg,
            profile_dir=profile,
            open_url=self.source_cfg.get("open_url", ""),
            max_pages=max_pages,
            headless=headless,
        )
        return [self._to_vacancy(d) for d in items]

    @staticmethod
    def _to_vacancy(d: dict) -> Vacancy:
        return Vacancy(
            id=str(d.get("id") or ""),
            source="hh",
            title=d.get("title") or "",
            company=d.get("company") or "",
            description=d.get("description") or "",
            url=d.get("url") or "",
            salary_from=d.get("salary_from"),
            salary_to=d.get("salary_to"),
            currency=d.get("currency") or "",
            gross=d.get("gross"),
            experience=d.get("experience") or "",
            employment=d.get("employment") or "",
            schedule=", ".join(d.get("schedule") or []),
            remote=bool(d.get("remote")),
            location=d.get("location") or "",
            moscow=bool(d.get("moscow")),
            relocation=bool(d.get("relocation")),
            business_trips=bool(d.get("business_trips")),
            skills=d.get("skills") or [],
            published_at=_iso(d.get("published_at") or ""),
            raw=d,
        )
