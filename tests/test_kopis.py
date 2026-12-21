"""KOPIS 수집기: 페이지 넘김, K-pop 고르기, 재료 만들기. 네트워크 없이 가짜 XML로 확인한다."""
import json
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import pytest

from newsletter.feature import city_of, is_material
from newsletter.sources import kopis

DATA = Path(__file__).parent / "data"


def _list_xml(n: int, start: int = 0) -> ET.Element:
    dbs = "".join(f"<db><mt20id>PF{start + i:06d}</mt20id><prfnm>공연 {start + i}</prfnm>"
                  f"<prfpdfrom>2027.01.02</prfpdfrom><prfpdto>2027.01.02</prfpdto>"
                  f"<fcltynm>홀</fcltynm><area>서울특별시</area></db>" for i in range(n))
    return ET.fromstring(f"<dbs>{dbs}</dbs>")


DETAIL = """<dbs><db><mt20id>PF309260</mt20id><prfnm>First Track #1. Redoor &amp; N.Flying [부산]</prfnm>
<prfpdfrom>2027.01.17</prfpdfrom><prfpdto>2027.01.17</prfpdto><fcltynm>벡스코 (BEXCO) (오디토리움)</fcltynm>
<prfcast>이상민, 최승현, 박세웅, 주상욱, 이승협, 차훈, 김재현 등</prfcast><prfruntime>2시간 40분</prfruntime>
<prfage>8세 이상</prfage><entrpsnmH>구공일공 컴퍼니</entrpsnmH><pcseguidance>R석 132,000원, S석 121,000원</pcseguidance>
<poster>http://www.kopis.or.kr/upload/p.jpg</poster><sty> </sty><visit>N</visit><festival>N</festival>
<mt10id>FC001345</mt10id><mt13id>FC001345-01</mt13id><dtguidance>일요일(13:30)</dtguidance>
<relates><relate><relatenm>NHN티켓링크</relatenm><relateurl>http://www.ticketlink.co.kr/product/67626</relateurl></relate></relates>
</db></dbs>"""
VENUE = """<dbs><db><fcltynm>벡스코</fcltynm><mt10id>FC001345</mt10id><fcltychartr>기타(공공)</fcltychartr>
<opende>2001</opende><seatscale>4002</seatscale><adres>부산광역시 해운대구 APEC로 55 (우동)</adres>
<restaurant>Y</restaurant><cafe>Y</cafe><store>N</store><parkinglot>Y</parkinglot>
<mt13s><mt13><prfplcnm>오디토리움</prfplcnm><mt13id>FC001345-01</mt13id><seatscale>4002</seatscale></mt13></mt13s></db></dbs>"""


def test_list_pages_until_short_page():
    calls = []

    def get(path, **p):
        calls.append(p["cpage"])
        return _list_xml(100, 0) if p["cpage"] == 1 else _list_xml(100, 100) if p["cpage"] == 2 else _list_xml(7, 200)

    rows = kopis.list_shows(date(2026, 12, 21), date(2027, 1, 18), get)
    assert calls == [1, 2, 3]
    assert len(rows) == 207 and len({r["mt20id"] for r in rows}) == 207


def test_list_splits_period_over_31_days():
    spans = []

    def get(path, **p):
        spans.append((p["stdate"], p["eddate"]))
        return _list_xml(0)

    kopis.list_shows(date(2026, 12, 21), date(2027, 2, 10), get)
    assert spans == [("20261221", "20270120"), ("20270121", "20270210")]


def test_rules_with_reasons_no_llm():
    rows = [{"mt20id": "a", "prfnm": "그루브재즈데이, Christmas Jazz", "fcltynm": "재즈클럽"},
            {"mt20id": "b", "prfnm": "Stray Kids World Tour", "fcltynm": "고척스카이돔"},
            {"mt20id": "c", "prfnm": "웬즈데이 프리뷰 쇼케이스 [춘천]", "fcltynm": "홀"},
            {"mt20id": "d", "prfnm": "MAMAMOO 쇼케이스", "fcltynm": "홀"}]
    keep, record = kopis.screen(rows)
    assert [r["mt20id"] for r in keep] == ["b", "d"]            # 쇼케이스는 30팀 이름이 있을 때만
    assert all(r["by"] == "code" and r["reason"] for r in record)
    assert record[2]["reason"] == "코드: '쇼케이스'이지만 30팀 이름 없음"
    assert record[0]["reason"] == "코드: 30팀 아님"


def test_name_matching_edges():
    r = kopis.KpopRules.load()
    assert r.verdict("GENUS LIVE IN SEOUL")[0] is False          # LIVE 안의 IVE
    assert r.verdict("I've got you")[0] is False                 # 대소문자까지 같아야 하는 IVE
    assert r.verdict("Hidden Treasure night")[0] is False        # TREASURE도 마찬가지
    assert r.verdict("김지수 콘서트")[0] is False                 # 이름 안의 '지수'
    assert r.verdict("더보이스 콘서트")[0] is False               # THE BOYZ(더보이즈)와 다른 말
    assert r.verdict("화사한 겨울밤 콘서트")[0] is False          # 화사(마마무) + 한 → 다른 말
    assert r.verdict("마마무의 크리스마스")[0] is True            # 조사는 허용
    assert r.verdict("TAEYEON CONCERT")[1].endswith("(제목의 'TAEYEON')")
    assert "30팀 이름 없음" in r.verdict("부산원먼스페스티벌: 모스힐")[1]   # 붙여 쓴 한글 페스티벌도 알아본다
    assert r.verdict("X-MAS SUDDENLY FESTA") == (False, "코드: 'festa'이지만 30팀 이름 없음")
    assert kopis.tour_key("FLY TO THE SKY TOUR: Ⅱ [수원]") == kopis.tour_key("FLY TO THE SKY TOUR: Ⅱ [부산 (앵콜) ]")


def test_artist_file_keeps_30_teams():
    data = json.loads(kopis.ARTISTS_FILE.read_text(encoding="utf-8"))
    names = [a["name"] for a in data["artists"]]
    assert len(names) == 30 and len(set(names)) == 30
    assert all(a["aliases"] for a in data["artists"])


def test_gold_set_code_rules_are_exact():
    """2026-12-21 목록 398건의 정답표로 잰다. 정밀도·재현율이 100%여야 한다."""
    rows = json.loads((DATA / "kopis_list_20261221.json").read_text(encoding="utf-8"))
    gold = json.loads((DATA / "kopis_gold_20261221.json").read_text(encoding="utf-8"))
    keep, record = kopis.screen(rows)
    got, truth = {r["mt20id"] for r in keep}, set(gold["kpop"])
    assert len(rows) == 398
    assert got == truth, (sorted(got - truth), sorted(truth - got))
    assert not set(gold["not_kpop_checked"]) & got


def test_show_candidate_builds_material_with_address():
    row = {"mt20id": "PF309260", "prfnm": "", "prfpdfrom": "2027.01.17", "prfpdto": "2027.01.17", "fcltynm": ""}
    c = kopis.show_candidate(row, ET.fromstring(DETAIL).find("db"), ET.fromstring(VENUE).find("db"))
    assert c.id == "kopis:PF309260" and c.kind == "event" and c.source == "KOPIS"
    assert c.start == c.end == date(2027, 1, 17)
    assert city_of(c.address) == "부산"
    assert c.url == "http://www.ticketlink.co.kr/product/67626"
    for fact in ("벡스코", "일요일(13:30)", "2시간 40분", "132,000원", "NHN티켓링크", "2001년 개관", "오디토리움) 객석 4,002석", "식당·카페·주차장"):
        assert fact in c.summary
    assert "소개:" not in c.summary and "기타" not in c.summary   # 빈 줄거리·뜻 없는 시설 구분은 넣지 않는다
    assert is_material(c)                               # 필수 칸(장소·일시·가격·예매·주소)이 다 있다
    assert not is_material(c.model_copy(update={"address": ""}))


def test_show_candidate_without_detail_still_works():
    row = {"mt20id": "PF1", "prfnm": "X", "prfpdfrom": "2027.01.02", "prfpdto": "2027.01.03", "fcltynm": "홀",
           "poster": "http://p"}
    c = kopis.show_candidate(row, None, None)
    assert c.title == "X" and c.address == "" and "mt20Id=PF1" in c.url and not is_material(c)
    assert "2027.01.02 ~ 2027.01.03" in c.summary


def test_collect_kpop_fetches_details_only_for_kept(monkeypatch):
    monkeypatch.setenv("KOPIS_KEY", "test")
    paths = []

    def get(path, **p):
        paths.append(path)
        if path == "pblprfr":
            return ET.fromstring("<dbs><db><mt20id>PF309260</mt20id><prfnm>Stray Kids LIVE</prfnm><prfpdfrom>2027.01.17"
                                 "</prfpdfrom><prfpdto>2027.01.17</prfpdto><fcltynm>벡스코</fcltynm></db>"
                                 "<db><mt20id>PF2</mt20id><prfnm>재즈 나이트</prfnm><prfpdfrom>2027.01.17</prfpdfrom>"
                                 "<prfpdto>2027.01.17</prfpdto><fcltynm>클럽</fcltynm></db></dbs>")
        return ET.fromstring(DETAIL if path.startswith("pblprfr/") else VENUE)

    cands, record = kopis.collect_kpop(date(2026, 12, 21), get)
    assert [c.id for c in cands] == ["kopis:PF309260"] and len(record) == 2
    assert sorted(p for p in paths if p != "pblprfr") == ["pblprfr/PF309260", "prfplc/FC001345"]


def test_no_key_means_no_calls(monkeypatch):
    monkeypatch.setenv("KOPIS_KEY", "")
    assert kopis.collect_kpop(date(2026, 12, 21), lambda *a, **k: pytest.fail("called")) == ([], [])


class _Resp:
    def __init__(self, code, body=b"<dbs/>"):
        self.status_code, self.content, self.ok = code, body, code == 200


def test_get_retries_blocked_then_succeeds(monkeypatch):
    monkeypatch.setattr(kopis.time, "sleep", lambda s: None)
    codes = iter([400, 200])
    monkeypatch.setattr(kopis.requests, "get", lambda *a, **k: _Resp(next(codes)))
    assert kopis._get("prfplc/FC1").tag == "dbs"


def test_error_never_contains_key(monkeypatch):
    monkeypatch.setenv("KOPIS_KEY", "SECRETKEY123")
    monkeypatch.setattr(kopis.time, "sleep", lambda s: None)
    monkeypatch.setattr(kopis.requests, "get", lambda *a, **k: _Resp(400))
    with pytest.raises(kopis.KopisError) as info:
        kopis._get("prfplc/FC1")
    assert "SECRETKEY123" not in str(info.value) and "400" in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_record_marks_missing_detail(monkeypatch):
    monkeypatch.setenv("KOPIS_KEY", "test")

    def get(path, **p):
        if path == "pblprfr":
            return ET.fromstring("<dbs><db><mt20id>PF1</mt20id><prfnm>Stray Kids LIVE</prfnm><prfpdfrom>2027.01.17"
                                 "</prfpdfrom><prfpdto>2027.01.17</prfpdto><fcltynm>홀</fcltynm></db></dbs>")
        raise kopis.KopisError("blocked")

    cands, record = kopis.collect_kpop(date(2026, 12, 21), get)
    assert len(cands) == 1 and record[0]["detail"] is False and record[0]["address"] is False


def test_kopis_candidates_are_tagged_kpop():
    c = kopis.show_candidate({"mt20id": "PF1", "prfnm": "X", "prfpdfrom": "", "prfpdto": "", "fcltynm": ""}, None, None)
    assert c.tags == ["kpop"] and c.brief().startswith("[K-pop] ")


def test_tourapi_festival_tagging():
    from newsletter.schema import Candidate
    from newsletter.sources import kto
    rules = kopis.KpopRules.load()

    def fest(title, summary="빛 축제예요."):
        return Candidate(id="kto:1", kind="event", source="TourAPI(ko)", lang="ko", title=title, summary=summary,
                         url="https://e.com")

    assert kto.tag_kpop(fest("COSMOS BIGBANG 20TH ANNIVERSARY MEDIA EXHIBITION"), rules).tags == ["kpop"]
    assert kto.tag_kpop(fest("2026 GHOST(경기 한류 OST) 페스티벌"), rules).tags == []      # 30팀이 아니면 K-pop 아님
    assert kto.tag_kpop(fest("겨울 축제", "축하 공연에 마마무가 나와요."), rules).tags == ["kpop"]
    assert kto.tag_kpop(fest("광복로 겨울빛 트리축제"), rules).tags == []
    assert kto.tag_kpop(fest("빛 축제", "화사한 조명과 정국을 다룬 전시예요."), rules).tags == []   # 멤버 이름은 소개글에서 안 봄


def test_kpop_places_keep_only_keyword_titles(monkeypatch):
    from newsletter.sources import kto
    monkeypatch.setattr(kto, "DATA_GO_KR_KEY", "test")
    search = {"케이팝": [{"contentid": "1", "contenttypeid": "12", "title": "광주 충장로 케이팝 스타의 거리",
                         "addr1": "전남광주통합특별시 동구 충장로 94"},
                        {"contentid": "9", "contenttypeid": "15", "title": "케이팝 행사"}],      # 행사는 다른 길로 온다
              "아이돌": [{"contentid": "2", "contenttypeid": "38", "title": "아이돌스토어 홍대점", "addr1": "서울특별시 마포구"},
                       {"contentid": "1", "contenttypeid": "12", "title": "광주 충장로 케이팝 스타의 거리"}]}

    def get(lang, op, keyword="", **p):
        return search.get(keyword, []), len(search.get(keyword, []))

    monkeypatch.setattr(kto, "_get", get)
    monkeypatch.setattr(kto, "_first", lambda lang, op, **p: {"overview": f"소개 {p['contentId']}"})
    rules = kopis.KpopRules({"artists": [], "kpop_words": [], "festival_words": [], "showcase_words": [],
                             "place_keywords": ["케이팝", "아이돌", "팝"]})
    places = kto.collect_kpop_places(rules)
    assert sorted(c.id for c in places) == ["kto:1", "kto:2"]            # 중복·행사 빠짐
    assert all(c.tags == ["kpop"] and c.kind == "spot" for c in places)
    assert city_of(next(c for c in places if c.id == "kto:1").address) == "광주"


def test_stage_name_replaces_real_names():
    r = kopis.KpopRules.load()
    assert r.artist("KAI B-day PARTY: 곰일파티 2") == "KAI (EXO)"
    assert r.artist("EXO-KASE Fancon Tour") == "EXO"
    assert r.artist("마마무 WORLD TOUR") == "MAMAMOO"
    assert r.artist("THE Dreamers K-POP STORY CONCERT") == ""
    row = {"mt20id": "PF309260", "prfnm": "", "prfpdfrom": "", "prfpdto": "", "fcltynm": ""}
    c = kopis.show_candidate(row, ET.fromstring(DETAIL).find("db"), ET.fromstring(VENUE).find("db"), "KAI (EXO)")
    assert "아티스트: KAI (EXO)" in c.summary and "출연:" not in c.summary and "이상민" not in c.summary
    c = kopis.show_candidate(row, ET.fromstring(DETAIL).find("db"), None)
    assert "출연: 이상민" in c.summary                     # 30팀 이름이 없으면 출연 칸 그대로


def test_collect_passes_stage_name(monkeypatch):
    monkeypatch.setenv("KOPIS_KEY", "test")

    def get(path, **p):
        if path == "pblprfr":
            return ET.fromstring("<dbs><db><mt20id>PF1</mt20id><prfnm>KAI B-day PARTY</prfnm><prfpdfrom>2027.01.17"
                                 "</prfpdfrom><prfpdto>2027.01.17</prfpdto><fcltynm>홀</fcltynm></db></dbs>")
        return ET.fromstring(DETAIL if path.startswith("pblprfr/") else VENUE)

    cands, record = kopis.collect_kpop(date(2026, 12, 21), get)
    assert record[0]["artist"] == "KAI (EXO)" and "아티스트: KAI (EXO)" in cands[0].summary
