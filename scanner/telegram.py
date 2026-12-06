import logging

import requests

log = logging.getLogger("scanner")

API = "https://api.telegram.org"


class TelegramClient:
    def __init__(self, telegram_cfg: dict):
        self.cfg = telegram_cfg or {}
        self.token = self.cfg.get("bot_token", "")
        self.chat_id = self.cfg.get("chat_id", "")
        self.parse_mode = self.cfg.get("parse_mode", "HTML")

    def resolve_chat_id(self) -> str:
        if self.chat_id:
            return self.chat_id
        r = requests.get(f"{API}/bot{self.token}/getUpdates", timeout=30)
        r.raise_for_status()
        data = r.json()
        for upd in data.get("result", []):
            msg = upd.get("message") or upd.get("edited_message")
            if msg and msg.get("chat"):
                self.chat_id = str(msg["chat"]["id"])
                return self.chat_id
        return ""

    def send(self, text: str) -> int:
        if not self.token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN не задан")
        chat_id = self.resolve_chat_id()
        if not chat_id:
            raise RuntimeError(
                "Не удалось определить chat_id. Отправьте /start боту и повторите запуск."
            )
        r = requests.post(
            f"{API}/bot{self.token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": self.parse_mode},
            timeout=30,
        )
        r.raise_for_status()
        if not r.json().get("ok"):
            raise RuntimeError(f"Telegram error: {r.json()}")
        log.info("Sent %d chars to chat %s", len(text), chat_id)
        return chat_id
