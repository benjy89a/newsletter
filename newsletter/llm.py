"""역할(report: 글 쓰기 / judge: 검수 판정 / translate: 번역)마다 쓸 LLM을 고른다.

.env의 LLM_REPORT / LLM_JUDGE / LLM_TRANSLATE 값(gemini 또는 openai)을 보고
OpenAI SDK 클라이언트와 모델 이름을 돌려준다. Gemini도 OpenAI 호환 주소를 쓰므로 SDK 하나로 둘 다 부른다.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from functools import lru_cache
from pathlib import Path

import httpx
from dotenv import load_dotenv
from openai import DefaultHttpxClient, OpenAI

from pydantic import BaseModel

# 어디서 실행해도 프로젝트 루트의 .env를 찾도록 경로를 고정한다
ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
# 역할별 기본 공급자. 글 쓰기·번역은 Gemini, 검수 판정은 쓴 모델과 다른 모델(OpenAI)로 교차 확인
DEFAULTS = {"report": "gemini", "judge": "openai", "translate": "gemini"}
ROLES = tuple(DEFAULTS)


def _has(key: str) -> bool:
    return bool(os.environ.get(key, "").strip())


class RateLimiter:
    """최근 60초 동안 보낸 요청이 rpm개가 되면, 가장 오래된 요청이 60초를 넘길 때까지 기다린다.

    여러 스레드에서 불러도 되게 lock으로 순서를 맞춘다.
    """

    def __init__(self, rpm: int):
        self.rpm, self.sent, self.lock = rpm, deque(), threading.Lock()

    def wait(self, request: httpx.Request) -> None:
        if request.method != "POST":           # 모델 목록 조회 같은 GET은 세지 않는다
            return
        with self.lock:
            while True:
                now = time.monotonic()
                while self.sent and now - self.sent[0] >= 60:
                    self.sent.popleft()
                if len(self.sent) < self.rpm:
                    self.sent.append(now)
                    return
                time.sleep(60 - (now - self.sent[0]) + 0.1)


@lru_cache(maxsize=None)
def _client(provider: str) -> OpenAI:
    if provider == "gemini":
        # 무료 등급은 분당 호출 한도가 낮다. 보내기 전에 GEMINI_RPM(기본 10)에 맞춰 속도를 늦추고,
        # 그래도 429가 나면 SDK가 기다렸다가 다시 시도한다
        limiter = RateLimiter(int(os.environ.get("GEMINI_RPM", "10")))
        http = DefaultHttpxClient(event_hooks={"request": [limiter.wait]})
        return OpenAI(base_url=GEMINI_BASE_URL, api_key=os.environ["GEMINI_API_KEY"],
                      max_retries=5, http_client=http)
    return OpenAI(api_key=os.environ["OPENAI_API_KEY"], max_retries=3)


def provider_for(role: str) -> tuple[str, str]:
    """(실제로 쓸 공급자, 메모)를 돌려준다. 키가 없으면 다른 공급자로 바꾼다."""
    wanted = os.environ.get(f"LLM_{role.upper()}", DEFAULTS.get(role, "gemini")).strip().lower()
    if wanted == "openai" and not _has("OPENAI_API_KEY"):
        return "gemini", "OPENAI_API_KEY 없음 → gemini로 대체"
    if wanted == "gemini" and not _has("GEMINI_API_KEY"):
        if _has("OPENAI_API_KEY"):
            return "openai", "GEMINI_API_KEY 없음 → openai로 대체"
        raise RuntimeError(".env에 GEMINI_API_KEY 또는 OPENAI_API_KEY를 넣어 주세요.")
    return wanted, ""


def get_client(role: str) -> tuple[OpenAI, str]:
    """role('report' | 'judge' | 'translate')에 맞는 (client, model)을 돌려준다."""
    provider, _ = provider_for(role)
    model = (os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite") if provider == "gemini"
             else os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"))
    return _client(provider), model.strip()


def describe() -> str:
    """단계별로 어떤 공급자·모델을 쓰는지 한 줄씩 보여 준다. 로그 확인용."""
    lines = []
    for role in ROLES:
        provider, note = provider_for(role)
        _, model = get_client(role)
        lines.append(f"{role:<9} →{provider:<6} {model}" + (f"  ({note})" if note else ""))
    return "\n".join(lines)


def structured(role: str, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
    """구조화된 출력 한 번 호출. 모델이 형식을 못 지키면 예외를 낸다."""
    client, model = get_client(role)
    msg = client.chat.completions.parse(
        model=model, temperature=0,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format=schema).choices[0].message
    if msg.parsed is None:
        raise RuntimeError(f"{role}: 구조화 출력 실패 ({msg.refusal or 'parsed=None'})")
    return msg.parsed
