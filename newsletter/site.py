"""GitHub Pages용 docs/ 폴더를 만든다. `python -m newsletter site`

output/날짜/feature/의 언어판 HTML(index.html, index.{lang}.html)만 docs/날짜/로 복사하고,
docs/index.html에 지난 호 목록을 쓴다. 실행 기록(picks·draft·translations JSON)은 올리지 않는다.
발행하지 않은 호(blocked)나 글이 없는 날은 건너뛴다.
Discord 메시지의 '웹에서 전체 글 보기' 링크(LETTER_BASE_URL/날짜/index.html)가 이 구조를 가리킨다.
"""
from __future__ import annotations

import json
import shutil
from html import escape
from pathlib import Path

from .config import OUTPUT_DIR, ROOT

DOCS = ROOT / "docs"
NAMES = {"": "한국어", "ja": "日本語", "zh-TW": "繁體中文", "zh-CN": "简体中文"}


def build(out_dir: Path = OUTPUT_DIR, docs: Path = DOCS) -> list[str]:
    docs.mkdir(parents=True, exist_ok=True)
    (docs / ".nojekyll").write_text("", encoding="utf-8")       # 밑줄 파일도 그대로 내보낸다
    issues = []
    for folder in sorted(out_dir.glob("*/feature"), reverse=True):
        date = folder.parent.name
        draft = folder / "draft.json"
        if not draft.exists() or not (folder / "index.html").exists():
            continue
        d = json.loads(draft.read_text(encoding="utf-8"))
        if d.get("blocked"):
            continue
        dest = docs / date
        dest.mkdir(exist_ok=True)
        langs = []
        for code in NAMES:
            src = folder / (f"index.{code}.html" if code else "index.html")
            if src.exists():
                shutil.copy2(src, dest / src.name)
                langs.append((code, src.name))
        issues.append((date, d["letter"]["title"], d["letter"]["subtitle"], langs))
    rows = "".join(
        f'<li><a href="{date}/index.html"><strong>{date}</strong> · {escape(title)}</a><br>'
        f'<small>{escape(sub)}</small><br><small>'
        + " · ".join(f'<a href="{date}/{name}">{NAMES[code]}</a>' for code, name in langs)
        + "</small></li>"
        for date, title, sub, langs in issues)
    (docs / "index.html").write_text(
        '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>이번 주, 한국 · 지난 호</title></head>'
        '<body style="max-width:640px;margin:40px auto;padding:0 20px;font-family:\'Noto Sans KR\',sans-serif;line-height:1.7">'
        '<h1>이번 주, 한국</h1><p>한국을 자유여행하는 대만·홍콩, 일본, 중국 여행자에게 4주 안에 가 볼 수 있는 행사와 문화 이야기를 매주 보냅니다.</p>'
        f'<ul style="padding-left:18px">{rows or "<li>아직 발행한 호가 없습니다</li>"}</ul></body></html>',
        encoding="utf-8")
    return [d for d, *_ in issues]
