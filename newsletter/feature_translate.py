"""글 형식 레터 번역: 확정된 한국어 글(FeatureLetter)을 일본어·대만 번체·간체로 옮긴다.

- 모델(translate 역할)은 글 칸만 옮긴다(FeatureText). 이모지·사진·링크·장소·주소·기간, 한국어 한마디 문장과 로마자는
  한국어판 값을 코드가 그대로 쓴다(apply_text).
- 코드 검사(text_issues): 문단·소제목 수, 숫자, 형광펜 수, 한글은 괄호 병기에만, 소제목마다 (한글) 병기,
  글자 체계(번체에 간체 글자 없음 / 간체에 번체 글자 없음 / 일본어에 가나 있음).
- 문제가 남으면 앞선 번역과 문제 목록을 주고 다시 옮긴다(언어마다 최대 2회). 그래도 남으면 기록한다.
- 용어집(glossary.json): 한국어 글에 나온 항목만 지시문에 넣고, 번역판에 용어집 번역이 있는지 코드가 검사한다.
- 모르는 말 목록: 모델이 용어집 밖에서 자신 없이 옮긴 외래어·고유 이름(unsure)을 모아 unsure_terms.md로 남긴다.
  사람이 보고 glossary.json에 더하면 다음 번역부터 고정된다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field

from . import prompts
from .feature import FeatureLetter, _nums
from .deps import LLMCall
from .schema import PhraseText
from .zh import _cc, bare_hangul, paren_korean, quotes_to_parens, simplified_chars, to_taiwan

MAX_ROUNDS = 2
_MARK = re.compile(r"==(.+?)==")
_KANA = re.compile(r"[\u3040-\u30ff]")
# 한국어의 고유어 수(하루·다섯 가지)는 번역에서 숫자(1日·5色)가 되기도 한다. 이런 낱말이 있으면 10 이하 숫자는 새 숫자로 보지 않는다
_KO_COUNT = re.compile(r"하루|이틀|사흘|나흘|(?<![가-힣])(한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s?(가지|번|곳|개|명|대|시간|해)")


GLOSSARY_PATH = Path(__file__).resolve().parent / "glossary.json"


def load_glossary(path: Path = GLOSSARY_PATH) -> dict[str, dict[str, str]]:
    import json
    return {k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if not k.startswith("_")}


def _squash(text: str) -> str:
    return re.sub(r"\s", "", text)


def _core(term: str) -> str:
    """'人工降雪秀 (Snow Show)' → '人工降雪秀'. 검사는 괄호 앞 본말만 본다."""
    return _squash(re.split(r"\s*[（(]", term, maxsplit=1)[0])


def glossary_for(ko_text: str, code: str, glossary: dict) -> dict[str, str]:
    """한국어 글에 나온 용어집 항목만 {한국어: 그 언어 번역}."""
    squashed = _squash(ko_text)
    return {k: v[code] for k, v in glossary.items() if code in v and _squash(k) in squashed}


# ── 모델이 답할 모양: 글 칸만
class UnsureTerm(BaseModel):
    korean: str = Field(description="한국어 원문의 말")
    used: str = Field(description="이번 번역에 쓴 말")
    note: str = Field(description="자신이 없는 이유 한 줄")

class SectionText(BaseModel):
    heading: str
    paragraphs: list[str] = Field(description="한국어판과 같은 문단 수")
    for_you: str = Field(default="", description="한국어판 for_you('여행자에게' 한 줄)의 번역")


class FeatureText(BaseModel):
    title: str
    subtitle: str
    intro: list[str] = Field(description="한국어판과 같은 문단 수")
    sections: list[SectionText] = Field(description="한국어판과 같은 순서·개수")
    outro: str
    phrase: PhraseText
    unsure: list[UnsureTerm] = Field(default_factory=list,
                                     description="용어집 밖에서 자신 없이 옮긴 외래어·고유 이름. 없으면 빈 목록")


# ── 언어
@lru_cache(maxsize=1)
def _traditional_only() -> frozenset[str]:
    """간체에서는 쓰지 않는 번체 글자 (zh._simplified_only의 반대 방향)."""
    import opencc
    path = Path(opencc.__file__).parent / "dictionary" / "TSCharacters.txt"
    only = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if "\t" in line:
            trad, simps = line.split("\t", 1)
            if trad not in simps.split():
                only.add(trad)
    return frozenset(only)


def traditional_chars(text: str) -> list[str]:
    only, seen = _traditional_only(), []
    for ch in text:
        if ch in only and ch not in seen:
            seen.append(ch)
    return seen


def to_simplified(text: str) -> str:
    return quotes_to_parens(_cc("t2s").convert(text)) if text else text


@dataclass(frozen=True)
class FLang:
    code: str           # 파일 이름에도 쓴다: index_v1.{code}.html
    html_lang: str
    name: str
    rules: str
    fix: Callable[[str], str]
    script: Callable[[str], list[str]]      # 글자 체계 검사. 문제 문장 목록
    ui: dict


def _script_ja(text: str) -> list[str]:
    return [] if _KANA.search(text) else ["가나가 없음 — 일본어가 아님"]


def _script_tw(text: str) -> list[str]:
    bad = simplified_chars(text)
    return [f"간체 글자 {''.join(bad)}"] if bad else []


def _script_cn(text: str) -> list[str]:
    bad = traditional_chars(text)
    out = [f"번체 글자 {''.join(bad)}"] if bad else []
    return out + (["가나가 섞임"] if _KANA.search(text) else [])


ALL_FLANGS = [
    FLang("ja", "ja", "일본어 (ja-JP)",
          """- 自然な日本語の です・ます調(친근한 편지체). 문장 끝을 한국어 ~요체처럼 부드럽게.
- 한국 지명·고유명사는 일본에서 통용되는 표기로: ソウル, 釜山(プサン), 大邱(テグ), 江南(カンナム), 東大門デザインプラザ(DDP).
  행사 이름은 뜻이 통하는 일본어로 옮기고 처음 나올 때 한국어 원문을 둥근 괄호로 병기.
- 날짜·시간 표기 예: 2026年12月3日～27日、12:00～22:00
- 가나를 쓰세요. 중국어 문장처럼 한자만으로 쓰지 마세요.""",
          quotes_to_parens, _script_ja,
          {"for_you": "✈️ 旅行者へ", "phrase": "🗣 今日の韓国語ひとこと", "meaning": "意味", "usage": "こんな時に", "read": "元の記事を見る",
           "sources": "出典", "brand": "今週の韓国", "sender": "今週の韓国 編集部", "switch": "日本語", "archive": "バックナンバー",
           "font": "'Noto Sans JP','Hiragino Sans','Yu Gothic','Meiryo'"}),
    FLang("zh-TW", "zh-Hant-TW", "대만 번체 중국어 (zh-Hant-TW)",
          """- 대만 표준 어휘(資訊·網路·捷運/地鐵·計程車·品質·影片). 중국 본토식 어휘와 간체자는 쓰지 마세요.
- 날짜 표기 예: 2026年12月3日～27日
- 자연스러운 대만 구어체(喔、呢 정도는 괜찮음).""",
          to_taiwan, _script_tw,
          {"for_you": "✈️ 給旅人", "phrase": "🗣 今日一句韓語", "meaning": "意思", "usage": "什麼時候用", "read": "閱讀原文",
           "sources": "資料來源", "brand": "本週・韓國", "sender": "本週・韓國 編輯部", "switch": "繁體中文", "archive": "往期",
           "font": "'Noto Sans TC','PingFang TC','Microsoft JhengHei'"}),
    FLang("zh-CN", "zh-Hans-CN", "중국 대륙 간체 중국어 (zh-Hans-CN)",
          """- 중국 대륙 표준 간체와 어휘(地铁·出租车·网络·视频·质量). 번체자와 대만식 어휘(捷運·計程車)는 쓰지 마세요.
- 날짜 표기 예: 2026年12月3日至27日
- 자연스럽고 친근한 구어체.""",
          to_simplified, _script_cn,
          {"for_you": "✈️ 给旅行者", "phrase": "🗣 今日一句韩语", "meaning": "意思", "usage": "什么时候用", "read": "阅读原文",
           "sources": "资料来源", "brand": "本周・韩国", "sender": "本周・韩国 编辑部", "switch": "简体中文", "archive": "往期",
           "font": "'Noto Sans SC','PingFang SC','Microsoft YaHei'"}),
]

# 지금 내는 언어판. 한국어·번체를 먼저 완성한 뒤(2026-12-21) ja·zh-CN을 더했다. 언어를 끄려면 여기서 뺀다.
ACTIVE = ("ja", "zh-TW", "zh-CN")
FLANGS = [l for l in ALL_FLANGS if l.code in ACTIVE]


# ── 조립과 검사
def _fix_text(t: FeatureText, fix: Callable[[str], str]) -> FeatureText:
    return FeatureText(title=fix(t.title), subtitle=fix(t.subtitle), intro=[fix(p) for p in t.intro],
                       sections=[SectionText(heading=fix(s.heading), paragraphs=[fix(p) for p in s.paragraphs],
                                             for_you=fix(s.for_you))
                                 for s in t.sections],
                       outro=fix(t.outro), phrase=PhraseText(meaning=fix(t.phrase.meaning), usage=fix(t.phrase.usage)),
                       unsure=t.unsure)


def apply_text(ko: FeatureLetter, t: FeatureText) -> FeatureLetter:
    """한국어판에 번역 글 칸을 얹는다. 소제목이 모자라면 남는 소제목은 한국어판 그대로 둔다(검사가 문제로 잡는다)."""
    data = ko.model_dump()
    data.update(title=t.title, subtitle=t.subtitle, intro=t.intro, outro=t.outro)
    for sec, st in zip(data["sections"], t.sections):
        sec.update(heading=st.heading, paragraphs=st.paragraphs, for_you=st.for_you)
    data["phrase"].update(meaning=t.phrase.meaning, usage=t.phrase.usage)
    return FeatureLetter.model_validate(data)


def text_issues(t: FeatureText, ko: FeatureLetter, lang: FLang, glossary: dict | None = None) -> list[str]:
    out = []
    glossary = load_glossary() if glossary is None else glossary
    if len(t.intro) != len(ko.intro):
        out.append(f"intro 문단 {len(t.intro)}개 ≠ 한국어판 {len(ko.intro)}개")
    if len(t.sections) != len(ko.sections):
        out.append(f"소제목 {len(t.sections)}개 ≠ 한국어판 {len(ko.sections)}개")
    pairs = [("intro", " ".join(t.intro), " ".join(ko.intro)), ("outro", t.outro, ko.outro)]
    for i, (st, ks) in enumerate(zip(t.sections, ko.sections)):
        name = f"section[{i}]"
        if len(st.paragraphs) != len(ks.paragraphs):
            out.append(f"{name}: 문단 {len(st.paragraphs)}개 ≠ 한국어판 {len(ks.paragraphs)}개")
        if ks.for_you and not st.for_you.strip():
            out.append(f"{name}: '여행자에게' 한 줄을 옮기지 않음")
        body = " ".join([st.heading, *st.paragraphs, st.for_you])
        ko_body = " ".join([ks.heading, *ks.paragraphs, ks.for_you])
        pairs.append((name, body, ko_body))
        if not paren_korean(body):
            out.append(f"{name}: 한국 고유명사의 (한글) 병기 없음")
        for ko_term, term in glossary_for(ko_body, lang.code, glossary).items():
            if _core(term) not in _squash(body):
                out.append(f"{name}: 용어집대로 옮기지 않음 '{ko_term}' → '{term}'")
        n, m = len(_MARK.findall(body)), len(_MARK.findall(ko_body))
        if n != m:
            out.append(f"{name}: 형광펜 {n}개 ≠ 한국어판 {m}개")
    for name, text, ko_text in pairs:
        extra = _nums(text) - _nums(ko_text) - {"0"}       # 17시 → 17:00 처럼 시각 표기에서 생기는 0
        if _KO_COUNT.search(ko_text):
            extra = {n for n in extra if not (n.isdigit() and int(n) <= 10)}
        if extra := sorted(extra, key=lambda x: (len(x), x)):
            out.append(f"{name}: 한국어판에 없는 숫자 {extra}")
        if missing := sorted(_nums(ko_text) - _nums(text), key=lambda x: (len(x), x)):
            out.append(f"{name}: 빠진 숫자 {missing}")
    every = [t.title, t.subtitle, *t.intro, t.outro, t.phrase.meaning, t.phrase.usage,
             *(x for s in t.sections for x in [s.heading, *s.paragraphs, s.for_you] if x)]
    for text in every:
        if bare := bare_hangul(text):
            out.append(f"괄호 밖 한글 {bare} — '{text[:30]}'")
    for problem in lang.script(" ".join(every)):
        out.append(problem)
    return out


@dataclass
class Result:
    letter: FeatureLetter
    issues: list[str]
    rounds: int
    calls: list[dict]
    unsure: list[dict]


def _ko_text(ko: FeatureLetter) -> str:
    return " ".join([ko.title, ko.subtitle, *ko.intro, ko.outro, ko.phrase.meaning, ko.phrase.usage,
                     *(x for s in ko.sections for x in [s.heading, *s.paragraphs, s.for_you])])


def translate_letter(ko: FeatureLetter, lang: FLang, llm: LLMCall, glossary: dict | None = None) -> Result:
    glossary = load_glossary() if glossary is None else glossary
    terms = glossary_for(_ko_text(ko), lang.code, glossary)
    listed = "\n".join(f"- {k} → {v}" for k, v in terms.items()) or "(이번 글에 해당하는 항목 없음)"
    system = prompts.FEATURE_TRANSLATE.format(lang_name=lang.name, lang_rules=lang.rules, glossary=listed)
    src = ko.model_dump_json(indent=1, include={"title": True, "subtitle": True, "intro": True, "outro": True,
                                                "sections": {"__all__": {"heading", "paragraphs", "for_you"}},
                                                "phrase": {"meaning", "usage"}})
    prev, issues, calls = None, [], []
    for rounds in range(1, MAX_ROUNDS + 1):
        user = f"[확정된 한국어 글 JSON]\n{src}"
        if prev is not None:
            user += (f"\n\n[앞서 번역한 결과]\n{prev.model_dump_json(indent=1)}"
                     "\n\n[코드 검사가 찾은 문제 — 반드시 고칠 것]\n" + "\n".join(issues))
        t = _fix_text(llm(system, user, FeatureText), lang.fix)
        calls.append({"node": f"translate:{lang.code}", "round": rounds, "system": system, "user": user,
                      "response": t.model_dump(mode="json")})
        issues = text_issues(t, ko, lang, glossary)
        prev = t
        if not issues:
            break
    # 모르는 말: 용어집에 이미 있는 말은 빼고 남긴다 (마지막 회차 기준)
    unsure = [u.model_dump() for u in prev.unsure if _squash(u.korean) not in {_squash(k) for k in glossary}]
    return Result(apply_text(ko, prev), issues, rounds, calls, unsure)


def write_editions(draft_path: Path, now, llm: LLMCall, langs: list[FLang] | None = None) -> tuple[list[str], list[str]]:
    """draft{v}.json(한국어 글)을 언어마다 번역해 index{v}.{code}.html을 쓰고, 한국어판 index{v}.html도
    언어 전환 링크를 붙여 다시 쓴다. 결과·검사·LLM 기록은 translations{v}.json. (로그 줄, 파일 경로)를 돌려준다."""
    import json
    from .feature_render import KO_UI, to_html

    langs = FLANGS if langs is None else langs
    folder, stem = draft_path.parent, draft_path.stem               # draft_v1 → 접미사 _v1
    suffix = stem[len("draft"):]
    ko = FeatureLetter.model_validate(json.loads(draft_path.read_text(encoding="utf-8"))["letter"])
    # 전환 링크는 이번에 번역하는 언어가 아니라 모든 언어판을 가리킨다 (일부만 다시 돌려도 링크가 맞게)
    files = {"ko": f"index{suffix}.html", **{l.code: f"index{suffix}.{l.code}.html" for l in FLANGS}}
    switch = [(KO_UI["switch"], files["ko"])] + [(l.ui["switch"], files[l.code]) for l in FLANGS]

    log, paths = [], []
    j = folder / f"translations{suffix}.json"
    record = json.loads(j.read_text(encoding="utf-8")) if j.exists() else {}   # 일부 언어만 다시 돌려도 나머지 기록은 둔다
    for lang in langs:
        res = translate_letter(ko, lang, llm)
        log.append(f"⑦ translate  {lang.code} {res.rounds}회차 · 코드 검사 문제 {len(res.issues)}건")
        log += [f"     ! {x}" for x in res.issues]
        record[lang.code] = {"letter": res.letter.model_dump(mode="json"), "issues": res.issues,
                             "rounds": res.rounds, "unsure": res.unsure, "llm_calls": res.calls}
        if res.unsure:
            log.append(f"     ? 모르는 말 {len(res.unsure)}개: " + ", ".join(f"{u['korean']}→{u['used']}" for u in res.unsure))
        p = folder / files[lang.code]
        p.write_text(to_html(res.letter, now, lang.ui, lang.html_lang,
                             [x for x in switch if x[1] != files[lang.code]]), encoding="utf-8")
        paths.append(str(p))
    p = folder / files["ko"]
    p.write_text(to_html(ko, now, KO_UI, "ko", [x for x in switch if x[1] != files["ko"]]), encoding="utf-8")
    paths.insert(0, str(p))
    j.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    paths.append(str(j))
    u = folder / f"unsure_terms{suffix}.md"
    u.write_text(unsure_markdown(record), encoding="utf-8")
    paths.append(str(u))
    return log, paths


def unsure_markdown(record: dict) -> str:
    """모르는 말 목록을 한국어 말 기준으로 묶어 표로. 사람이 보고 glossary.json에 옮긴다."""
    rows: dict[str, dict[str, str]] = {}
    notes: dict[str, list[str]] = {}
    for code, rec in record.items():
        for u in rec.get("unsure", []):
            rows.setdefault(u["korean"], {})[code] = u["used"]
            notes.setdefault(u["korean"], []).append(f"{code}: {u['note']}")
    codes = [l.code for l in FLANGS]
    lines = ["# 모르는 말 목록", "",
             "번역 모델이 용어집(newsletter/glossary.json) 밖에서 자신 없이 옮긴 말입니다.",
             "맞는 번역을 정해 glossary.json에 더하면 다음 번역부터 그대로 쓰고, 코드가 검사합니다.", ""]
    if not rows:
        return "\n".join(lines + ["(없음)"]) + "\n"
    lines += ["| 한국어 | " + " | ".join(codes) + " | 이유 |", "|---|" + "---|" * (len(codes) + 1)]
    for ko_term, used in rows.items():
        lines.append(f"| {ko_term} | " + " | ".join(used.get(c, "") for c in codes)
                     + f" | {'<br>'.join(notes[ko_term])} |")
    return "\n".join(lines) + "\n"


def render_editions(folder: Path, now, suffix: str = "") -> list[str]:
    """번역 없이 HTML만 다시 그린다: draft.json + translations.json → 모든 언어판, 언어 전환 링크는 지금 FLANGS 기준."""
    import json
    from .feature_render import KO_UI, to_html

    ko = FeatureLetter.model_validate(json.loads((folder / f"draft{suffix}.json").read_text(encoding="utf-8"))["letter"])
    j = folder / f"translations{suffix}.json"
    rec = json.loads(j.read_text(encoding="utf-8")) if j.exists() else {}
    have = [l for l in FLANGS if l.code in rec]
    files = {"ko": f"index{suffix}.html", **{l.code: f"index{suffix}.{l.code}.html" for l in have}}
    switch = [(KO_UI["switch"], files["ko"])] + [(l.ui["switch"], files[l.code]) for l in have]
    paths = []
    for code, lt, ui, hl in [("ko", ko, KO_UI, "ko")] + [
            (l.code, FeatureLetter.model_validate(rec[l.code]["letter"]), l.ui, l.html_lang) for l in have]:
        p = folder / files[code]
        p.write_text(to_html(lt, now, ui, hl, [x for x in switch if x[1] != files[code]]), encoding="utf-8")
        paths.append(str(p))
    return paths
