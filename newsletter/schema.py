"""데이터 모양.

- Candidate: 수집기가 내놓는 후보 한 건. 소스가 달라도 이 모양 하나로 맞춘다.
- Phrase / PhraseText: 오늘의 한국어 한마디(한국어판)와 그 번역 칸.
글 레터의 초안·결과 모양은 feature.py, 번역 모양은 feature_translate.py에 있다.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class Candidate(BaseModel):
    """수집한 후보 한 건."""

    id: str                                   # "소스:고유값" — 선별 결과를 되짚을 때 쓴다
    kind: Literal["event", "article", "spot"]  # 행사(기간 있음) / 기사 / 상설 명소
    source: str
    lang: Literal["ko", "zh-TW"]              # 간체 소스는 수집 단계에서 대만 번체로 바꿔 둔다
    title: str
    summary: str = ""
    url: str
    published: datetime | None = None
    start: date | None = None
    end: date | None = None
    address: str = ""
    station_hint: str = ""                    # 소스가 교통 정보를 줄 때만 채운다
    image: str = ""
    tags: list[str] = []                      # "kpop": K-pop 재료 (글 레터는 K-pop과 그 밖의 재료를 반반 섞는다)

    def brief(self, limit: int = 300) -> str:
        """LLM에 보여 줄 한 덩어리 설명."""
        mark = "[K-pop] " if "kpop" in self.tags else ""
        parts = [f"{mark}[{self.kind}|{self.source}|{self.lang}] {self.title}"]
        if self.published:                      # 본문의 '12월 15일', '明年' 같은 날짜를 해석할 기준
            parts.append(f"게시: {self.published:%Y-%m-%d}")
        if self.start:
            parts.append(f"기간: {self.start} ~ {self.end or '?'}")
        if self.address:
            parts.append(f"주소: {self.address}")
        if self.station_hint:
            parts.append(f"교통: {self.station_hint}")
        if self.summary:
            parts.append(f"내용: {self.summary[:limit]}")
        parts.append(f"URL: {self.url}")
        return "\n".join(parts)


class Phrase(BaseModel):
    """오늘의 한국어 한마디. 원문 근거 없이 쓰는 고정 코너."""
    korean: str = Field(description="여행에서 바로 쓸 짧은 한국어 문장 하나")
    romanization: str = Field(description="발음 로마자 표기 (예: Myeot si-kkaji haeyo?)")
    meaning: str = Field(description="뜻")
    usage: str = Field(description="언제 쓰는지 한두 문장. 이번 호 내용과 이어지면 좋다")


class PhraseText(BaseModel):
    meaning: str = Field(description="한국어 문장의 뜻을 이 언어로")
    usage: str = Field(description="언제 쓰는지 이 언어로")
