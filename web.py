"""Сайт AiqynDoc: python -m validator.web  →  http://127.0.0.1:8000

Сервер на стандартной библиотеке Python. Загружаете документ — агент проверяет его
в фоне, страница показывает ход проверки и интерактивный отчёт.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from http.cookies import SimpleCookie

from .auth import COOKIE, SESSION_TTL, AuthError, UserStore
from .ingest import SUPPORTED
from .pipeline import ROOT, PipelineError, load_env, run_pipeline

STATIC = Path(__file__).resolve().parent / "static"
UPLOADS = ROOT / "uploads"
REPORTS = ROOT / "reports"
SAMPLE = ROOT / "docs" / "requirements.md"
MAX_UPLOAD = 20 * 1024 * 1024
USERS = UserStore(ROOT / "data" / "users.json")

JOBS: dict[str, dict] = {}
LOCK = threading.Lock()


def _model_info() -> dict:
    provider = (os.getenv("LLM_PROVIDER") or "").strip().lower()
    if not provider:
        for p, var in (("gemini", "GEMINI_API_KEY"), ("openai", "OPENAI_API_KEY"),
                       ("anthropic", "ANTHROPIC_API_KEY"), ("ollama", "OLLAMA_MODEL")):
            if os.getenv(var) and "your_" not in os.getenv(var, ""):
                provider = p
                break
    up = provider.upper()
    key = os.getenv(f"{up}_API_KEY", "") if provider else ""
    has_key = provider == "ollama" or bool(key and "your_" not in key)
    return {"provider": provider or None, "model": os.getenv(f"{up}_MODEL") if provider else None,
            "has_key": bool(provider) and has_key}


def _run_job(job_id: str, path: Path, name: str, offline: bool, model: str | None, batch: int):
    job = JOBS[job_id]

    def log(msg: str):
        with LOCK:
            job["logs"].append(msg)
            m = re.search(r"пачка (\d+)/(\d+)", msg)
            if m:
                job["progress"] = {"done": int(m.group(1)) - 1, "total": int(m.group(2))}

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^\w.-]+", "_", Path(name).stem)[:40] or "document"
    out = REPORTS / "web" / f"{stamp}_{safe}.md"
    try:
        data = run_pipeline(str(path), str(out), offline=offline, model=model or None, batch_size=batch,
                            min_interval=float(os.getenv("LLM_MIN_INTERVAL", "0") or 0),
                            display_name=name, log=log)
        with LOCK:
            job.update(status="done", result=data, md=str(out), json=str(out.with_suffix(".json")))
    except PipelineError as e:
        with LOCK:
            job.update(status="error", error=str(e))
    except Exception as e:  # noqa: BLE001 — показываем любую ошибку в интерфейсе
        with LOCK:
            job.update(status="error", error=f"{type(e).__name__}: {e}")


class Handler(BaseHTTPRequestHandler):
    server_version = "AiqynDoc/1.0"

    def log_message(self, fmt, *args):
        pass

    # ------------------------------------------------------------ helpers
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200, extra: dict | None = None):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", extra)

    def _token(self) -> str | None:
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return c[COOKIE].value if COOKIE in c else None

    def _body_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if not 0 < length <= 64 * 1024:
            return {}
        try:
            obj = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return obj if isinstance(obj, dict) else {}

    @staticmethod
    def _cookie(token: str, max_age: int = SESSION_TTL) -> dict:
        return {"Set-Cookie": f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"}

    def _auth(self, path: str):
        """POST /api/auth/* и /api/plan."""
        try:
            if path in ("/api/auth/signup", "/api/auth/signin"):
                b = self._body_json()
                if path.endswith("signup"):
                    user, tok = USERS.signup(b.get("name", ""), b.get("email", ""), b.get("password", ""),
                                             b.get("company", ""))
                else:
                    user, tok = USERS.signin(b.get("email", ""), b.get("password", ""))
                return self._json({"user": user}, 200, self._cookie(tok))
            if path == "/api/auth/signout":
                USERS.signout(self._token())
                return self._json({"user": None}, 200, self._cookie("", 0))
            if path == "/api/plan":
                user = USERS.user_by_token(self._token())
                if not user:
                    raise AuthError("Сначала войдите в аккаунт", 401)
                return self._json({"user": USERS.set_plan(user["email"], self._body_json().get("plan", ""))})
        except AuthError as e:
            return self._json({"error": str(e)}, e.code)
        return self._json({"error": "not found"}, 404)

    # ------------------------------------------------------------ GET
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/auth/me":
            return self._json({"user": USERS.user_by_token(self._token())})
        if path == "/api/config":
            latest = REPORTS / "report.json"
            return self._json({**_model_info(), "sample": SAMPLE.exists(), "latest": latest.exists(),
                               "formats": list(SUPPORTED)})
        if path == "/api/latest":
            latest = REPORTS / "report.json"
            if not latest.exists():
                return self._json({"error": "Отчёт reports/report.json ещё не создан"}, 404)
            data = json.loads(latest.read_text(encoding="utf-8"))
            if "document" not in data:
                return self._json({"error": "Этот отчёт создан старой версией агента — запустите проверку заново"}, 409)
            data["report_md"], data["report_json"] = "reports/report.md", "reports/report.json"
            return self._json(data)
        m = re.fullmatch(r"/api/job/([\w-]+)", path)
        if m:
            job = JOBS.get(m.group(1))
            if not job:
                return self._json({"error": "нет такой задачи"}, 404)
            with LOCK:
                snap = {k: v for k, v in job.items() if k != "result"}
                snap["logs"] = list(job["logs"])
                if job["status"] == "done":
                    snap["result"] = job["result"]
            return self._json(snap)
        m = re.fullmatch(r"/download/(latest|[\w-]+)\.(md|json)", path)
        if m:
            if m.group(1) == "latest":
                f = REPORTS / f"report.{m.group(2)}"
            else:
                job = JOBS.get(m.group(1), {})
                f = Path(job.get(m.group(2), "")) if job.get(m.group(2)) else None
            if not f or not f.exists():
                return self._json({"error": "файл не найден"}, 404)
            ctype = "text/markdown; charset=utf-8" if m.group(2) == "md" else "application/json; charset=utf-8"
            return self._send(200, f.read_bytes(), ctype,
                              {"Content-Disposition": f'attachment; filename="report.{m.group(2)}"'})
        self._json({"error": "not found"}, 404)

    # ------------------------------------------------------------ POST
    def do_POST(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path.startswith("/api/auth/") or path == "/api/plan":
            return self._auth(path)
        if path != "/api/run":
            return self._json({"error": "not found"}, 404)
        with LOCK:
            if any(j["status"] == "running" for j in JOBS.values()):
                return self._json({"error": "Проверка уже идёт — дождитесь окончания"}, 409)
        offline = self.headers.get("X-Offline") == "1"
        model = unquote(self.headers.get("X-Model", "")).strip()
        batch = int(self.headers.get("X-Batch", "8") or 8)
        if self.headers.get("X-Sample") == "1":
            if not SAMPLE.exists():
                return self._json({"error": "Файл docs/requirements.md не найден"}, 400)
            path, name = SAMPLE, "docs/requirements.md"
        else:
            length = int(self.headers.get("Content-Length", "0") or 0)
            name = unquote(self.headers.get("X-Filename", "document.md"))
            ext = Path(name).suffix.lower()
            if ext not in SUPPORTED:
                return self._json({"error": f"Формат {ext or '?'} не поддерживается. "
                                            f"Можно: {', '.join(SUPPORTED)}"}, 400)
            if not 0 < length <= MAX_UPLOAD:
                return self._json({"error": "Пустой или слишком большой файл (до 20 МБ)"}, 400)
            UPLOADS.mkdir(exist_ok=True)
            path = UPLOADS / f"{uuid.uuid4().hex[:8]}{ext}"
            path.write_bytes(self.rfile.read(length))
        load_env(ROOT / ".env")
        job_id = uuid.uuid4().hex[:10]
        with LOCK:
            JOBS[job_id] = {"id": job_id, "status": "running", "logs": [], "progress": None,
                            "file": name, "offline": offline, "started": time.time()}
        threading.Thread(target=_run_job, args=(job_id, path, name, offline, model, batch), daemon=True).start()
        self._json({"job_id": job_id})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m validator.web", description="AiqynDoc — сайт агента проверки требований")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true", help="не открывать браузер автоматически")
    args = ap.parse_args(argv)
    load_env(ROOT / ".env")
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}"
    print(f"AiqynDoc запущен: {url}\nОстановить: Ctrl+C", flush=True)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
