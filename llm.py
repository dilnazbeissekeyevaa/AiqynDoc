"""Клиент LLM на стандартной библиотеке (без SDK): Gemini, OpenAI-совместимые API, Anthropic, Ollama.

Модель всегда просим вернуть JSON. Есть повторы при лимитах (429) и кэш ответов на диске,
чтобы повторный прогон не тратил квоту бесплатного тарифа.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


class LLMError(Exception):
    pass


class LLMFatalError(LLMError):
    """Ошибка, которую бессмысленно повторять: неверный ключ, модель не найдена."""


DEFAULT_MODELS = {
    "gemini": "gemini-3.8-flash",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-4-5",
    "ollama": "qwen2.5:7b",
}


def parse_json(text: str):
    """Достаёт JSON из ответа модели, даже если он обёрнут в ```json ... ```."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    start, end = t.find("{"), t.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(t[start:end + 1])
        except json.JSONDecodeError:
            pass
    raise LLMError("Модель вернула невалидный JSON")


class LLMClient:
    def __init__(self, provider: str, model: str | None = None, api_key: str | None = None,
                 base_url: str | None = None, temperature: float = 0.0, cache_dir: str | None = ".cache/llm",
                 timeout: int = 180, max_retries: int = 6, min_interval: float = 0.0, log=None):
        self.provider = provider
        self.model = model or DEFAULT_MODELS.get(provider, "")
        self.api_key = api_key
        self.base_url = base_url
        self.temperature = temperature
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.timeout = timeout
        self.max_retries = max_retries
        self.min_interval = min_interval
        self.log = log or (lambda m: print(m, file=sys.stderr))
        self.stats = {"calls": 0, "cached": 0, "input_tokens": 0, "output_tokens": 0, "retries": 0}
        self._last_call = 0.0

    @property
    def label(self) -> str:
        return f"{self.provider} / {self.model}"

    # ------------------------------------------------------------ public
    def complete_json(self, system: str, user: str, max_tokens: int = 16384) -> dict:
        key = hashlib.sha256(json.dumps([self.provider, self.model, self.temperature, system, user],
                                        ensure_ascii=False).encode()).hexdigest()
        if self.cache_dir:
            cached = self.cache_dir / f"{key}.json"
            if cached.exists():
                self.stats["cached"] += 1
                return json.loads(cached.read_text(encoding="utf-8"))

        last_err = None
        prompt = user
        for attempt in range(2):           # вторая попытка — если пришёл невалидный JSON
            text = self._call(system, prompt, max_tokens)
            try:
                data = parse_json(text)
                break
            except LLMError as e:
                last_err = e
                prompt = user + "\n\nВАЖНО: верни ТОЛЬКО валидный JSON без пояснений и без markdown."
        else:
            raise last_err  # type: ignore[misc]

        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            (self.cache_dir / f"{key}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    # ------------------------------------------------------------ transport
    def _call(self, system: str, user: str, max_tokens: int) -> str:
        if self.provider == "gemini":
            url = (self.base_url or "https://generativelanguage.googleapis.com/v1beta") + \
                f"/models/{self.model}:generateContent"
            headers = {"x-goog-api-key": self.api_key or ""}
            body = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": self.temperature, "maxOutputTokens": max_tokens,
                                     "responseMimeType": "application/json"},
            }
        elif self.provider in ("openai", "ollama"):
            base = self.base_url or ("http://localhost:11434/v1" if self.provider == "ollama"
                                     else "https://api.openai.com/v1")
            url = base.rstrip("/") + "/chat/completions"
            headers = {"Authorization": f"Bearer {self.api_key or 'ollama'}"}
            body = {"model": self.model, "temperature": self.temperature,
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        elif self.provider == "anthropic":
            url = (self.base_url or "https://api.anthropic.com/v1").rstrip("/") + "/messages"
            headers = {"x-api-key": self.api_key or "", "anthropic-version": "2023-06-01"}
            body = {"model": self.model, "max_tokens": min(max_tokens, 16000), "temperature": self.temperature,
                    "system": system, "messages": [{"role": "user", "content": user}]}
        else:
            raise LLMError(f"Неизвестный провайдер: {self.provider}")

        data = self._post(url, headers, body)
        return self._extract(data)

    def _post(self, url: str, headers: dict, body: dict) -> dict:
        payload = json.dumps(body).encode("utf-8")
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval - (time.time() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            req = urllib.request.Request(url, data=payload, method="POST",
                                         headers={"Content-Type": "application/json", **headers})
            self._last_call = time.time()
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    self.stats["calls"] += 1
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", errors="replace")
                if e.code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    delay = self._retry_delay(e, detail, attempt)
                    if e.code == 429 and delay > 300:
                        raise LLMFatalError(
                            f"Исчерпан лимит бесплатных запросов на этом ключе (сервис просит подождать "
                            f"~{delay / 3600:.1f} ч). Возьмите ключ с другого Google-аккаунта.")
                    self.stats["retries"] += 1
                    self.log(f"  LLM: HTTP {e.code}, повтор через {delay:.0f} с…")
                    time.sleep(delay)
                    continue
                if e.code in (401, 403):
                    raise LLMFatalError(f"Ключ API не принят (HTTP {e.code}). Проверьте .env. Ответ: {detail[:300]}")
                if e.code == 404:
                    raise LLMFatalError(f"Модель или адрес не найдены (HTTP 404): {self.model}. Укажите другую модель в GEMINI_MODEL (список: aistudio.google.com). Ответ API: {detail[:400]}")
                raise LLMError(f"HTTP {e.code}: {detail[:500]}")
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt < self.max_retries:
                    self.stats["retries"] += 1
                    delay = min(5 * 2 ** attempt, 60)
                    self.log(f"  LLM: сетевая ошибка ({e}), повтор через {delay} с…")
                    time.sleep(delay)
                    continue
                raise LLMError(f"Нет соединения с API: {e}")
        raise LLMError("Превышено число повторов")

    @staticmethod
    def _retry_delay(e, detail: str, attempt: int) -> float:
        m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', detail)
        if m:
            return float(m.group(1)) + 1
        ra = e.headers.get("Retry-After") if e.headers else None
        if ra and ra.replace(".", "").isdigit():
            return float(ra) + 1
        return min(5 * 2 ** attempt, 60)

    def _extract(self, data: dict) -> str:
        try:
            if self.provider == "gemini":
                usage = data.get("usageMetadata", {})
                self.stats["input_tokens"] += usage.get("promptTokenCount", 0)
                self.stats["output_tokens"] += usage.get("candidatesTokenCount", 0)
                cand = data["candidates"][0]
                parts = cand.get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                if not text:
                    raise LLMError(f"Пустой ответ модели (finishReason={cand.get('finishReason')})")
                return text
            if self.provider in ("openai", "ollama"):
                usage = data.get("usage", {})
                self.stats["input_tokens"] += usage.get("prompt_tokens", 0)
                self.stats["output_tokens"] += usage.get("completion_tokens", 0)
                return data["choices"][0]["message"]["content"]
            usage = data.get("usage", {})
            self.stats["input_tokens"] += usage.get("input_tokens", 0)
            self.stats["output_tokens"] += usage.get("output_tokens", 0)
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, IndexError) as e:
            raise LLMError(f"Неожиданный формат ответа API: {json.dumps(data, ensure_ascii=False)[:400]}") from e


def client_from_env(provider: str | None = None, model: str | None = None, **kw) -> LLMClient:
    """Создаёт клиента по переменным окружения (.env)."""
    provider = (provider or os.getenv("LLM_PROVIDER") or "").strip().lower()
    if not provider:
        for p, var in (("gemini", "GEMINI_API_KEY"), ("openai", "OPENAI_API_KEY"),
                       ("anthropic", "ANTHROPIC_API_KEY"), ("ollama", "OLLAMA_MODEL")):
            if os.getenv(var) and "your_" not in os.getenv(var, ""):
                provider = p
                break
    if not provider:
        raise LLMError("Не найден ключ LLM. Скопируйте .env.example в .env и укажите GEMINI_API_KEY "
                       "(или запустите с --offline для проверки только правилами).")
    up = provider.upper()
    api_key = os.getenv(f"{up}_API_KEY")
    if provider != "ollama" and (not api_key or "your_" in api_key):
        raise LLMError(f"Не задан {up}_API_KEY в .env")
    model = model or os.getenv(f"{up}_MODEL") or DEFAULT_MODELS.get(provider)
    base_url = os.getenv(f"{up}_BASE_URL")
    if provider == "ollama" and base_url and not base_url.rstrip("/").endswith("/v1"):
        base_url = base_url.rstrip("/") + "/v1"
    return LLMClient(provider, model, api_key=api_key, base_url=base_url, **kw)
