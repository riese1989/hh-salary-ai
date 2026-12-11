import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .adapters.sber_privet import set_code_provider
from .statuses import DEFAULT_STATUS, STATUS_BY_KEY

DETAIL_DIR = "report_files"


class ScanManager:
    """Управляет фоновым обновлением отчёта и ожиданием SMS-кода Sber Privet."""

    def __init__(self, cfg, args, scan_fn, store=None):
        self.cfg = cfg
        self.args = args
        self.scan_fn = scan_fn
        self.store = store
        self.lock = threading.Lock()
        self.status = "idle"
        self.error = ""
        self.phone = ""
        self._code_event = threading.Event()
        self._code_value = ""
        self._thread = None

    def mark_viewed(self, key: str) -> None:
        if self.store and key:
            self.store.mark_viewed(key)

    def viewed_keys(self) -> set:
        return self.store.viewed_keys() if self.store else set()

    def status_info(self, key: str) -> dict:
        if self.store and key:
            return self.store.status_info(key)
        return {"status": DEFAULT_STATUS, "history": []}

    def set_status(self, key: str, status: str) -> dict:
        if self.store and key:
            self.store.set_status(key, status)
        return self.status_info(key)

    def current_statuses(self) -> dict:
        return self.store.current_statuses() if self.store else {}

    def get_interview(self, key: str) -> dict:
        if self.store and key:
            return self.store.get_interview(key)
        return {"url": "", "scheduled_at": "", "notes": ""}

    def save_interview(self, key: str, url: str, scheduled_at: str) -> dict:
        if self.store and key:
            return self.store.save_interview(key, url or "", scheduled_at or "")
        return {"url": "", "scheduled_at": "", "notes": ""}

    def save_notes(self, key: str, notes: str) -> dict:
        if self.store and key:
            return self.store.save_notes(key, notes or "")
        return {"url": "", "scheduled_at": "", "notes": ""}

    def generate_quiz(self, key: str) -> dict:
        from .quiz import generate_quiz

        notes = ""
        if self.store and key:
            notes = self.store.get_interview(key).get("notes", "")

        quiz_cfg = (self.cfg.quiz if self.cfg else {}) or {}
        api_key = quiz_cfg.get("api_key", "") or ""
        model = quiz_cfg.get("model", "deepseek-chat")
        api_url = quiz_cfg.get("api_url", "https://api.deepseek.com/chat/completions")
        questions_per_point = int(quiz_cfg.get("questions_per_point", 4))
        options_per_question = int(quiz_cfg.get("options_per_question", 4))

        previous = self.store.recent_quiz_questions(key) if (self.store and key) else []

        result = generate_quiz(
            notes,
            api_key=api_key,
            model=model,
            api_url=api_url,
            questions_per_point=questions_per_point,
            options_per_question=options_per_question,
            previous_questions=previous,
        )

        questions = result.get("questions", [])
        if questions and self.store and key:
            self.store.add_quiz_questions(key, questions)
        return result

    def get_status(self) -> dict:
        with self.lock:
            return {"status": self.status, "error": self.error, "phone": self.phone}

    def request_code(self, phone: str) -> str:
        with self.lock:
            self.phone = phone or ""
            self._code_value = ""
            self._code_event.clear()
            self.status = "need_code"
        self._start_terminal_reader(phone or "")
        self._code_event.wait()
        return self._code_value

    def _start_terminal_reader(self, phone: str) -> None:
        def read():
            try:
                code = input(f"Введите код авторизации от Сбера (SMS на {phone}): ").strip()
                if code:
                    self.submit_code(code)
            except (EOFError, OSError):
                pass

        threading.Thread(target=read, daemon=True).start()

    def submit_code(self, code: str) -> None:
        with self.lock:
            self._code_value = (code or "").strip()
            if self.status == "need_code":
                self.status = "running"
        self._code_event.set()

    def start_refresh(self) -> bool:
        with self.lock:
            if self.status in ("running", "need_code"):
                return False
            self.status = "running"
            self.error = ""
        t = threading.Thread(target=self._run, daemon=True)
        self._thread = t
        t.start()
        return True

    def _run(self) -> None:
        set_code_provider(self.request_code)
        try:
            result = self.scan_fn(self.cfg, self.args, progress=True)
            if result.get("success") is False:
                self._set_status("error", result.get("error") or "скан не удался")
                return
            if not self.args.dry_run:
                store = result.get("store")
                if store:
                    for v, s in result.get("scored", []) + result.get("yellow", []):
                        store.mark_seen(v, s.score)
                    store.close()
            self._set_status("done")
        except Exception as e:
            self._set_status("error", str(e))
        finally:
            set_code_provider(None)

    def _set_status(self, status: str, error: str = "") -> None:
        with self.lock:
            self.status = status
            self.error = error


class _Handler(BaseHTTPRequestHandler):
    manager: ScanManager | None = None
    report_dir: str = "."
    report_filename: str = "report.html"

    def log_message(self, *args):  # suppress default logging
        pass

    def _send_json(self, obj: dict, status: int = 200) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: str, content_type: str) -> None:
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/status":
            self._send_json(self.manager.get_status())
            return
        if path == "/api/viewed":
            self._send_json(sorted(self.manager.viewed_keys()))
            return
        if path == "/api/statuses":
            self._send_json(self.manager.current_statuses())
            return
        if path == "/api/vacancy/status":
            query = urlparse(self.path).query
            params = dict(pair.split("=", 1) for pair in query.split("&") if "=" in pair)
            from urllib.parse import unquote
            key = unquote(params.get("key", ""))
            self._send_json(self.manager.status_info(key))
            return
        if path == "/api/vacancy/interview":
            query = urlparse(self.path).query
            params = dict(pair.split("=", 1) for pair in query.split("&") if "=" in pair)
            from urllib.parse import unquote
            key = unquote(params.get("key", ""))
            self._send_json(self.manager.get_interview(key))
            return
        if path in ("/", "/index.html", "/" + self.report_filename):
            self._send_file(os.path.join(self.report_dir, self.report_filename), "text/html; charset=utf-8")
            return
        if path.startswith("/" + DETAIL_DIR + "/"):
            name = os.path.basename(path[len(DETAIL_DIR) + 1:])
            self._send_file(os.path.join(self.report_dir, DETAIL_DIR, name), "text/html; charset=utf-8")
            return
        self.send_error(404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/refresh":
            ok = self.manager.start_refresh()
            self._send_json({"ok": ok})
            return
        if path == "/api/code":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {}
            self.manager.submit_code(data.get("code", ""))
            self._send_json({"ok": True})
            return
        if path == "/api/viewed":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {}
            self.manager.mark_viewed(data.get("key", ""))
            self._send_json({"ok": True})
            return
        if path == "/api/vacancy/status":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {}
            key = data.get("key", "")
            status = data.get("status", "")
            if status not in STATUS_BY_KEY:
                status = DEFAULT_STATUS
            self._send_json(self.manager.set_status(key, status))
            return
        if path == "/api/vacancy/interview":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {}
            key = data.get("key", "")
            self._send_json(self.manager.save_interview(
                key, data.get("url", ""), data.get("scheduled_at", "")
            ))
            return
        if path == "/api/vacancy/notes":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {}
            key = data.get("key", "")
            self._send_json(self.manager.save_notes(key, data.get("notes", "")))
            return
        if path == "/api/quiz/generate":
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {}
            key = data.get("key", "")
            try:
                self._send_json(self.manager.generate_quiz(key))
            except Exception as e:
                self._send_json({"questions": [], "error": str(e)})
            return
        self.send_error(404)


def serve_report(manager: ScanManager, report_dir: str, report_filename: str, host: str, port: int) -> ThreadingHTTPServer:
    _Handler.manager = manager
    _Handler.report_dir = report_dir
    _Handler.report_filename = report_filename
    server = ThreadingHTTPServer((host, port), _Handler)
    return server
