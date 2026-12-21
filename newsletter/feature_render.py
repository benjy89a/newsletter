"""글 형식 레터 HTML. 노마드 레터처럼 한 단 글 한 편: 제목 → 질문으로 여는 도입 → 이모지 소제목들 → 마무리 → 한마디.

이메일에서도 깨지지 않게 표 레이아웃 + 인라인 스타일만 쓴다. 강조 표시: ==구절== 형광펜, **단어** 굵게.
"""
from __future__ import annotations

import re
from datetime import datetime
from html import escape

# 강조 표시와 글꼴 (예전 카드 레터 render.py에서 옮겨 옴)
MUTED, MARK = "#6d6b6d", "#fff2b1"
FONT = ("'Noto Sans KR','Noto Sans TC','Apple SD Gothic Neo','Malgun Gothic','Microsoft JhengHei',"
        "'PingFang TC',Arial,Helvetica,sans-serif")
_MARK = re.compile(r"==(.+?)==")
_BOLD = re.compile(r"\*\*(.+?)\*\*")


def rich(text: str) -> str:
    """HTML 이스케이프 후 강조 표시를 스타일로 바꾼다."""
    out = escape(text)
    out = _MARK.sub(lambda m: f'<span style="background-color:{MARK};font-weight:700">{m.group(1)}</span>', out)
    return _BOLD.sub(lambda m: f"<strong>{m.group(1)}</strong>", out)


def plain(text: str) -> str:
    """강조 표시를 지운 순수 텍스트 (제목·목록용)."""
    return escape(_BOLD.sub(r"\1", _MARK.sub(r"\1", text)))


def _img(url: str, alt: str, width: int = 592) -> str:
    if not url:
        return ""
    return (f'<img src="{escape(url)}" alt="{alt}" width="{width}" '
            f'style="display:block;width:100%;max-width:{width}px;height:auto;border:0;border-radius:10px;margin:0 0 16px">')

INK, ACCENT, LINE = "#1f1f1f", "#E8730C", "#ececec"
P = f"margin:0 0 18px;font-size:16px;line-height:1.85;color:{INK};font-family:{FONT}"
SMALL = f"font-size:13px;line-height:1.7;color:{MUTED};font-family:{FONT}"

# 화면 문구. 번역판은 feature_translate.FLANGS의 ui를 넘긴다
KO_UI = {"for_you": "✈️ 여행자에게", "phrase": "🗣 오늘의 한국어 한마디", "meaning": "뜻", "usage": "이럴 때 써요", "read": "원문 보기",
         "sources": "출처", "brand": "이번 주, 한국", "sender": "이번 주, 한국 편집팀", "switch": "한국어", "archive": "지난 호"}


def _row(inner: str, slot: str, pad: str = "0 28px") -> str:
    return f'<tr><td data-slot="{slot}" style="padding:{pad}">{inner}</td></tr>'


def _header(lt, now: datetime, ui: dict, switch: list[tuple[str, str]]) -> str:
    links = " · ".join(f'<a href="{escape(href)}" style="color:{MUTED}">{escape(label)}</a>' for label, href in switch)
    return _row(
        f'<p style="{SMALL};margin:0 0 28px;padding-bottom:14px;border-bottom:1px solid {LINE}">'
        f'<strong style="color:{INK}">{escape(ui["brand"])}</strong> · {now:%Y.%m.%d}'
        + (f'<span style="float:right">{links}</span>' if links else "") + '</p>'
        f'<h1 style="margin:0 0 10px;font-size:28px;line-height:1.4;font-weight:800;color:{INK};font-family:{FONT}">'
        f'{plain(lt.title)}</h1>'
        f'<p style="margin:0 0 28px;font-size:17px;line-height:1.6;color:{MUTED};font-family:{FONT}">'
        f'{plain(lt.subtitle)}</p>', "header", "36px 28px 0")


def _intro(lt) -> str:
    hero = lt.sections[0].image_url if lt.sections else ""
    paras = "".join(f'<p style="{P}">{rich(p)}</p>' for p in lt.intro)
    return _row(_img(hero, plain(lt.title), 584) + paras, "intro")


def _facts(sec, ui: dict) -> str:
    """소제목 끝의 사실 줄. LLM이 아니라 코드가 재료에서 붙인 값."""
    bits = [f'📍 <strong style="color:{INK}">{escape(sec.place)}</strong>']
    if sec.address:
        bits.append(escape(sec.address))
    if sec.period:
        bits.append(f"🗓 {escape(sec.period)}")
    links = (f'<a href="{escape(sec.source_url)}" target="_blank" rel="noopener" '
             f'style="color:{ACCENT};font-weight:700">{escape(ui["read"])}</a>')
    return (f'<p style="{SMALL};margin:4px 0 0;padding:12px 14px;background-color:#fafafa;border-radius:8px">'
            f'{" · ".join(bits)}<br>{links}</p>')


def _section(sec, ui: dict, show_image: bool = True) -> str:
    head = (f'<h2 style="margin:44px 0 16px;font-size:21px;line-height:1.5;font-weight:800;color:{ACCENT};'
            f'font-family:{FONT}">{escape(sec.emoji)} {plain(sec.heading)}</h2>')
    paras = "".join(f'<p style="{P}">{rich(p)}</p>' for p in sec.paragraphs)
    img = _img(sec.image_url, plain(sec.place), 584) if show_image else ""
    return _row(head + img + paras + _for_you(sec, ui) + _facts(sec, ui), "section")


def _for_you(sec, ui: dict) -> str:
    """독자에게 어떤 의미인지 한 줄. 비어 있으면(예전 초안) 싣지 않는다."""
    if not getattr(sec, "for_you", ""):
        return ""
    return (f'<p style="{P};margin:0 0 12px;padding:12px 16px;border-left:4px solid {ACCENT};'
            f'background-color:#fff7ef;border-radius:4px"><strong>{escape(ui.get("for_you", KO_UI["for_you"]))}</strong>'
            f' · {rich(sec.for_you)}</p>')


def _outro(lt) -> str:
    return _row(f'<p style="{P};margin-top:40px;padding-top:24px;border-top:1px solid {LINE}">{rich(lt.outro)}</p>',
                "outro")


def _phrase(lt, ui: dict) -> str:
    ph = lt.phrase
    return _row(
        f'<div style="margin:12px 0 0;padding:22px 24px;background-color:{MARK};border-radius:12px">'
        f'<p style="{SMALL};margin:0 0 8px;font-weight:700;color:{INK}">{escape(ui["phrase"])}</p>'
        f'<p style="margin:0 0 4px;font-size:24px;line-height:1.4;font-weight:800;color:{INK};font-family:{FONT}">'
        f'{escape(ph.korean)}</p>'
        f'<p style="{SMALL};margin:0 0 14px">{escape(ph.romanization)}</p>'
        f'<p style="{P};margin-bottom:8px"><strong>{escape(ui["meaning"])}</strong> · {escape(ph.meaning)}</p>'
        f'<p style="{P};margin:0"><strong>{escape(ui["usage"])}</strong> · {rich(ph.usage)}</p></div>', "phrase")


def _footer(lt, ui: dict) -> str:
    srcs = "".join(f'<li><a href="{escape(s.source_url)}" target="_blank" rel="noopener" style="color:{MUTED}">{escape(s.place)}</a></li>'
                   for s in lt.sections)
    return _row(f'<p style="{SMALL};margin:40px 0 0"><strong>{escape(ui["sources"])}</strong></p>'
                f'<ol style="{SMALL};margin:6px 0 16px;padding-left:20px">{srcs}</ol>'
                f'<p style="{SMALL};margin:0;text-align:center">{escape(ui["sender"])}</p>', "footer", "0 28px 44px")


def to_html(lt, now: datetime, ui: dict | None = None, html_lang: str = "ko",
            switch: list[tuple[str, str]] | None = None) -> str:
    """switch: 다른 언어판 링크 [(이름, 파일)]. 장소·주소는 언어판과 상관없이 한국어 그대로 싣는다(현지에서 보여 줄 이름)."""
    ui = ui or KO_UI
    rows = (_header(lt, now, ui, switch or [])
            + _intro(lt)
            + "".join(_section(s, ui, i > 0) for i, s in enumerate(lt.sections))   # 첫 소제목 사진은 맨 위 대표 사진
            + _outro(lt) + _phrase(lt, ui) + _footer(lt, ui))
    preheader = plain(lt.intro[0] if lt.intro else lt.subtitle)[:90]
    html = (f'<!DOCTYPE html><html lang="{html_lang}"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{plain(lt.title)}</title></head>'
            f'<body style="margin:0;padding:0;background-color:#f4f4f4">'
            f'<div style="display:none;max-height:0;overflow:hidden">{preheader}</div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="background-color:#f4f4f4"><tr><td align="center" style="padding:24px 0">'
            f'<table role="presentation" width="640" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:100%;max-width:640px;background-color:#ffffff;border-radius:12px">{rows}</table>'
            f'</td></tr></table></body></html>')
    # 언어판마다 그 언어 글꼴을 앞에 둔다. 한국어·번체 글꼴만 있으면 간체·일본어 전용 글자가 다른 글꼴로 섞여 보인다
    return html.replace(FONT, ui["font"] + "," + FONT) if ui.get("font") else html
