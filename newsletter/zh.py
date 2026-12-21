"""대만 번체 변환과 코드 검사.

LLM에게 '대만 번체로 써'라고만 맡기지 않는다. 확인할 수 있는 조건은 코드로 확인한다.
1) to_taiwan(): OpenCC s2twp(간체→대만 번체+대만 어휘) 뒤에 보정표를 한 번 더 적용
2) simplified_chars(): 간체 글자가 남았는지
3) bare_hangul() / title_has_korean(): 한국 고유명사의 한글 괄호 병기 규칙
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from opencc import OpenCC

# OpenCC가 대만식으로 바꾸지 못하는 여행 문맥 어휘. (본토식/오변환 → 대만식)
TW_OVERRIDES = {
    "質量": "品質",        # 质量 → 質量(대만에서는 '질량')로 바뀌므로 품질 뜻으로 되돌린다
    "打車": "搭計程車",
    "公交車": "公車",
    "公交": "公車",
    "大巴": "巴士",
}

HANGUL = r"[\uac00-\ud7a3\u3131-\u318e]"
_HANGUL_RUN = re.compile(rf"{HANGUL}[{HANGUL[1:-1]}\s·\-0-9A-Za-z]*")
_PAREN = re.compile(r"[（(]([^()（）]*)[)）]")


@lru_cache(maxsize=None)
def _cc(config: str) -> OpenCC:
    return OpenCC(config)


def to_taiwan(text: str) -> str:
    """간체(또는 본토식 번체) 문장을 대만 번체로 바꾼다. 한글과 라틴 문자는 건드리지 않는다."""
    if not text:
        return text
    out = _cc("s2twp").convert(text)
    for wrong, right in TW_OVERRIDES.items():
        out = out.replace(wrong, right)
    return quotes_to_parens(out)


@lru_cache(maxsize=1)
def _simplified_only() -> frozenset[str]:
    """OpenCC 간→번 글자 사전에서 '번체 후보에 자기 자신이 없는' 글자 = 번체에서는 쓰지 않는 간체 글자.

    群(→羣/群), 台(→臺/台), 里(→裏/里)처럼 번체로도 쓰는 글자는 빠진다. 단순히 s2t 결과와
    비교하면 이런 글자를 간체로 잘못 잡는다.
    """
    import opencc
    path = Path(opencc.__file__).parent / "dictionary" / "STCharacters.txt"
    only = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if "\t" not in line:
            continue
        simp, trads = line.split("\t", 1)
        if simp not in trads.split():
            only.add(simp)
    return frozenset(only)


def simplified_chars(text: str) -> list[str]:
    """번체 문장에 섞인 간체 글자. 중복 없이 나온 순서대로."""
    only, tw = _simplified_only(), _cc("s2tw")
    seen: list[str] = []
    for ch in text:
        # 사전상 간체 전용이고, 대만 표준 글자형(s2tw)으로도 바뀌는 글자만 센다. 群(대만 표준)은 여기서 빠진다
        if ch in only and ch not in seen and tw.convert(ch) != ch:
            seen.append(ch)
    return seen


_QUOTE = re.compile(r"「[^」]*」")


def bare_hangul(text: str) -> list[str]:
    """괄호·낫표 밖에 있는 한글 덩어리.

    번체 문장에서 한글은 두 가지로만 나온다: 고유명사 병기 `景福宮 (경복궁)`,
    그리고 지도 검색어 인용 `搜尋「경복궁」`(독자가 그대로 입력해야 하므로 한글이 맞다).
    """
    outside = _QUOTE.sub("", _PAREN.sub("", text))
    return [m.group().strip() for m in _HANGUL_RUN.finditer(outside)]


_SEARCH_VERBS = ("搜尋", "搜索", "查詢", "輸入", "查找")
_QUOTED_HANGUL = re.compile(rf"\s*「({HANGUL}[^」]*)」")
_CHAINED = re.compile(r"」\s*(或|或是|、|和|與|及|,|，)\s*$")    # 앞 인용 바로 뒤에 이어 쓴 인용


def quotes_to_parens(text: str) -> str:
    """검색어 인용이 아닌 「한글」은 고유명사 병기로 보고 ` (한글)`로 바꾼다.

    모델이 병기를 낫표로 쓰는 일이 실제로 있었다: 曹溪寺「조계사」 → 曹溪寺 (조계사).
    바로 앞(공백 제외 4자 안)에 搜尋·查詢 같은 검색 동사가 있으면 검색어 인용이므로 그대로 둔다.
    搜尋「서울책보고」或「서울아트책보고」처럼 검색어를 이어 쓴 두 번째 인용도 그대로 둔다.
    """
    def repl(m: re.Match) -> str:
        before = text[max(0, m.start() - 8):m.start()].replace(" ", "")[-4:]
        if any(v in before for v in _SEARCH_VERBS) or _CHAINED.search(text[:m.start()]):
            return m.group(0)
        return f" ({m.group(1)})"
    return _QUOTED_HANGUL.sub(repl, text)


def paren_korean(text: str) -> list[str]:
    """괄호 안에 병기된 한글 목록."""
    return [inner.strip() for inner in _PAREN.findall(text) if re.search(HANGUL, inner)]


def has_hangul(text: str) -> bool:
    return bool(re.search(HANGUL, text))
