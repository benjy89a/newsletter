"""한국관광공사 TourAPI(공공데이터포털) 수집기. DATA_GO_KR_KEY가 있을 때만 쓴다.

- 국문 GW: https://apis.data.go.kr/B551011/KorService2 (데이터 15101578)
  같은 키로 ChtService2(번체)·ChsService2(간체)·JpnService2(일문)도 쓸 수 있다(2026-12-18 확인).

2026-12-18 실제 응답으로 확인한 것
- searchFestival2: 목록에는 제목·기간·주소·이미지만 있고 소개글이 없다 → 행사마다 상세 두 개를 붙인다
    detailCommon2(overview 소개글, homepage) · detailIntro2(eventplace 행사 장소, playtime, usetimefestival 요금)
- 행사는 전국이 나온다(62건 중 서울 24). 지역은 거르지 않고 select가 '대중교통으로 갈 수 있는가'로 고른다
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import quote

import requests

from ..config import DATA_GO_KR_KEY, EVENT_DAYS, USER_AGENT
from ..schema import Candidate
from .rss import clean

BASE = {"ko": "https://apis.data.go.kr/B551011/KorService2",
        "zh-TW": "https://apis.data.go.kr/B551011/ChtService2"}
FESTIVAL_TYPE = {"ko": "15", "zh-TW": "85"}      # 축제·공연·행사
# 폴백 명소를 가져올 지역 (법정동 시도 코드). 기차·버스로 가기 편한 대도시부터
PAGE = 100


def _get(lang: str, op: str, **params) -> tuple[list[dict], int]:
    query = {"serviceKey": DATA_GO_KR_KEY, "MobileOS": "ETC", "MobileApp": "kr-tw-newsletter",
             "_type": "json", "numOfRows": PAGE, "pageNo": 1, **params}
    resp = requests.get(f"{BASE[lang]}/{op}", params=query, headers=USER_AGENT, timeout=20)
    resp.raise_for_status()
    body = resp.json()["response"]["body"]
    items = body.get("items") or {}          # 결과가 없으면 빈 문자열이 온다
    item = items.get("item", []) if isinstance(items, dict) else []
    return (item if isinstance(item, list) else [item]), int(body.get("totalCount") or 0)


def _get_all(lang: str, op: str, limit: int = 500, **params) -> list[dict]:
    """페이지를 넘기며 끝까지(최대 limit건) 가져온다."""
    rows, page = [], 1
    while len(rows) < limit:
        items, total = _get(lang, op, pageNo=page, **params)
        rows += items
        if not items or len(rows) >= total:
            break
        page += 1
    return rows[:limit]


def _first(lang: str, op: str, **params) -> dict:
    try:
        items, _ = _get(lang, op, numOfRows=1, **params)
        return items[0] if items else {}
    except Exception:                        # 상세가 실패해도 목록 정보로 후보는 만든다
        return {}


def _ymd(s: str) -> date | None:
    try:
        return datetime.strptime(s, "%Y%m%d").date()
    except (TypeError, ValueError):
        return None


def _search_url(title: str) -> str:
    return f"https://korean.visitkorea.or.kr/search/search_list.do?keyword={quote(title)}"


def homepage_url(raw: str) -> str:
    """homepage 칸은 '<a href="...">...</a>'나 맨 주소로 온다. 첫 http 주소를 꺼낸다."""
    m = re.search(r"https?://[^\s\"'<>]+", raw or "")
    return m.group(0).rstrip(".,)") if m else ""


def festival_candidate(it: dict, common: dict, intro: dict, lang: str) -> Candidate:
    """목록 한 건 + 상세 두 개 → 후보 한 건."""
    title = it.get("title", "")
    place = clean(intro.get("eventplace", ""))
    # 장소·시간·요금을 앞에 둔다. brief()가 요약을 자르므로 짧고 중요한 사실이 먼저 남게 한다
    lines = []
    for label, key in (("장소", "eventplace"), ("시간", "playtime"), ("요금", "usetimefestival")):
        if v := clean(intro.get(key, "")):
            lines.append(f"{label}: {v}")
    lines.append(clean(common.get("overview", "")))
    address = " ".join(x for x in (it.get("addr1", ""), it.get("addr2", "")) if x).strip()
    return Candidate(
        id=f"kto:{it.get('contentid')}", kind="event", source=f"TourAPI({lang})", lang=lang,
        title=title, summary=" / ".join(x for x in lines if x),
        url=homepage_url(common.get("homepage", "")) or _search_url(title),
        start=_ymd(it.get("eventstartdate")), end=_ymd(it.get("eventenddate")),
        address=address, station_hint=place if "역" in place else "",
        image=it.get("firstimage", "") or it.get("firstimage2", ""))


def collect_festivals(today: date, lang: str = "ko") -> list[Candidate]:
    """지금 진행 중이거나 EVENT_DAYS일 안에 시작하는 전국 축제·행사. 행사마다 소개·장소·시간을 붙인다."""
    if not DATA_GO_KR_KEY:
        return []
    last = today + timedelta(days=EVENT_DAYS)
    rows = []
    for it in _get_all(lang, "searchFestival2", eventStartDate=(today - timedelta(days=365)).strftime("%Y%m%d")):
        start, end = _ymd(it.get("eventstartdate")), _ymd(it.get("eventenddate"))
        if start and start <= last and (end or start) >= today:
            rows.append(it)

    def detail(it: dict) -> Candidate:
        cid = it.get("contentid")
        common = _first(lang, "detailCommon2", contentId=cid)
        intro = _first(lang, "detailIntro2", contentId=cid, contentTypeId=FESTIVAL_TYPE[lang])
        return festival_candidate(it, common, intro, lang)

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(detail, rows))


# ── K-pop: 행사에 표시 붙이기 + K-pop 명소 (글 레터가 K-pop과 그 밖의 재료를 반반 섞으려고 쓴다)
PLACE_TYPES = {"12", "14", "38"}                 # 관광지·문화시설·쇼핑. 행사(15)는 searchFestival2에서 온다


def tag_kpop(c: Candidate, rules) -> Candidate:
    """제목이 30팀 이름에 걸리거나(코드 규칙), 소개글에 30팀 이름이 있으면 kpop 표시. 30팀이 아니면 표시하지 않는다."""
    ok, _ = rules.verdict(c.title)
    if ok or rules.names_artist(c.summary):
        return c.model_copy(update={"tags": sorted({*c.tags, "kpop"})})
    return c


def collect_kpop_places(rules, lang: str = "ko") -> list[Candidate]:
    """키워드 검색(rules.place_keywords)으로 찾은 K-pop 명소. 제목에 검색어가 있는 것만, 소개글을 붙여서."""
    if not DATA_GO_KR_KEY:
        return []
    found: dict[str, dict] = {}
    for kw in rules.place_keywords:
        items, _ = _get(lang, "searchKeyword2", keyword=kw, numOfRows=50)
        for it in items:
            title = it.get("title", "")
            if it.get("contenttypeid") in PLACE_TYPES and kw.lower() in title.lower():
                found.setdefault(str(it.get("contentid")), it)

    def detail(it: dict) -> Candidate:
        common = _first(lang, "detailCommon2", contentId=it.get("contentid"))
        title = it.get("title", "")
        return Candidate(
            id=f"kto:{it.get('contentid')}", kind="spot", source=f"TourAPI({lang})", lang=lang, title=title,
            summary=clean(common.get("overview", "")), tags=["kpop"],
            url=homepage_url(common.get("homepage", "")) or _search_url(title),
            address=" ".join(x for x in (it.get("addr1", ""), it.get("addr2", "")) if x).strip(),
            image=it.get("firstimage", "") or it.get("firstimage2", ""))

    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(detail, found.values()))
