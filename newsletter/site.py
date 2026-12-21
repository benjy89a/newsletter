"""GitHub Pages용 docs/ 폴더를 만든다. `python -m newsletter site`

docs/
  index.html          최신 호 한국어판 (사이트에 들어오면 바로 보인다)
  archive.html        지난 호 목록
  날짜/index.html, index.{lang}.html   호마다 언어판

output/날짜/feature/의 draft.json(한국어)·translations.json(번역판)에서 HTML을 다시 그린다.
레터 위쪽 링크 줄에 언어 바꾸기와 '지난 호'(archive.html)가 붙는다.
실행 기록(picks·draft·translations JSON)은 올리지 않는다. 발행하지 않은 호(blocked)나 글이 없는 날은 건너뛴다.
Discord 메시지의 '웹에서 전체 글 보기' 링크(LETTER_BASE_URL/날짜/index.html)가 이 구조를 가리킨다.
"""
from __future__ import annotations

import json
from datetime import datetime
from html import escape
from pathlib import Path

from .config import KST, OUTPUT_DIR, ROOT

DOCS = ROOT / "docs"


def _issue(folder: Path):
    """(한국어 글, [(코드, 글, ui, html_lang)]) 또는 None(글 없음·발행 안 함)."""
    from .feature import FeatureLetter
    from .feature_render import KO_UI
    from .feature_translate import FLANGS

    draft = folder / "draft.json"
    if not draft.exists():
        return None
    d = json.loads(draft.read_text(encoding="utf-8"))
    if d.get("blocked"):
        return None
    t = folder / "translations.json"
    rec = json.loads(t.read_text(encoding="utf-8")) if t.exists() else {}
    eds = [("ko", FeatureLetter.model_validate(d["letter"]), KO_UI, "ko")]
    eds += [(l.code, FeatureLetter.model_validate(rec[l.code]["letter"]), l.ui, l.html_lang)
            for l in FLANGS if l.code in rec]
    return eds


def _name(code: str) -> str:
    return "index.html" if code == "ko" else f"index.{code}.html"


def _render(eds, now: datetime, prefix: str, archive: str) -> dict[str, str]:
    """언어판마다 HTML. prefix는 언어판 파일 앞에 붙일 경로(맨 위 index.html은 '날짜/')."""
    from .feature_render import to_html
    out = {}
    for code, lt, ui, hl in eds:
        switch = [(u["switch"], prefix + _name(c)) for c, _, u, _ in eds if c != code]
        switch.append((ui.get("archive", "지난 호"), archive))
        out[code] = to_html(lt, now, ui, hl, switch)
    return out


def build(out_dir: Path = OUTPUT_DIR, docs: Path = DOCS) -> list[str]:
    docs.mkdir(parents=True, exist_ok=True)
    (docs / ".nojekyll").write_text("", encoding="utf-8")
    issues = []
    for folder in sorted(out_dir.glob("*/feature"), reverse=True):
        date = folder.parent.name
        eds = _issue(folder)
        if not eds:
            continue
        now = datetime.strptime(date, "%Y-%m-%d").replace(hour=9, tzinfo=KST)
        dest = docs / date
        dest.mkdir(exist_ok=True)
        for code, html in _render(eds, now, "", "../archive.html").items():
            (dest / _name(code)).write_text(html, encoding="utf-8")
        if not issues:                                          # 최신 호 한국어판을 사이트 첫 화면으로
            (docs / "index.html").write_text(_render(eds, now, f"{date}/", "archive.html")["ko"], encoding="utf-8")
        issues.append((date, eds))
    names = {c: u["switch"] for c, _, u, _ in (issues[0][1] if issues else [])}
    rows = "".join(
        f'<li style="margin:0 0 18px"><a href="{date}/index.html"><strong>{date}</strong> · {escape(eds[0][1].title)}</a><br>'
        f'<small>{escape(eds[0][1].subtitle)}</small><br><small>'
        + " · ".join(f'<a href="{date}/{_name(c)}">{names.get(c, c)}</a>' for c, *_ in eds)
        + "</small></li>"
        for date, eds in issues)
    (docs / "archive.html").write_text(
        '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>이번 주, 한국 · 지난 호</title></head>'
        '<body style="max-width:640px;margin:40px auto;padding:0 20px;font-family:\'Noto Sans KR\',sans-serif;line-height:1.7">'
        '<p><a href="index.html">← 최신 호</a></p><h1>지난 호</h1>'
        '<p>한국을 자유여행하는 대만·홍콩, 일본, 중국 여행자에게 4주 안에 가 볼 수 있는 행사와 문화 이야기를 매주 보냅니다.</p>'
        f'<ul style="padding-left:18px">{rows or "<li>아직 발행한 호가 없습니다</li>"}</ul></body></html>',
        encoding="utf-8")
    if not issues:
        (docs / "index.html").write_text((docs / "archive.html").read_text(encoding="utf-8"), encoding="utf-8")
    return [d for d, _ in issues]
