"""글 형식 레터 파이프라인 (LangGraph).

한 호 = 가 볼 곳 4건(K-pop 2 + 그 밖 2)을 소제목으로 하나씩 소개하는 글. 재료끼리 한 주제로 엮지 않는다.
(2026-12-21까지는 LLM이 주제 3개를 제안하고 다른 모델이 점수로 고르는 theme·pick 단계가 있었다.
 짧은 재료를 억지로 잇게 되고 LLM 호출이 많아 뺐다. 코드는 data/backup/feature_theme_20261221.py)

START ─┬─▶ collect ─▶ materials ─▶ choose ─┬─(재료 3건 이상)─▶ write ─┬─▶ judge ─┬─(모두 통과·2회차)─▶ save
       │                                   └─(모자람)──────────────▶ save   │         └─(탈락, 1회차)─▶ rewrite ─▶ judge
       │                                                    └─▶ write (코드 검사 문제, 최대 2회)
       └─(고른 재료를 넘겨받음: --reuse-picks)─────────────────▶ write

- materials: 글의 재료가 될 만큼 원문이 긴 후보만 남긴다(MIN_CHARS). RSS 기사 요약(~80자)은 여기서 빠진다.
  KOPIS 공연은 길이 대신 필수 칸(장소·일시·가격·예매처·주소)이 다 있는지 본다(KOPIS_FIELDS).
- choose: LLM 없이 코드가 고른다(choose_materials). K-pop 재료 2 + 그 밖 2.
  4주 안에 갈 수 있는 것만, 곧 시작하는 행사부터(상설 명소는 뒤), 같은 투어는 하나만, 도시가 겹치지 않게 먼저 고른다.
  한쪽이 모자라면 다른 쪽으로 채운다. 재료마다 고름/탈락과 이유를 기록한다.
- write: 쓰는 모델(report 역할)이 재료 원문만 보고 글 한 편(FeatureDraft)을 쓴다. 재료 하나 = 소제목 하나.
  소제목끼리 잇는 문장·공통 주제는 쓰지 않는다. 사진·원문 링크·장소·기간은 코드가 재료에서 붙인다(FeatureLetter).
  소제목마다 '여행자에게' 한 줄(for_you)을 함께 쓴다: 이 곳이 독자의 여행 일정에 어떤 의미인지(같은 호출, LLM 추가 없음).
  코드 검사(draft_issues): 소제목 수, 첫 질문, 문단 수, 분량, 형광펜, 여행자에게 한 줄, 근거 없는 숫자·역, 말투, 한마디.
  형식만의 문제(형광펜, COSMETIC)는 기록만 하고 다시 쓰기를 부르지 않는다. 글 전체를 다시 써도 잘 고쳐지지 않아 호출만 늘었다.
  문제가 남으면 앞선 초안과 문제 목록을 주고 다시 쓰게 한다(최대 2회). 그래도 남은 문제는 기록으로 남긴다.
- judge: 쓴 모델과 다른 모델(judge 역할)이 소제목마다 재료 원문과 대조해 통과/탈락을 한 번에 판정한다. 고치지 않는다.
  탈락한 소제목은 rewrite가 문제 구절을 알려 주고 그 소제목만 다시 쓴다(1번). 다시 판정해도 떨어지면 버린다.
  남은 소제목이 MIN_SECTIONS보다 적으면 blocked(이번 호는 발행하지 않음)로 표시한다.
  inject_error면 1회차 판정 전에 소제목 하나에 일부러 틀린 문장을 넣고, 걸러졌는지 기록한다(검수 실험).
- save: output/날짜/feature/index.html(글), draft.json, picks.json, picks.md(실행 기록, 고른 이유·탈락 이유, 재료 원문, 초안 검사, 검수 판정)
LLM 호출: write 1~2회 + judge 1회 (탈락이 있으면 rewrite 1 + judge 1회 더). 최대 5회.
"""
from __future__ import annotations

import json
import operator
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Annotated, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from . import prompts
from .checks import _evidence, unsupported_stations
from .config import CACHE_DIR, KST, OUTPUT_DIR
from .deps import LLMCall, dedupe, default_collect, default_llm
from .schema import Candidate, Phrase
from .sources.kopis import tour_key
from .zh import has_hangul

MIN_CHARS = 250        # 재료로 쓸 원문 최소 길이. 소제목 하나(문단 2~3개)를 쓸 만한 양
MIN_SECTIONS = 3       # 이보다 적게 고르면 글을 쓰지 않는다
PICK_KPOP, PICK_OTHER = 2, 2
MAX_ROUNDS = 2
SECTION_CHARS = 300    # 소제목 하나의 본문 최소 길이 (문단 3개 × 3~4문장이면 넘는다)
FOR_YOU_MAX = 90       # '여행자에게' 한 줄 최대 길이 (권장 60자 안팎)
VISIT_DAYS = 28        # 재료는 오늘부터 4주 안에 갈 수 있어야 한다


# ── LLM이 답할 모양
class SectionDraft(BaseModel):
    emoji: str = Field(description="소제목 앞에 붙일 이모지 하나")
    heading: str = Field(description="소제목")
    paragraphs: list[str] = Field(description="문단 2~3개")
    for_you: str = Field(default="", description="여행자에게: 이 곳이 독자의 여행 일정에 어떤 의미인지 한 줄"
                                                 "(60자 안팎, ~요체). 재료 원문의 사실만 근거로")


class FeatureDraft(BaseModel):
    title: str = Field(description="레터 제목")
    subtitle: str = Field(description="제목 아래 한 줄")
    intro: list[str] = Field(description="문단 1개. 질문으로 시작")
    sections: list[SectionDraft] = Field(description="재료 순서대로 재료마다 하나")
    outro: str = Field(description="마무리 문단 하나")
    phrase: Phrase


class SectionCheck(BaseModel):
    index: int = Field(description="[소제목 N]의 N")
    ok: bool = Field(description="소제목 글이 재료 원문에 뒷받침되면 true")
    problems: list[str] = Field(description="근거가 없는 구절을 그대로 인용하고 이유를 짧게. 없으면 빈 목록")


class FeatureVerdict(BaseModel):
    """교안의 검수처럼 고치지 않고 판정만 한다. 소제목마다 하나."""
    sections: list[SectionCheck]


class SectionsRewrite(BaseModel):
    sections: list[SectionDraft] = Field(description="받은 소제목 순서대로, 다시 쓴 소제목")


# ── 결과 모양
class Section(BaseModel):
    candidate: Candidate
    reason: str = ""                  # 코드가 고른 이유


class Lineup(BaseModel):
    """이번 호에 실을 재료(코드가 고름). 재료 하나 = 소제목 하나."""
    sections: list[Section]

    @property
    def source_chars(self) -> int:
        return sum(len(s.candidate.summary) for s in self.sections)


class LetterSection(SectionDraft):
    """소제목 하나 + 코드가 재료에서 붙인 사실 칸."""
    place: str
    address: str
    period: str
    source_url: str
    image_url: str


class FeatureLetter(BaseModel):
    title: str
    subtitle: str
    intro: list[str]
    sections: list[LetterSection]
    outro: str
    phrase: Phrase


# ── 의존성
@dataclass
class FeatureDeps:
    collect: Callable = default_collect
    write_llm: LLMCall = field(default_factory=lambda: default_llm("report"))
    judge_llm: LLMCall = field(default_factory=lambda: default_llm("judge"))
    read_cache: bool = True
    write_cache: bool = True


class FeatureState(TypedDict, total=False):
    now: datetime
    candidates: list[Candidate]
    materials: list[Candidate]
    lineup: Lineup | None
    choices: list[dict]                 # 재료마다 고름/탈락과 이유
    draft: FeatureDraft                 # 모델이 쓴 초안 그대로 (다시 쓸 때 보여 준다)
    letter: FeatureLetter | None        # 글 초안 (사진·링크·장소·기간은 코드가 붙임)
    draft_issues: list[str]             # 마지막 초안의 코드 검사 결과
    write_rounds: int
    inject_error: bool                  # 검수 실험: 1회차 판정 전에 틀린 문장을 넣는다
    injected: dict                      # 넣은 틀린 문장 {section, place, text}
    judge_rounds: int
    to_judge: list[int]                 # 이번 회차에 판정할 소제목 번호 (draft.sections 기준)
    failed: dict                        # 탈락한 소제목 번호 → 문제 목록 (rewrite가 고칠 것)
    verdicts: Annotated[list[dict], operator.add]   # 회차·소제목마다 판정 기록
    dropped: list[dict]                 # 버린 소제목
    blocked: str                        # 발행하지 않는 이유 (없으면 빈 문자열)
    llm_calls: Annotated[list[dict], operator.add]
    outputs: list[str]
    log: Annotated[list[str], operator.add]


# ── 도우미
# KOPIS 공연은 소개글이 없어 글자 수가 출연진·주최 칸 길이에 따라 달라진다 → 길이 대신 필수 칸이 다 있는지 본다.
# 출연은 필수가 아니다: 대형 그룹 콘서트(Stray Kids, THE BOYZ)는 출연 칸이 비어 있고 제목이 곧 출연자다
KOPIS_FIELDS = ("장소:", "일시:", "가격:", "예매:")


def is_material(c: Candidate) -> bool:
    if c.source == "KOPIS":
        return bool(c.address) and all(f in c.summary for f in KOPIS_FIELDS)
    return len(c.summary) >= MIN_CHARS


def _material_listing(items: list[Candidate]) -> str:
    return "\n\n".join(f"#{i}\n{c.brief(MIN_CHARS * 2)}" for i, c in enumerate(items))


def is_kpop(c: Candidate) -> bool:
    return "kpop" in c.tags


def city_of(address: str) -> str:
    """주소에서 도시 이름. '부산광역시 동래구…' → 부산, '강원특별자치도 강릉시…' → 강릉, '경기도 양평군…' → 양평.

    광주·전남이 합쳐진 '전남광주통합특별시'는 둘째 단어가 '○○시/군'이면 그 이름(순천), 구면 광주로 본다.
    """
    tokens = address.split()
    if not tokens:
        return ""
    if tokens[0].startswith("전남광주"):
        if len(tokens) > 1 and re.search(r"[시군]$", tokens[1]):
            return tokens[1][:-1]
        return "광주"
    first = re.sub(r"(특별자치시|특별시|광역시)$", "", tokens[0])
    if first != tokens[0]:
        return first
    if len(tokens) > 1 and re.search(r"[시군]$", tokens[1]):
        return tokens[1][:-1]
    return ""


def reachable(c: Candidate, today: date) -> bool:
    """오늘부터 VISIT_DAYS일 안에 갈 수 있는가. 기간이 없는 상설 명소는 언제든 된다."""
    last = today + timedelta(days=VISIT_DAYS)
    return not ((c.start and c.start > last) or (c.end and c.end < today))


def _order(c: Candidate, today: date) -> tuple:
    """곧 시작하는 행사부터(이미 진행 중이면 오늘로 본다), 상설 명소는 뒤로."""
    if c.start:
        return (0, max(c.start, today), c.title)
    return (1, date.max, c.title)


def choose_materials(mats: list[Candidate], today: date) -> tuple[list[Section], list[dict]]:
    """K-pop PICK_KPOP + 그 밖 PICK_OTHER를 고른다. (고른 소제목, 재료마다 기록)을 돌려준다.

    1. 4주 안에 갈 수 없으면 탈락
    2. 쪽(K-pop/그 밖)마다 곧 시작하는 순으로 줄 세운다
    3. 같은 투어(제목에서 [도시]·(앵콜)을 뗀 것)는 하나만
    4. 첫 바퀴는 아직 없는 도시만, 둘째 바퀴는 도시가 겹쳐도 채운다
    5. 한쪽이 몫을 못 채우면 다른 쪽으로 채운다
    """
    rec = {c.id: {"id": c.id, "title": c.title, "kpop": is_kpop(c), "city": city_of(c.address),
                  "start": str(c.start or ""), "chosen": False, "reason": ""} for c in mats}
    ok = []
    for c in mats:
        if reachable(c, today):
            ok.append(c)
        else:
            rec[c.id]["reason"] = "4주 안에 갈 수 없음"
    chosen: list[Candidate] = []
    tours: set[str] = set()

    def take(pool: list[Candidate], n: int, side: str) -> None:
        got = 0
        for new_city_only in (True, False):
            for c in pool:
                if got >= n:
                    return
                if c in chosen:
                    continue
                if tour_key(c.title) in tours:
                    rec[c.id]["reason"] = rec[c.id]["reason"] or "같은 투어를 이미 고름"
                    continue
                cities = {city_of(x.address) for x in chosen}
                if new_city_only and city_of(c.address) in cities:
                    continue
                chosen.append(c)
                tours.add(tour_key(c.title))
                rec[c.id].update(chosen=True, reason=f"{side} · " + ("곧 시작" if c.start else "상설 명소")
                                 + ("" if new_city_only else " · 도시 겹침(다른 도시 재료가 모자람)"))
                got += 1

    kpop = sorted((c for c in ok if is_kpop(c)), key=lambda c: _order(c, today))
    other = sorted((c for c in ok if not is_kpop(c)), key=lambda c: _order(c, today))
    take(kpop, PICK_KPOP, "K-pop 몫")
    take(other, PICK_OTHER, "그 밖 몫")
    want = PICK_KPOP + PICK_OTHER
    if len(chosen) < want:                                  # 한쪽이 모자라면 다른 쪽으로 채운다
        take(kpop + other, want - len(chosen), "모자란 몫 채움")
    for c in ok:
        if not rec[c.id]["chosen"] and not rec[c.id]["reason"]:
            rec[c.id]["reason"] = ("K-pop" if is_kpop(c) else "그 밖") + " 몫이 다 참 (순서에서 밀림)"
    chosen.sort(key=lambda c: _order(c, today))
    sections = [Section(candidate=c, reason=rec[c.id]["reason"]) for c in chosen]
    return sections, list(rec.values())


# ── 글 초안: 조립과 코드 검사
COSMETIC = ("형광펜",)      # 기록만 하는 형식 문제. 이것만 남으면 다시 쓰지 않는다


def must_fix(issues: list[str]) -> list[str]:
    """다시 쓰게 할 문제: 형식만의 문제(COSMETIC)를 뺀 나머지 (사실·분량·말투·구성)."""
    return [x for x in issues if not any(w in x for w in COSMETIC)]


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_FORMAL = re.compile(r"(습니다|습니까|했다|한다|이다|된다)[.!?]")
_MARKED = re.compile(r"==(.+?)==")


def _nums(text: str) -> set[str]:
    return {(n.replace(",", "").lstrip("0") or "0") for n in _NUM.findall(text)}


_CLOCK = re.compile(r"(?<![\d.])(\d{1,2})(?::\d{2}|\s*시)")       # 20:00, 20시, 8시
_PM = re.compile(r"(오후|저녁|밤)\s*(\d{1,2})\s*시")                # 오후 8시


def _evidence_nums(text: str) -> set[str]:
    """근거 숫자 + 같은 시각의 다른 표기. 원문 20:00을 '오후 8시'로, '오후 8시'를 '20시'로 써도 근거 있는 숫자로 본다."""
    out = _nums(text)
    for m in _CLOCK.finditer(text):
        h = int(m.group(1))
        if 13 <= h <= 24:
            out.add(str(h - 12))
    for m in _PM.finditer(text):
        h = int(m.group(2))
        if 1 <= h <= 11:
            out.add(str(h + 12))
    return out


def _period(c: Candidate) -> str:
    if not c.start:
        return ""
    if c.end and c.end != c.start:
        return f"{c.start:%Y.%m.%d} ~ {c.end:%Y.%m.%d}"
    return f"{c.start:%Y.%m.%d}"


def assemble(draft: FeatureDraft, th: Lineup) -> FeatureLetter:
    """초안에 재료의 사실 칸(장소·주소·기간·링크·사진)을 코드로 붙인다. 소제목이 재료보다 많으면 자른다."""
    sections = [LetterSection(**sd.model_dump(), place=sec.candidate.title, address=sec.candidate.address,
                              period=_period(sec.candidate), source_url=sec.candidate.url,
                              image_url=sec.candidate.image)
                for sd, sec in zip(draft.sections, th.sections)]
    return FeatureLetter(title=draft.title, subtitle=draft.subtitle, intro=draft.intro, sections=sections,
                         outro=draft.outro, phrase=draft.phrase)


def draft_issues(draft: FeatureDraft, th: Lineup) -> list[str]:
    """초안 코드 검사. LLM 없이 돈다. 이번 단계에서는 기록만 하고 고치지 않는다."""
    out = []
    if len(draft.sections) != len(th.sections):
        out.append(f"소제목 {len(draft.sections)}개 ≠ 재료 {len(th.sections)}개")
    if not draft.intro or "?" not in draft.intro[0]:
        out.append("intro 첫 문단에 질문이 없음")
    all_ev = " ".join(_evidence(sec.candidate) for sec in th.sections)
    shared = _evidence_nums(all_ev) | {str(len(th.sections))}
    for i, (sd, sec) in enumerate(zip(draft.sections, th.sections)):
        name = f"section[{i}] '{sd.heading[:20]}'"
        if not 2 <= len(sd.paragraphs) <= 3:
            out.append(f"{name}: 문단 {len(sd.paragraphs)}개 (필요: 2~3개)")
        body_chars = sum(len(p) for p in sd.paragraphs)
        if body_chars < SECTION_CHARS:
            out.append(f"{name}: 본문 {body_chars}자 (필요: {SECTION_CHARS}자 이상)")
        bare = [j for j, para in enumerate(sd.paragraphs) if not _MARKED.search(para)]
        if bare:
            out.append(f"{name}: 형광펜(==구절==) 없는 문단 {bare}")
        if not sd.for_you.strip():
            out.append(f"{name}: '여행자에게' 한 줄(for_you)이 비어 있음")
        elif len(sd.for_you) > FOR_YOU_MAX:
            out.append(f"{name}: '여행자에게' {len(sd.for_you)}자 (최대 {FOR_YOU_MAX}자)")
        text = " ".join([sd.heading, *sd.paragraphs, sd.for_you])
        extra = sorted(_nums(text) - _evidence_nums(_evidence(sec.candidate)), key=lambda x: (len(x), x))
        if extra:
            out.append(f"{name}: 재료 원문에 없는 숫자 {extra}")
        stations = unsupported_stations(text, sec.candidate)
        if stations:
            out.append(f"{name}: 재료 원문에 없는 역 {stations}")
    frame = " ".join([draft.title, draft.subtitle, *draft.intro, draft.outro])
    extra = sorted(_nums(frame) - shared, key=lambda x: (len(x), x))
    if extra:
        out.append(f"제목·도입·마무리: 재료 원문에 없는 숫자 {extra}")
    body = " ".join([frame, *(p for sd in draft.sections for p in [*sd.paragraphs, sd.for_you])])
    formal = sorted({m.group(0) for m in _FORMAL.finditer(body)})
    if formal:
        out.append(f"~요체가 아닌 문장 끝 {formal}")
    ph = draft.phrase
    if not has_hangul(ph.korean) or len(ph.korean) > 30:
        out.append(f"한마디 korean이 한글 30자 이내가 아님: '{ph.korean}'")
    if has_hangul(ph.romanization):
        out.append("한마디 romanization에 한글이 있음")
    return out


# ── 검수: 일부러 틀린 문장 넣기 (실험용)
INJECT_AT = 0
INJECT_TEXT = "이곳은 ==유네스코가 세계 3대 겨울 명소로 뽑은== 곳이라 입장은 누구나 무료예요."


def inject_error(draft: FeatureDraft, at: int = INJECT_AT) -> FeatureDraft:
    """소제목 at의 첫 문단 끝에 재료 원문에 없는 주장(선정 이력·무료 입장)을 붙인다."""
    d = draft.model_copy(deep=True)
    sec = d.sections[at]
    sec.paragraphs[0] = sec.paragraphs[0].rstrip() + " " + INJECT_TEXT
    return d


def _judge_listing(draft: FeatureDraft, th: Lineup, idx: list[int]) -> str:
    parts = []
    for i in idx:
        sd, c = draft.sections[i], th.sections[i].candidate
        parts.append(f"[소제목 {i}]\n[재료 원문]\n{c.brief(1500)}\n\n[판정할 글]\n"
                     + json.dumps({"heading": sd.heading, "paragraphs": sd.paragraphs, "for_you": sd.for_you},
                                  ensure_ascii=False, indent=1))
    return "\n\n".join(parts)


# ── 그래프
def make_feature_graph(deps: FeatureDeps | None = None):
    deps = deps or FeatureDeps()

    def collect(s: FeatureState) -> FeatureState:
        """기존 레터와 같은 오늘 캐시를 쓴다. 같은 날 두 레터를 돌려도 수집은 한 번."""
        now = s["now"]
        path = CACHE_DIR / f"candidates_{now:%Y%m%d}.json"
        if deps.read_cache and path.exists():
            items = [Candidate.model_validate(x) for x in json.loads(path.read_text(encoding="utf-8"))]
            return {"candidates": items, "log": [f"① collect    {len(items)}건 (오늘 캐시)"]}
        raw, failed = deps.collect(now)
        items = dedupe(raw)
        if deps.write_cache:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps([c.model_dump(mode="json") for c in items], ensure_ascii=False),
                            encoding="utf-8")
        return {"candidates": items,
                "log": [f"① collect    {len(raw)} → 중복 제거 {len(items)}건"] + ([f"   실패: {failed}"] if failed else [])}

    def materials(s: FeatureState) -> FeatureState:
        cands = s["candidates"]
        mats = [c for c in cands if is_material(c)]
        by_src: dict[str, int] = {}
        for c in mats:
            by_src[c.source] = by_src.get(c.source, 0) + 1
        return {"materials": mats,
                "log": [f"② materials  후보 {len(cands)} → 재료 {len(mats)}건 {by_src} · K-pop {sum(map(is_kpop, mats))}건"]}

    def choose(s: FeatureState) -> FeatureState:
        sections, choices = choose_materials(s["materials"], s["now"].date())
        n_k = sum(is_kpop(x.candidate) for x in sections)
        lines = [f"③ choose     재료 {len(s['materials'])}건 → {len(sections)}건 (K-pop {n_k} · 그 밖 {len(sections) - n_k})"]
        lines += [f"     ✓ {x.candidate.title[:40]} · {city_of(x.candidate.address) or '-'} · {x.reason}" for x in sections]
        if len(sections) < MIN_SECTIONS:
            lines.append(f"     재료가 {len(sections)}건뿐 (최소 {MIN_SECTIONS}) → 이번 호는 쓰지 않음")
            return {"lineup": None, "choices": choices, "log": lines}
        return {"lineup": Lineup(sections=sections), "choices": choices, "log": lines}

    def write(s: FeatureState) -> FeatureState:
        th = s["lineup"]
        parts = ["[재료]"]
        for i, sec in enumerate(th.sections, 1):
            parts.append(f"[소제목 {i}]\n{sec.candidate.brief(1500)}")
        user = f"오늘: {s['now']:%Y-%m-%d}\n\n" + "\n\n".join(parts)
        rounds = s.get("write_rounds", 0) + 1
        if s.get("draft") and must_fix(s.get("draft_issues", [])):
            user += (f"\n\n[앞서 쓴 초안]\n{s['draft'].model_dump_json(indent=1)}"
                     "\n\n[코드 검사가 찾은 문제 — 반드시 고칠 것. 분량은 원문의 사실을 더 옮겨서 채우세요]\n"
                     + "\n".join(must_fix(s["draft_issues"])))
        draft: FeatureDraft = deps.write_llm(prompts.FEATURE_WRITE, user, FeatureDraft)
        call = {"node": "write", "round": rounds, "system": prompts.FEATURE_WRITE, "user": user,
                "response": draft.model_dump(mode="json")}
        issues = draft_issues(draft, th)
        letter = assemble(draft, th)
        chars = sum(len(p) for sd in draft.sections for p in sd.paragraphs) + sum(len(p) for p in draft.intro)
        lines = [f"④ write      {rounds}회차 '{draft.title}' · 소제목 {len(letter.sections)}개 · 본문 {chars}자"
                 f" · 한마디 '{draft.phrase.korean}' · 코드 검사 문제 {len(issues)}건"
                 f" (다시 쓸 문제 {len(must_fix(issues))}건)"]
        fix = must_fix(issues)
        lines += [f"     ! {x}" if x in fix else f"     · {x} (기록만)" for x in issues]
        return {"draft": draft, "letter": letter, "draft_issues": issues, "write_rounds": rounds,
                "llm_calls": [call], "log": lines}

    def after_write(s: FeatureState) -> str:
        return "write" if must_fix(s["draft_issues"]) and s["write_rounds"] < MAX_ROUNDS else "judge"

    def judge(s: FeatureState) -> FeatureState:
        """다른 모델이 소제목마다 재료 원문과 대조해 판정만 한다(한 번의 호출). 탈락은 1회차면 다시 쓰고, 2회차면 버린다."""
        th, d = s["lineup"], s["draft"]
        rounds = s.get("judge_rounds", 0) + 1
        n = min(len(d.sections), len(th.sections))
        out: dict = {}
        if rounds == 1 and s.get("inject_error") and n > INJECT_AT:
            d = inject_error(d)
            out["injected"] = {"section": INJECT_AT, "place": th.sections[INJECT_AT].candidate.title,
                               "text": INJECT_TEXT}
        idx = [i for i in (s.get("to_judge") or range(n)) if i < n]
        user = _judge_listing(d, th, idx)
        v: FeatureVerdict = deps.judge_llm(prompts.FEATURE_JUDGE, user, FeatureVerdict)
        got = {c.index: c for c in v.sections}
        failed, verdicts = {}, []
        for i in idx:
            c = got.get(i) or SectionCheck(index=i, ok=False, problems=["판정 누락(판정 모델이 이 소제목을 답하지 않음)"])
            verdicts.append({"round": rounds, "section": i, "place": th.sections[i].candidate.title,
                             "ok": c.ok, "problems": c.problems})
            if not c.ok:
                failed[i] = c.problems
        call = {"node": "judge", "round": rounds, "system": prompts.FEATURE_JUDGE, "user": user,
                "response": v.model_dump(mode="json")}
        lines = [f"⑤ judge      {rounds}회차 · 소제목 {len(idx)}개 판정 → 통과 {len(idx) - len(failed)} · 탈락 {len(failed)}"]
        if "injected" in out:
            lines.append(f"     (실험) 틀린 문장을 section[{INJECT_AT}]에 넣음: {INJECT_TEXT}")
        lines += [f"     ✗ section[{i}] {th.sections[i].candidate.title[:30]} · {p}" for i, p in failed.items()]
        out.update(draft=d, judge_rounds=rounds, failed=failed, verdicts=verdicts, llm_calls=[call], log=lines)
        if failed and rounds < 2:
            return out
        # 마지막 회차: 떨어진 소제목은 버리고 글을 다시 조립한다
        keep = [i for i in range(n) if i not in failed]
        dropped = [{"section": i, "place": th.sections[i].candidate.title, "problems": failed[i]} for i in failed]
        dropped += [{"section": i, "place": th.sections[i].candidate.title, "problems": ["글에 이 재료의 소제목이 없음"]}
                    for i in range(n, len(th.sections))]
        d2 = d.model_copy(update={"sections": [d.sections[i] for i in keep]})
        th2 = Lineup(sections=[th.sections[i] for i in keep])
        blocked = (f"검수를 통과한 소제목 {len(keep)}개 (최소 {MIN_SECTIONS})" if len(keep) < MIN_SECTIONS else "")
        if dropped:
            lines.append(f"     버림 {[x['place'][:20] for x in dropped]} → 남은 소제목 {len(keep)}개")
        if blocked:
            lines.append(f"     ! {blocked} → 이번 호는 발행하지 않음")
        inj = s.get("injected") or out.get("injected")
        if inj:
            first = next((v for v in (s.get("verdicts", []) + verdicts)
                          if v["round"] == 1 and v["section"] == inj["section"]), None)
            caught = first is not None and not first["ok"]
            fate = ("버림" if inj["section"] in failed else "다시 써서 통과") if caught else "놓침(통과됨)"
            lines.append(f"     (실험) 넣은 틀린 문장 → {'걸림' if caught else '못 걸림'} · {fate}")
            out["injected"] = {**inj, "caught": caught, "fate": fate}
        issues = draft_issues(d2, th2)
        if n < len(th.sections):
            issues.insert(0, f"소제목 {len(d.sections)}개 ≠ 재료 {len(th.sections)}개")
        out.update(draft=d2, lineup=th2, letter=assemble(d2, th2), draft_issues=issues,
                   dropped=dropped, blocked=blocked)
        return out

    def after_judge(s: FeatureState) -> str:
        return "rewrite" if s["failed"] and s["judge_rounds"] < 2 else "save"

    def rewrite(s: FeatureState) -> FeatureState:
        """탈락한 소제목만 문제 구절을 알려 주고 다시 쓴다(한 번의 호출). 나머지는 그대로 둔다."""
        th, d, failed = s["lineup"], s["draft"], s["failed"]
        idx = sorted(failed)
        parts = []
        for i in idx:
            parts.append(f"[소제목 {i}]\n[재료 원문]\n{th.sections[i].candidate.brief(1500)}\n\n[앞서 쓴 글]\n"
                         + d.sections[i].model_dump_json(indent=1)
                         + "\n\n[검수가 찾은 근거 없는 구절 — 빼거나 원문대로 고칠 것]\n" + "\n".join(failed[i]))
        user = (f"오늘: {s['now']:%Y-%m-%d}\n아래 소제목만 다시 쓰세요. 받은 순서대로 {len(idx)}개를 돌려주세요.\n\n"
                + "\n\n".join(parts))
        out: SectionsRewrite = deps.write_llm(prompts.FEATURE_WRITE, user, SectionsRewrite)
        secs = list(d.sections)
        for i, new in zip(idx, out.sections):
            secs[i] = new
        call = {"node": "rewrite", "round": 1, "system": prompts.FEATURE_WRITE, "user": user,
                "response": out.model_dump(mode="json")}
        return {"draft": d.model_copy(update={"sections": secs}), "to_judge": idx, "llm_calls": [call],
                "log": [f"⑥ rewrite    탈락한 소제목 {idx} 다시 씀 ({len(out.sections)}개 받음)"]}

    def save(s: FeatureState) -> FeatureState:
        out_dir = OUTPUT_DIR / f"{s['now'].astimezone(KST):%Y-%m-%d}" / "feature"
        out_dir.mkdir(parents=True, exist_ok=True)
        th = s.get("lineup")
        data = {"lineup": th.model_dump(mode="json") if th else None, "choices": s.get("choices", []),
                "verdicts": s.get("verdicts", []), "dropped": s.get("dropped", []), "blocked": s.get("blocked", ""),
                "injected": s.get("injected"),
                "log": s.get("log", []), "llm_calls": s.get("llm_calls", [])}
        letter = s.get("letter")
        outputs = []
        if letter:
            from .feature_render import to_html
            hpath = out_dir / "index.html"
            hpath.write_text(to_html(letter, s["now"]), encoding="utf-8")
            dpath = out_dir / "draft.json"
            dpath.write_text(json.dumps({"letter": letter.model_dump(mode="json"),
                                         "issues": s.get("draft_issues", []), "blocked": s.get("blocked", ""),
                                         "verdicts": s.get("verdicts", []), "dropped": s.get("dropped", []),
                                         "injected": s.get("injected")}, ensure_ascii=False, indent=1),
                             encoding="utf-8")
            outputs += [str(hpath), str(dpath)]
        jpath = out_dir / "picks.json"
        jpath.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        mpath = out_dir / "picks.md"
        mpath.write_text(picks_markdown(th, s), encoding="utf-8")
        status = (f"재료 {len(th.sections)}건" if th else "재료 모자람") + (" · 글 초안 있음" if letter else "")
        if s.get("blocked"):
            status += " · 발행 안 함"
        calls = s.get("llm_calls", [])
        by_node: dict[str, int] = {}
        for c in calls:
            by_node[c["node"]] = by_node.get(c["node"], 0) + 1
        return {"outputs": outputs + [str(mpath), str(jpath)],
                "log": [f"⑦ save       {status} · LLM 호출 {len(calls)}회 {by_node} · {out_dir}"]}

    g = StateGraph(FeatureState)
    for name, fn in [("collect", collect), ("materials", materials), ("choose", choose), ("write", write),
                     ("judge", judge), ("rewrite", rewrite), ("save", save)]:
        g.add_node(name, fn)
    g.add_conditional_edges(START, lambda s: "write" if s.get("lineup") else "collect", ["collect", "write"])
    g.add_edge("collect", "materials")
    g.add_edge("materials", "choose")
    g.add_conditional_edges("choose", lambda s: "write" if s.get("lineup") else "save", ["write", "save"])
    g.add_conditional_edges("write", after_write, ["write", "judge"])
    g.add_conditional_edges("judge", after_judge, ["rewrite", "save"])
    g.add_edge("rewrite", "judge")
    g.add_edge("save", END)
    return g.compile()


def picks_markdown(th: Lineup | None, s: FeatureState) -> str:
    lines = [f"# 글 형식 레터 · 재료 고르기 ({s['now']:%Y-%m-%d})", "", "## 실행 기록", "```", *s.get("log", []), "```", ""]
    choices = s.get("choices", [])
    if choices:
        lines += ["## 재료마다 고름·탈락 (코드, LLM 없음)", "",
                  "| | 재료 | K-pop | 도시 | 시작 | 이유 |", "|---|---|---|---|---|---|"]
        for r in sorted(choices, key=lambda r: (not r["chosen"], not r["kpop"], r["start"] or "9"), ):
            lines.append(f"| {'✓' if r['chosen'] else '✗'} | {r['title']} | {'K-pop' if r['kpop'] else ''} | "
                         f"{r['city']} | {r['start']} | {r['reason']} |")
        lines.append("")
    if not th:
        lines += ["## 고른 재료", "", "없음: 재료가 모자람"]
        return "\n".join(lines) + "\n"
    if "draft_issues" in s:
        issues = s["draft_issues"]
        lines += [f"## 글 초안 코드 검사 ({s.get('write_rounds', 1)}회차 뒤 남은 문제)", ""]
        lines += [f"- {x}" for x in issues] or ["- 문제 없음"]
        lines.append("")
    if s.get("verdicts"):
        lines += ["## 검수 판정 (다른 모델이 재료 원문과 대조, 고치지 않음)", "",
                  "| 회차 | 소제목 | 결과 | 근거 없는 구절 |", "|---|---|---|---|"]
        for v in s["verdicts"]:
            probs = " / ".join(p.replace("|", "\\|") for p in v["problems"]) or "-"
            lines.append(f"| {v['round']} | {v['section']}. {v['place']} | {'통과' if v['ok'] else '탈락'} | {probs} |")
        lines.append("")
        for x in s.get("dropped", []):
            lines.append(f"- 버림: {x['place']} (다시 써도 탈락)")
        inj = s.get("injected")
        if inj:
            lines.append(f"- 실험: section[{inj['section']}] {inj['place']}에 틀린 문장을 넣음 — \"{inj['text']}\""
                         f" → {'걸림' if inj.get('caught') else '못 걸림'} · {inj.get('fate', '')}")
        lines.append(f"- 발행: {'안 함 — ' + s['blocked'] if s.get('blocked') else '가능'}")
        lines.append("")
    lines += ["## 고른 재료", "", f"- 재료 원문 합계: {th.source_chars}자", ""]
    for i, sec in enumerate(th.sections, 1):
        c = sec.candidate
        lines += [f"#### 소제목 {i}. {'[K-pop] ' if is_kpop(c) else ''}{c.title}", "",
                  f"- 고른 이유: {sec.reason}",
                  f"- 기간: {c.start} ~ {c.end} · {c.address}",
                  f"- 원문 {len(c.summary)}자 · 사진 {'있음' if c.image else '없음'} · {c.url}", "",
                  f"> {c.summary}", ""]
    return "\n".join(lines) + "\n"


def run_feature(now: datetime | None = None, deps: FeatureDeps | None = None,
                reuse_picks: bool = False, inject: bool = False) -> FeatureState:
    """reuse_picks면 오늘 picks.json의 재료를 넘겨받아 write부터 돈다 (같은 재료로 글만 다시 쓰기)."""
    now = now or datetime.now(KST)
    state: FeatureState = {"now": now, "log": [], "llm_calls": [], "verdicts": [], "inject_error": inject}
    if reuse_picks:
        prev = json.loads((OUTPUT_DIR / f"{now.astimezone(KST):%Y-%m-%d}" / "feature" / "picks.json")
                          .read_text(encoding="utf-8"))
        if not prev.get("lineup"):
            raise RuntimeError("picks.json에 고른 재료가 없습니다. 먼저 python -m newsletter feature를 돌리세요.")
        state.update(lineup=Lineup.model_validate(prev["lineup"]), choices=prev.get("choices", []),
                     log=["   (고른 재료 넘겨받음) — choose는 지난 실행 기록"])
    return make_feature_graph(deps).invoke(state)
