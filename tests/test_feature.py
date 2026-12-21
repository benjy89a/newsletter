"""글 형식 레터: 재료 고르기(코드)와 글 초안. 네트워크·LLM 없이 그래프를 돈다."""
import json
from datetime import date, datetime

import pytest

from newsletter import feature
from newsletter.config import KST
from newsletter.feature import (MIN_CHARS, FeatureDeps, FeatureDraft, FeatureVerdict, SectionCheck, SectionDraft,
                                SectionsRewrite, choose_materials, city_of, make_feature_graph, run_feature)
from newsletter.schema import Candidate, Phrase

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=KST)
ADDR = ["서울특별시 중구 을지로 281", "부산광역시 동래구 온천천로 151", "대구광역시 수성구 무학로 1",
        "강원특별자치도 강릉시 경포로 1", "서울특별시 종로구 세종대로 1", "서울특별시 강남구 테헤란로 1"]


def event(i, chars=MIN_CHARS + 50, start=date(2026, 12, 1), end=date(2027, 1, 31)):
    return Candidate(id=f"e:{i}", kind="event", source="TourAPI(ko)", lang="ko", title=f"행사{i}",
                     summary=f"드론 {300 + i}대가 하늘을 수놓아요. " + "가" * chars, url=f"https://example.com/e/{i}",
                     start=start, end=end, address=ADDR[i % len(ADDR)], image=f"https://img.example.com/{i}.jpg")


PHRASE = Phrase(korean="불꽃놀이 몇 시에 해요?", romanization="Bulkkonnori myeot si-e haeyo?",
                meaning="불꽃놀이가 언제 시작하는지 묻는 말", usage="축제장에서 물어볼 때 써요.")


def draft(n=4, paras=None, intro=None):
    """재료 e0, e1, e2… 순서로 쓴 초안. 숫자는 각 재료 원문에 있는 것만 쓴다."""
    secs = [SectionDraft(emoji="✨", heading=f"소제목{i}",
                         paragraphs=paras or [f"==드론 {300 + i}대==가 떠올라요. " + "밤" * 150,
                                              "==밤하늘==이 환해져요. " + "빛" * 150],
                         for_you="저녁에 가면 불빛을 제대로 볼 수 있어요.")
            for i in range(n)]
    return FeatureDraft(title="빛 여행 ✨", subtitle="겨울밤 어디로 갈까요", intro=intro or ["어디로 갈까요?", "세 곳을 가요."],
                        sections=secs, outro="즐거운 여행 되세요.", phrase=PHRASE)


def article(i):
    return Candidate(id=f"a:{i}", kind="article", source="연합뉴스 문화", lang="ko", title=f"기사{i}",
                     summary="짧은 요약", url=f"https://example.com/a/{i}")


class Script:
    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, system, user, schema):
        self.seen.append(user)
        return self.answers.pop(0)


@pytest.fixture(autouse=True)
def tmp_output(tmp_path, monkeypatch):
    monkeypatch.setattr(feature, "OUTPUT_DIR", tmp_path)


def items_default():
    # e0 서울, e1 부산, e2 대구, e3 강릉, e4 서울, e5 서울, e6 화천처럼 먼 날짜
    return [event(0), event(1), event(2), event(3), event(4), event(5),
            event(6, start=date(2027, 2, 1), end=date(2027, 2, 28)), article(7)]


class Judge:
    """가짜 판정 모델: [소제목 N] 덩어리에 bad 낱말이 있으면 탈락. skip에 든 번호는 답하지 않는다."""
    def __init__(self, bad=("유네스코",), skip=()):
        self.bad, self.skip, self.seen = bad, skip, []

    def __call__(self, system, user, schema):
        assert schema is FeatureVerdict
        self.seen.append(user)
        out = []
        for block in user.split("[소제목 ")[1:]:
            i = int(block.split("]", 1)[0])
            hits = [w for w in self.bad if w in block.split("[판정할 글]", 1)[1]]
            if i not in self.skip:
                out.append(SectionCheck(index=i, ok=not hits, problems=[f"'{w}' 근거 없음" for w in hits]))
        return FeatureVerdict(sections=out)


def deps(write_llm=None, items=None, judge=None):
    items = items if items is not None else items_default()
    write_llm = write_llm or (lambda system, user, schema: draft())
    return FeatureDeps(collect=lambda now: (items, []), write_llm=write_llm, judge_llm=judge or Judge(),
                       read_cache=False, write_cache=False)


def kpop(c: Candidate, **kw) -> Candidate:
    return c.model_copy(update={"tags": ["kpop"], **kw})


def test_node_names():
    nodes = [n for n in make_feature_graph(deps()).get_graph().nodes if not n.startswith("__")]
    assert nodes == ["collect", "materials", "choose", "write", "judge", "rewrite", "save"]


def test_city_of():
    assert city_of("부산광역시 동래구 온천천로 151") == "부산"
    assert city_of("서울특별시 중구 을지로 281") == "서울"
    assert city_of("세종특별자치시 한누리대로 1") == "세종"
    assert city_of("강원특별자치도 강릉시 경포로 1") == "강릉"
    assert city_of("경기도 양평군 곱다니길 5") == "양평"
    assert city_of("") == ""
    assert city_of("전남광주통합특별시 동구 문화전당로 38 (광산동)") == "광주"
    assert city_of("전남광주통합특별시 순천시 중앙로 1") == "순천"


def test_short_articles_are_not_materials():
    write = Script([draft()])
    result = run_feature(NOW, deps(write))
    assert "a:7" not in [c.id for c in result["materials"]]
    assert "기사7" not in write.seen[0]


# ── 재료 고르기 (코드)
def test_choose_two_kpop_two_other_soonest_first_new_cities():
    today = date(2026, 12, 18)
    mats = [kpop(event(0), start=date(2027, 1, 5), end=date(2027, 1, 5)),          # 서울, 늦게 시작
            kpop(event(1), start=date(2026, 12, 25), end=date(2026, 12, 25)),      # 부산, 곧 시작
            kpop(event(4), start=date(2026, 12, 20), end=date(2026, 12, 20)),      # 서울, 가장 먼저
            event(2), event(3), event(5),                                          # 대구·강릉·서울 (진행 중)
            event(6, start=date(2027, 2, 1), end=date(2027, 2, 28))]               # 4주 뒤
    sections, rec = choose_materials(mats, today)
    ids = [s.candidate.id for s in sections]
    assert sorted(ids) == ["e:1", "e:2", "e:3", "e:4"]          # K-pop: 서울(e4)·부산(e1), 그 밖: 대구·강릉
    assert ids[-2:] == ["e:4", "e:1"]                            # 진행 중인 것 먼저, 그다음 곧 시작하는 순
    why = {r["id"]: r["reason"] for r in rec}
    assert why["e:6"] == "4주 안에 갈 수 없음"
    assert "K-pop 몫이 다 참" in why["e:0"] and "그 밖 몫이 다 참" in why["e:5"]
    assert all(r["reason"] for r in rec)


def test_choose_same_tour_once_and_fill_from_other_side():
    today = date(2026, 12, 18)
    mats = [kpop(event(0), title="FLY TOUR [서울]"), kpop(event(1), title="FLY TOUR [부산]"),
            event(2), event(3), event(4)]
    sections, rec = choose_materials(mats, today)
    assert sum("kpop" in s.candidate.tags for s in sections) == 1 and len(sections) == 4
    left = [r for r in rec if r["kpop"] and not r["chosen"]]
    assert len(left) == 1 and left[0]["reason"] == "같은 투어를 이미 고름"
    assert any("모자란 몫 채움" in s.reason for s in sections)


def test_too_few_materials_skips_llm():
    write = Script([])
    result = run_feature(NOW, deps(write, items=[event(0), event(1), article(2)]))
    assert result["lineup"] is None and write.seen == [] and "letter" not in result
    md = open(next(p for p in result["outputs"] if p.endswith("picks.md")), encoding="utf-8").read()
    assert "재료가 모자람" in md


# ── 글 초안
def test_write_attaches_facts_by_code_and_renders():
    write = Script([draft()])
    result = run_feature(NOW, deps(write))
    lt = result["letter"]
    assert result["draft_issues"] == []
    assert "드론 301대" in write.seen[0] and "[소제목 4]" in write.seen[0] and "[주제]" not in write.seen[0]
    assert [s.source_url for s in lt.sections] == [f"https://example.com/e/{i}" for i in range(4)]
    assert lt.sections[1].image_url == "https://img.example.com/1.jpg" and lt.sections[1].place == "행사1"
    assert lt.sections[0].period == "2026.12.01 ~ 2027.01.31"
    html = open(next(p for p in result["outputs"] if p.endswith("index.html")), encoding="utf-8").read()
    assert html.index("소제목0") < html.index("소제목2") < html.index("오늘의 한국어 한마디") < html.index("출처")
    assert 'background-color:#fff2b1' in html and "https://img.example.com/2.jpg" in html
    assert "==" not in html
    assert "map.naver.com" not in html and "네이버 지도" not in html and "원문 보기" in html
    assert 'href="https://example.com/e/0" target="_blank" rel="noopener"' in html   # 원문은 새 탭으로
    saved = json.loads(open(next(p for p in result["outputs"] if p.endswith("picks.json")), encoding="utf-8").read())
    assert [c["node"] for c in saved["llm_calls"]] == ["write", "judge"]      # 모두 통과하면 글쓰기 1 + 판정 1
    md = open(next(p for p in result["outputs"] if p.endswith("picks.md")), encoding="utf-8").read()
    assert "## 재료마다 고름·탈락" in md and "4주 안에 갈 수 없음" in md


def test_draft_issues_left_after_max_rounds_are_recorded():
    bad_paras = ["드론 999대가 떠요. 서면역 근처예요.", "멋진 밤이었습니다."]          # 근거 없는 숫자·역, 형광펜 없음, 합니다체
    d = draft(n=2, paras=bad_paras, intro=["겨울이 왔어요.", "5곳을 가요."])
    write = Script([d, d])                                                        # 두 번 모두 같은 초안
    result = run_feature(NOW, deps(write))
    assert result["write_rounds"] == 2 and "[코드 검사가 찾은 문제" in write.seen[1] and "[앞서 쓴 초안]" in write.seen[1]
    found = " | ".join(result["draft_issues"])
    assert "소제목 2개 ≠ 재료 4개" in found
    assert "질문이 없음" in found
    assert "없는 숫자 ['999']" in found
    assert "서면역" in found
    assert "본문" in found and "필요: 300자 이상" in found
    assert "형광펜" in found
    assert "습니다." in found
    assert "제목·도입·마무리: 재료 원문에 없는 숫자 ['5']" in found
    assert len(result["letter"].sections) == 2                                     # 남은 문제는 기록만 한다
    assert "최소 3" in result["blocked"]                                           # 소제목이 3개보다 적으면 발행 안 함
    md = open(next(p for p in result["outputs"] if p.endswith("picks.md")), encoding="utf-8").read()
    assert "## 글 초안 코드 검사" in md and "999" in md


def test_reuse_picks_starts_at_write_with_same_materials():
    first = run_feature(NOW, deps())
    write = Script([draft()])
    again = run_feature(NOW, deps(write, items=[]), reuse_picks=True)
    assert [s.place for s in again["letter"].sections] == [s.place for s in first["letter"].sections]
    assert not any(line.startswith(("①", "②", "③")) for line in again["log"])
    assert again["choices"] == first["choices"]


def test_rewrite_fixes_short_draft():
    short = draft(paras=["==짧아요.==", "==짧아요.=="])
    write = Script([short, draft()])
    result = run_feature(NOW, deps(write))
    assert "필요: 300자 이상" in write.seen[1]
    assert result["draft_issues"] == [] and result["write_rounds"] == 2


# ── 검수 (다른 모델이 판정, 탈락은 한 번 다시 쓰고 그래도 떨어지면 버림)
def clean(i):
    return SectionDraft(emoji="✨", heading=f"다시 쓴 소제목{i}",
                        paragraphs=[f"==드론 {300 + i}대==가 떠올라요. " + "밤" * 150, "==밤하늘==이 환해져요. " + "빛" * 150],
                        for_you="저녁에 가면 좋아요.")


def md_of(result):
    return open(next(p for p in result["outputs"] if p.endswith("picks.md")), encoding="utf-8").read()


def test_injected_error_is_caught_and_rewritten():
    write = Script([draft(), SectionsRewrite(sections=[clean(0)])])
    judge = Judge()
    result = run_feature(NOW, deps(write, judge=judge), inject=True)
    assert "유네스코" in judge.seen[0] and "[재료 원문]" in judge.seen[0]
    assert "[소제목 0]" in judge.seen[1] and "[소제목 1]" not in judge.seen[1]        # 2회차는 다시 쓴 것만
    assert "유네스코" in write.seen[1] and "[검수가 찾은 근거 없는 구절" in write.seen[1]
    inj = result["injected"]
    assert inj["caught"] and inj["fate"] == "다시 써서 통과"
    lt = result["letter"]
    assert len(lt.sections) == 4 and lt.sections[0].heading == "다시 쓴 소제목0"
    assert "유네스코" not in json.dumps(lt.model_dump(), ensure_ascii=False) and not result["blocked"]
    assert [c["node"] for c in result["llm_calls"]] == ["write", "judge", "rewrite", "judge"]
    md = md_of(result)
    assert "## 검수 판정" in md and "| 1 | 0. 행사0 | 탈락 |" in md and "| 2 | 0. 행사0 | 통과 |" in md
    assert "걸림 · 다시 써서 통과" in md and "LLM 호출 4회" in result["log"][-1]


def test_section_failing_twice_is_dropped():
    bad = SectionDraft(emoji="✨", heading="또 틀림", paragraphs=["==유네스코== 선정이에요. " + "밤" * 150, "==빛==" + "빛" * 150],
                       for_you="저녁에 가면 좋아요.")
    write = Script([draft(), SectionsRewrite(sections=[bad])])
    result = run_feature(NOW, deps(write), inject=True)
    assert result["injected"]["fate"] == "버림"
    assert [x["place"] for x in result["dropped"]] == ["행사0"]
    assert [s.place for s in result["letter"].sections] == ["행사1", "행사2", "행사3"] and not result["blocked"]
    assert "버림: 행사0" in md_of(result)


def test_too_few_sections_after_judge_blocks_issue():
    d = draft()
    for i in (0, 1):
        d.sections[i].paragraphs[0] += " 유네스코"
    write = Script([d, SectionsRewrite(sections=[d.sections[0], d.sections[1]])])
    result = run_feature(NOW, deps(write))
    assert len(result["letter"].sections) == 2 and "최소 3" in result["blocked"]
    assert "발행: 안 함" in md_of(result)


def test_missing_verdict_counts_as_fail():
    write = Script([draft(), SectionsRewrite(sections=[clean(2)])])
    judge = Judge(skip=(2,))                       # 2번을 답하지 않음 → 다시 쓰고 2회차도 답하지 않음 → 버림
    result = run_feature(NOW, deps(write, judge=judge))
    assert result["verdicts"][2]["problems"][0].startswith("판정 누락")
    assert [x["section"] for x in result["dropped"]] == [2]


# ── 여행자에게 한 줄 (독자에게 어떤 의미인지)
def test_for_you_is_rendered_and_judged():
    write = Script([draft()])
    judge = Judge()
    result = run_feature(NOW, deps(write, judge=judge))
    assert '"for_you": "저녁에 가면 불빛을 제대로 볼 수 있어요."' in judge.seen[0]       # 판정 모델도 이 칸을 본다
    html = open(next(p for p in result["outputs"] if p.endswith("index.html")), encoding="utf-8").read()
    assert html.count("✈️ 여행자에게") == 4 and html.index("✈️ 여행자에게") < html.index("원문 보기")


def test_empty_or_unsupported_for_you_is_caught():
    d = draft()
    d.sections[0].for_you = ""
    d.sections[1].for_you = "유네스코가 뽑은 곳이라 꼭 가 보세요."
    write = Script([d, d, SectionsRewrite(sections=[draft().sections[1]])])
    result = run_feature(NOW, deps(write))
    assert "'여행자에게' 한 줄(for_you)이 비어 있음" in write.seen[1]                    # 코드 검사 → 다시 쓰기
    assert any(v["section"] == 1 and not v["ok"] for v in result["verdicts"])           # 근거 없는 사실 → 판정 탈락
    assert result["letter"].sections[1].for_you == "저녁에 가면 불빛을 제대로 볼 수 있어요."


# ── 형식만의 문제는 기록만 (다시 쓰기를 부르지 않는다)
def test_highlight_only_issue_does_not_trigger_rewrite():
    d = draft()
    for sec in d.sections:
        sec.paragraphs[1] = sec.paragraphs[1].replace("==", "")          # 형광펜만 빠진 초안
    write = Script([d])
    result = run_feature(NOW, deps(write))
    assert result["write_rounds"] == 1 and len(write.seen) == 1
    assert result["draft_issues"] and all("형광펜" in x for x in result["draft_issues"])   # 기록은 남는다
    assert any("(기록만)" in x for x in result["log"])


def test_rewrite_prompt_lists_only_issues_to_fix():
    d = draft()
    d.sections[0].paragraphs = ["드론 999대가 떠요. " + "밤" * 160, "빛" * 160]   # 근거 없는 숫자 + 형광펜 없음
    write = Script([d, draft()])
    run_feature(NOW, deps(write))
    assert "999" in write.seen[1] and "형광펜" not in write.seen[1].split("[코드 검사가 찾은 문제")[1]


# ── 시각 표기: 원문 20:00 ↔ 글 '오후 8시'는 같은 숫자로 본다
def test_clock_formats_are_not_unsupported_numbers():
    from newsletter.feature import Lineup, Section, draft_issues
    c = event(0).model_copy(update={"summary": "공연은 20:00, 마지막 회차는 오후 9시에 시작해요. " + "가" * 300})
    th = Lineup(sections=[Section(candidate=c)])
    d = draft(n=1)
    d.sections[0].paragraphs[0] = "==공연==은 오후 8시와 21시에 시작해요. " + "밤" * 150
    assert not any("없는 숫자" in x for x in draft_issues(d, th))
    d.sections[0].paragraphs[0] = "==공연==은 오후 7시에 시작해요. " + "밤" * 150         # 원문에 없는 시각은 그대로 잡는다
    assert any("없는 숫자 ['7']" in x for x in draft_issues(d, th))
