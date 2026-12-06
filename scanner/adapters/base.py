from abc import ABC, abstractmethod

import requests

from ..model import Vacancy


class SourceAdapter(ABC):
    name: str = ""

    def __init__(self, source_cfg: dict, runtime: dict, search_cfg: dict | None = None):
        self.source_cfg = source_cfg or {}
        self.runtime = runtime or {}
        self.search_cfg = search_cfg or {}
        self.session = requests.Session()
        self.session.headers["User-Agent"] = runtime.get(
            "user_agent", "JobFinder/1.0 (user@example.com)"
        )
        self.timeout = runtime.get("timeout_sec", 20)
        self.max_retries = runtime.get("max_retries", 3)
        self.delay = runtime.get("request_delay_sec", 0.3)

    @abstractmethod
    def fetch(self) -> list[Vacancy]:
        raise NotImplementedError

    def enrich(self, v: Vacancy) -> None:
        pass
