"""근거 대조 코드 검사. LLM 없이 돈다. 글 레터(feature.draft_issues)가 쓴다."""
from __future__ import annotations

import re

from .schema import Candidate

# "시청역에서", "안국역 3번 출구"처럼 역 이름. 두 글자 이상 + '역' + 조사/공백/끝 (역사·지역 같은 낱말은 피한다)
_STATION = re.compile(r"([가-힣0-9]{2,})역(?=[\s,.)·에이은을과와으까]|$)")

_NEXT_YEAR = ("明年", "明年度", "내년", "이듬해")


def _evidence(cand: Candidate) -> str:
    """근거 문자열. 본문에 연도 없이 '12月15日至明年3月28日'처럼 쓰는 기사가 많아 게시 연도(와 이듬해)를 더한다."""
    parts = [cand.title, cand.summary, cand.address, cand.station_hint,
             str(cand.start or ""), str(cand.end or "")]
    if cand.published:
        year = cand.published.year
        # '오는 25일까지'처럼 달이 없는 날짜를 위해 게시 월도 근거로 둔다. 게시 '일'은 넣지 않는다
        # (넣으면 게시일을 행사 시작일로 지어낸 '12월 18일 ~ 25일'도 통과해 버린다)
        parts += [str(year), str(cand.published.month)]
        if any(w in cand.summary for w in _NEXT_YEAR):
            parts.append(str(year + 1))
    return " ".join(parts)


def unsupported_stations(text: str, cand: Candidate) -> list[str]:
    """글에 나온 역 이름 중 근거 후보(제목·요약·주소·교통)에 없는 것."""
    # '수성못'(주소)만 있고 '수성못역'은 없는 경우를 잡도록 '○○역'이 통째로 근거에 있어야 한다
    evidence, out = re.sub(r"\s", "", _evidence(cand)), []
    for name in _STATION.findall(text):
        if f"{name}역" not in evidence and f"{name}역" not in out:
            out.append(f"{name}역")
    return out
