"""Учётные записи сайта AiqynDoc: регистрация, вход, сессии, тариф.

Пользователи хранятся в data/users.json (файл в .gitignore). Пароли не хранятся:
сохраняется только соль и хэш PBKDF2-HMAC-SHA256. Сессии живут в памяти процесса,
поэтому после перезапуска сайта нужно войти заново.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from pathlib import Path

ITERATIONS = 200_000
SESSION_TTL = 30 * 24 * 3600
COOKIE = "aiqyn_session"
PLANS = {"free": "Старт", "business": "Business"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.code = code


class UserStore:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.sessions: dict[str, tuple[str, float]] = {}

    # ------------------------------------------------------------ файл
    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self, users: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _hash(password: str, salt: str) -> str:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS).hex()

    @staticmethod
    def public(email: str, u: dict) -> dict:
        return {"email": email, "name": u.get("name", ""), "company": u.get("company", ""),
                "plan": u.get("plan", "free"), "plan_name": PLANS.get(u.get("plan", "free"), "Старт")}

    # ------------------------------------------------------------ операции
    def signup(self, name: str, email: str, password: str, company: str = "") -> tuple[dict, str]:
        name, email, company = (name or "").strip(), (email or "").strip().lower(), (company or "").strip()
        if len(name) < 2:
            raise AuthError("Укажите имя")
        if not EMAIL_RE.match(email):
            raise AuthError("Проверьте адрес почты")
        if len(password or "") < 8:
            raise AuthError("Пароль должен быть не короче 8 символов")
        with self.lock:
            users = self._load()
            if email in users:
                raise AuthError("Аккаунт с этой почтой уже есть. Войдите.", 409)
            salt = secrets.token_hex(16)
            users[email] = {"name": name[:80], "company": company[:120], "salt": salt,
                            "hash": self._hash(password, salt), "plan": "free", "created": int(time.time())}
            self._save(users)
            return self.public(email, users[email]), self._new_session(email)

    def signin(self, email: str, password: str) -> tuple[dict, str]:
        email = (email or "").strip().lower()
        with self.lock:
            u = self._load().get(email)
        # одинаковая работа и одинаковый ответ, есть пользователь или нет
        salt = u["salt"] if u else "00" * 16
        ok = hmac.compare_digest(self._hash(password or "", salt), u["hash"] if u else "0" * 64)
        if not (u and ok):
            raise AuthError("Неверная почта или пароль", 401)
        return self.public(email, u), self._new_session(email)

    def _new_session(self, email: str) -> str:
        token = secrets.token_urlsafe(32)
        self.sessions[token] = (email, time.time() + SESSION_TTL)
        return token

    def user_by_token(self, token: str | None) -> dict | None:
        if not token or token not in self.sessions:
            return None
        email, exp = self.sessions[token]
        if exp < time.time():
            self.sessions.pop(token, None)
            return None
        with self.lock:
            u = self._load().get(email)
        return self.public(email, u) if u else None

    def signout(self, token: str | None) -> None:
        if token:
            self.sessions.pop(token, None)

    def set_plan(self, email: str, plan: str) -> dict:
        if plan not in PLANS:
            raise AuthError("Неизвестный тариф")
        with self.lock:
            users = self._load()
            if email not in users:
                raise AuthError("Пользователь не найден", 404)
            users[email]["plan"] = plan
            self._save(users)
            return self.public(email, users[email])
