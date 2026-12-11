import os
import re

import yaml

_ENV_RE = re.compile(r"\$\{(\w+)\}")


def _resolve_env(value):
    if isinstance(value, str):
        return _ENV_RE.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _resolve_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_env(v) for v in value]
    return value


class Config:
    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        self.data = _resolve_env(data)
        self.sources = self.data.get("sources", {})
        self.search = self.data.get("search", {})
        self.scoring = self.data.get("scoring", {})
        self.quiz = self.data.get("quiz", {})
        self.telegram = self.data.get("telegram", {})
        self.runtime = self.data.get("runtime", {})
        self.resume_reference = self.data.get("resume_reference", "")
        self.dedup_career = bool(self.data.get("dedup_career", True))

    def enabled_sources(self) -> list[str]:
        return [name for name, s in self.sources.items() if s.get("enabled")]
