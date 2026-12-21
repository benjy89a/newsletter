"""그래프 노드가 주입받는 기본 의존성과 작은 도우미. 테스트는 여기 대신 가짜 함수를 넣는다."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

from pydantic import BaseModel

from .schema import Candidate

LLMCall = Callable[[str, str, type[BaseModel]], BaseModel]      # (system, user, schema) -> parsed


def default_llm(role: str) -> LLMCall:
    """role(report / judge / translate)에 맞는 LLM. llm.py는 부를 때 불러온다(테스트에서는 불러오지 않는다)."""
    def call(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        from .llm import structured
        return structured(role, system, user, schema)
    return call


def default_collect(now: datetime):
    from .sources import collect_all
    return collect_all(now)


def dedupe(items: list[Candidate]) -> list[Candidate]:
    """URL(utm_ 꼬리표·#조각 제외)이나 제목 앞 30자가 같으면 같은 후보로 본다.

    쿼리 전체를 지우면 안 된다. Korea.net은 ?articleId=, 일부 매체는 ?idxno=로 기사를 구분한다.
    """
    urls, titles, out = set(), set(), []
    for c in items:
        url = re.sub(r"utm_\w+=[^&#]*&?", "", c.url.split("#")[0]).rstrip("?&/")
        title = re.sub(r"\W", "", c.title)[:30]
        if url in urls or title in titles:
            continue
        urls.add(url)
        titles.add(title)
        out.append(c)
    return out
