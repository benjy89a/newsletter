"""KOPIS(공연예술통합전산망) Open API 수집기. K-pop 공연만 골라 글 재료로 만든다. KOPIS_KEY가 있을 때만 쓴다.

2026-12-21 실제 응답으로 확인한 것
- https + User-Agent 헤더가 있어야 한다. 주소는 날마다 달랐다: 12-18엔 www가 200이었고,
  12-21엔 www가 301로 kopis.or.kr로 넘겼다 → kopis.or.kr을 직접 부른다
- 동시에 6건씩 부르면 400 "Request Blocked"가 섞여 나온다 → 동시 2건, 400·429·5xx는 쉬었다가 다시 부른다
- 오류 메시지의 URL에 인증키가 들어가므로, 밖으로 내보내는 예외에서는 URL을 뺀다(KopisError)
- 공연목록 pblprfr: 기간 최대 31일, 한 페이지 최대 100건. 대중음악(CCCD) 4주 조회 = 397건(4페이지)
- 공연상세 pblprfr/{mt20id}: 출연진·공연시간·가격·예매처는 있지만 줄거리(sty)는 콘서트에서 거의 비어 있다
- 공연시설 prfplc/{mt10id}: 주소(adres)는 여기에만 있다. 주제 검사가 주소로 도시를 세므로 꼭 붙인다

K-pop 고르기 (screen): 대중음악 목록에는 인디·트로트·재즈·발라드가 섞여 있다. 범위는 사용자가 정했다(2026-12-21):
외국인에게 인기 있는 아이돌 30팀(newsletter/kpop_artists.json, 사용자가 30팀을 유지하며 고친다).
페스티벌·쇼케이스도 30팀 이름이 제목에 있을 때만 넣는다. LLM은 쓰지 않는다(코드만).
1. 제목에 30팀 이름(별칭·멤버 포함)이나 'K-POP'이 있으면 넣는다
2. 나머지는 버린다. 페스티벌·쇼케이스인데 30팀 이름이 없으면 그렇다고 이유에 남긴다
(12-21 한때 페스티벌·쇼케이스를 LLM에 물었으나 밴드 쇼케이스를 K-pop으로 잘못 넣어서 뺐다)
결정마다 이유를 남긴다. collect_all이 이 기록을 data/cache/kopis_screen_날짜.json에 쓴다

재료 만들기: 줄거리 대신 구조화 필드(장소·일시·출연·가격·예매처·공연장 정보)를 ' / '로 엮어 summary를 만든다.
처음엔 재료 기준을 다른 소스처럼 250자로 두었으나(A안), 통과 여부가 출연진·주최 칸 길이로 갈려서
(iKON 팬콘 240자 탈락, 2am 335자 통과) 필수 칸이 다 있는지로 바꿨다(feature.KOPIS_FIELDS, 2026-12-21).
"""
from __future__ import annotations

import json
import os
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from ..config import EVENT_DAYS, USER_AGENT
from ..schema import Candidate
from .rss import clean

BASE = "https://kopis.or.kr/openApi/restful"
POP = "CCCD"            # 장르 코드: 대중음악
PAGE = 100              # 한 페이지 최대
MAX_DAYS = 31           # 한 번에 조회할 수 있는 최대 기간
WORKERS = 2             # 상세 동시 요청 수. 6이면 차단이 섞인다
RETRIES = 3

ARTISTS_FILE = Path(__file__).resolve().parent.parent / "kpop_artists.json"


def _key() -> str:
    return os.environ.get("KOPIS_KEY", "").strip()


class KopisError(RuntimeError):
    """인증키가 든 URL 없이 경로와 상태만 담는 예외."""


def _get(path: str, **params) -> ET.Element:
    status = ""
    for attempt in range(RETRIES):
        try:
            resp = requests.get(f"{BASE}/{path}", params={"service": _key(), **params}, headers=USER_AGENT,
                                timeout=30)
        except requests.RequestException as exc:
            status = type(exc).__name__
        else:
            if resp.ok:
                try:
                    return ET.fromstring(resp.content)
                except ET.ParseError:
                    status = "XML 아님"
            else:
                status = str(resp.status_code)
                if resp.status_code not in (400, 429) and resp.status_code < 500:
                    break
        time.sleep(2 ** attempt)
    raise KopisError(f"KOPIS {path.split('/')[0]} 실패: {status}") from None


def _text(el: ET.Element | None, tag: str) -> str:
    """빈 칸이 ' '로 오므로 공백을 정리한다."""
    if el is None:
        return ""
    return clean(el.findtext(tag) or "")


def _ymd(s: str) -> date | None:
    try:
        return datetime.strptime(s, "%Y.%m.%d").date()
    except (TypeError, ValueError):
        return None


# ── 목록
def list_shows(start: date, end: date, get=_get) -> list[dict]:
    """기간 안의 대중음악 공연 목록. 31일씩 끊고, 한 페이지가 100건이면 다음 페이지를 본다."""
    rows, seen = [], set()
    lo = start
    while lo <= end:
        hi = min(end, lo + timedelta(days=MAX_DAYS - 1))
        page = 1
        while True:
            root = get("pblprfr", stdate=f"{lo:%Y%m%d}", eddate=f"{hi:%Y%m%d}", cpage=page, rows=PAGE, shcate=POP)
            dbs = root.findall("db")
            for db in dbs:
                row = {t: _text(db, t) for t in ("mt20id", "prfnm", "prfpdfrom", "prfpdto", "fcltynm", "area",
                                                 "poster", "prfstate")}
                if row["mt20id"] and row["mt20id"] not in seen:
                    seen.add(row["mt20id"])
                    rows.append(row)
            if len(dbs) < PAGE:
                break
            page += 1
        lo = hi + timedelta(days=1)
    return rows


# ── K-pop 고르기
_EDGE = "0-9A-Za-z가-힣"


# 한글 이름 뒤에 붙어도 되는 조사. '마마무가 나와요'는 잡고 '화사한 겨울'(화사+한)은 안 잡는다
_PARTICLE = r"(?:이|가|은|는|을|를|의|와|과|도|에|만|에서|이랑|랑)(?![가-힣])"


def _pattern(word: str, exact_case: bool) -> re.Pattern:
    """앞뒤에 영문·숫자·한글이 붙지 않은 word(한글 이름은 뒤에 조사만 허용).
    'LIVE' 안의 'IVE', '김지수' 안의 '지수', '화사한'의 '화사'는 안 잡는다."""
    after = rf"(?![{_EDGE}])" + (f"|(?={_PARTICLE})" if re.search("[가-힣]", word) else "")
    return re.compile(rf"(?<![{_EDGE}]){re.escape(word)}(?:{after})", 0 if exact_case else re.IGNORECASE)


def _word(word: str) -> re.Pattern:
    """행사를 나타내는 낱말. 한글 낱말은 붙여 써도 잡고('원먼스페스티벌'), 영문은 낱말 단위로 잡는다('FES' ≠ 'FESTIVE')."""
    if re.search("[가-힣]", word):
        return re.compile(re.escape(word), re.IGNORECASE)
    return re.compile(rf"(?<![0-9A-Za-z]){re.escape(word)}(?![0-9A-Za-z])", re.IGNORECASE)


class KpopRules:
    """kpop_artists.json을 읽은 판정 규칙."""

    def __init__(self, data: dict):
        self.artists = data["artists"]
        self.names: list[tuple[str, str, re.Pattern]] = []        # (팀, 찾은 이름, 패턴) — 제목용: 별칭 + 멤버
        self.teams: list[tuple[str, re.Pattern]] = []             # (팀, 패턴) — 소개글용: 별칭만
        self.aliases_of = {a["name"]: set(a["aliases"]) for a in self.artists}
        for a in self.artists:
            case = a.get("exact_case", False)
            for w in a["aliases"]:
                self.names.append((a["name"], w, _pattern(w, case)))
                self.teams.append((a["name"], _pattern(w, case)))
            for w in a.get("members", []):
                self.names.append((a["name"], w, _pattern(w, case)))
        self.kpop = [(w, _word(w)) for w in data["kpop_words"]]
        self.event = [(w, _word(w)) for w in data["festival_words"] + data["showcase_words"]]
        self.place_keywords: list[str] = data.get("place_keywords", [])

    @classmethod
    def load(cls, path: Path = ARTISTS_FILE) -> "KpopRules":
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def names_artist(self, text: str) -> str:
        """소개글에 30팀 이름(별칭만. 멤버 이름은 '정국'·'지수'처럼 흔한 말과 겹친다)이 있으면 그 팀, 없으면 ''."""
        return next((team for team, pat in self.teams if pat.search(text)), "")

    def artist(self, title: str) -> str:
        """제목에서 찾은 30팀 활동명. 멤버면 'KAI (EXO)', 팀이면 'EXO', 없으면 ''."""
        for team, word, pat in self.names:
            if pat.search(title):
                return team if word in self.aliases_of[team] else f"{word} ({team})"
        return ""

    def verdict(self, title: str) -> tuple[bool, str]:
        """제목 하나 → (K-pop인가, 이유). LLM 없이 코드만."""
        for team, word, pat in self.names:
            if pat.search(title):
                return True, f"코드: 30팀 '{team}'" + (f" (제목의 '{word}')" if word != team else "")
        if hit := next((w for w, pat in self.kpop if pat.search(title)), None):
            return True, f"코드: K-pop 행사 표시 '{hit}'"
        if hit := next((w for w, pat in self.event if pat.search(title)), None):
            return False, f"코드: '{hit}'이지만 30팀 이름 없음"
        return False, "코드: 30팀 아님"


def tour_key(title: str) -> str:
    """같은 투어의 도시별 공연을 하나로 보는 열쇠. [부산], (앵콜) 같은 꼬리를 뗀다."""
    t = re.sub(r"\[[^\]]*\]|\([^)]*앵콜[^)]*\)", " ", title)
    return re.sub(r"\s+", " ", t).strip().lower()


def screen(rows: list[dict], rules: KpopRules | None = None) -> tuple[list[dict], list[dict]]:
    """K-pop 공연(30팀 · 제목에 K-POP)만 남긴다. (남은 목록, 판정 기록 전체)를 돌려준다.

    판정 기록 한 줄: {mt20id, prfnm, area, tour, kpop, by: code, reason}
    """
    rules = rules or KpopRules.load()
    record = []
    for row in rows:
        ok, why = rules.verdict(row["prfnm"])
        record.append({"mt20id": row["mt20id"], "prfnm": row["prfnm"], "area": row.get("area", ""),
                       "tour": tour_key(row["prfnm"]), "kpop": ok, "artist": rules.artist(row["prfnm"]),
                       "by": "code", "reason": why})
    keep = [row for row, rec in zip(rows, record) if rec["kpop"]]
    return keep, record


# ── 재료 만들기
def _yes(el: ET.Element, tag: str) -> bool:
    return _text(el, tag).upper() == "Y"


def show_candidate(row: dict, detail: ET.Element | None, venue: ET.Element | None, artist: str = "") -> Candidate:
    """목록 한 줄 + 공연상세 + 공연시설 → 후보 한 건. 줄거리 대신 구조화 필드를 ' / '로 엮는다.

    artist(30팀 활동명, 예: 'KAI (EXO)')가 있으면 출연 칸(본명 '김종인' 같은 것) 대신 '아티스트: 활동명'을 넣는다.
    """
    d = detail
    title = _text(d, "prfnm") or row["prfnm"]
    start = _ymd(_text(d, "prfpdfrom") or row["prfpdfrom"])
    end = _ymd(_text(d, "prfpdto") or row["prfpdto"])
    lines = []
    place = _text(d, "fcltynm") or row["fcltynm"]
    if place:
        lines.append(f"장소: {place}")
    when = " ".join(x for x in (f"{start:%Y.%m.%d}" if start else "",
                                "~ " + f"{end:%Y.%m.%d}" if end and end != start else "",
                                _text(d, "dtguidance")) if x)
    if when:
        lines.append(f"일시: {when}")
    if artist:
        lines.append(f"아티스트: {artist}")
    for label, tag in (("공연 시간", "prfruntime"), ("관람 연령", "prfage"), ("출연", "" if artist else "prfcast"),
                       ("가격", "pcseguidance")):
        if tag and (v := _text(d, tag)):
            lines.append(f"{label}: {v}")
    relates = [] if d is None else d.findall("relates/relate")
    sellers = [clean(r.findtext("relatenm") or "") for r in relates]
    if sellers := [s for s in sellers if s]:
        lines.append(f"예매: {', '.join(dict.fromkeys(sellers))}")
    host = _text(d, "entrpsnmH") or _text(d, "entrpsnmP") or _text(d, "entrpsnm")
    if host:
        lines.append(f"주최: {host}")
    if d is not None and _yes(d, "visit"):
        lines.append("해외 가수 내한 공연")
    if d is not None and _yes(d, "festival"):
        lines.append("축제 공연")
    if venue is not None:
        facts = []
        if (v := _text(venue, "fcltychartr")) and not v.startswith("기타"):
            facts.append(f"{v} 공연장")
        if v := _text(venue, "opende"):
            facts.append(f"{v}년 개관")
        hall_id = _text(d, "mt13id")
        hall = next((h for h in venue.findall("mt13s/mt13") if _text(h, "mt13id") == hall_id), None) if hall_id else None
        if hall is not None and (v := _text(hall, "seatscale")).isdigit():
            facts.append(f"공연 홀({_text(hall, 'prfplcnm')}) 객석 {int(v):,}석")
        if (v := _text(venue, "seatscale")).isdigit():
            facts.append(f"시설 전체 객석 {int(v):,}석")
        amen = [name for name, tag in (("식당", "restaurant"), ("카페", "cafe"), ("편의점", "store"),
                                       ("주차장", "parkinglot")) if _yes(venue, tag)]
        if amen:
            facts.append(f"{'·'.join(amen)} 있음")
        if facts:
            lines.append(f"공연장 정보: {', '.join(facts)}")
    if story := _text(d, "sty"):
        lines.append(f"소개: {story}")
    url = next((u for r in relates if (u := clean(r.findtext("relateurl") or "")).startswith("http")), "")
    url = url or f"https://www.kopis.or.kr/por/db/pblprfr/pblprfrView.do?menuId=MNU_00020&mt20Id={row['mt20id']}"
    return Candidate(id=f"kopis:{row['mt20id']}", kind="event", source="KOPIS", lang="ko", title=title, tags=["kpop"],
                     summary=" / ".join(lines), url=url, start=start, end=end,
                     address=_text(venue, "adres"), image=_text(d, "poster") or row.get("poster", ""))


def collect_kpop(today: date, get=_get) -> tuple[list[Candidate], list[dict]]:
    """오늘 ~ EVENT_DAYS일 사이 K-pop 공연 후보와 판정 기록. 키가 없으면 ([], [])."""
    if not _key():
        return [], []
    rows = list_shows(today, today + timedelta(days=EVENT_DAYS), get)
    keep, record = screen(rows)
    venues: dict[str, ET.Element | None] = {}

    def one(row: dict) -> tuple[dict, ET.Element | None]:
        try:
            return row, get(f"pblprfr/{row['mt20id']}").find("db")
        except Exception:                    # 상세가 실패해도 목록 정보로 후보는 만든다
            return row, None

    def venue(mt10id: str) -> ET.Element | None:
        try:
            return get(f"prfplc/{mt10id}").find("db")
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        details = list(pool.map(one, keep))
        ids = sorted({_text(d, "mt10id") for _, d in details} - {""})
        venues = dict(zip(ids, pool.map(venue, ids)))
    artists = {r["mt20id"]: r.get("artist", "") for r in record}
    cands = [show_candidate(row, d, venues.get(_text(d, "mt10id")), artists.get(row["mt20id"], ""))
             for row, d in details]
    # 판정 기록에 상세·주소를 가져왔는지 남긴다 (못 가져오면 재료가 짧아 materials에서 빠진다)
    got = {row["mt20id"]: (d is not None, bool(c.address)) for (row, d), c in zip(details, cands)}
    for rec in record:
        if rec["mt20id"] in got:
            rec["detail"], rec["address"] = got[rec["mt20id"]]
    return cands, record
