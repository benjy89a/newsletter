"""글 형식 레터를 Discord 웹훅으로 보낸다. `python -m newsletter publish`

- 언어마다 메시지 1개: 본문(제목·부제·도입) + 소제목마다 카드(embed: 소제목, 여행자에게, 장소·주소·기간, 원문 링크, 사진)
  + 한국어 한마디 카드. HTML 파일은 붙이지 않는다(Discord는 HTML을 그리지 못하고 내려받기만 된다).
- 웹 주소(LETTER_BASE_URL, 예: GitHub Pages)가 있으면 본문에 '전체 글 보기' 링크를 단다: {주소}/{날짜}/index.html
- 보내는 언어: PUBLISH_LANGS(지금은 한국어만, 2026-12-21 결정: 4개 언어가 다 오면 너무 길다).
  번역 코드 검사 문제가 남은 언어는 보내지 않고 기록한다.
- 보낼 게 없는 날(초안 없음, 검수 뒤 소제목 부족 = blocked): 쉬어 간다는 짧은 알림 하나만 보낸다.
- 웹훅 주소는 비밀이다: 로그·오류·기록 어디에도 찍지 않는다(DiscordError는 주소를 지운 메시지만 남긴다).
- 결과는 output/날짜/feature/publish.json.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import requests

from .feature import FeatureLetter

CONTENT_MAX, TITLE_MAX, DESC_MAX, FOOTER_MAX = 2000, 256, 4096, 2048
COLOR = 0xE8730C
LANG_NAMES = {"ko": "한국어", "ja": "日本語", "zh-TW": "繁體中文", "zh-CN": "简体中文"}
PUBLISH_LANGS = ("ko",)
WEB_LABEL = {"ko": "🌐 웹에서 전체 글 보기", "ja": "🌐 ウェブで全文を見る", "zh-TW": "🌐 在網頁閱讀全文", "zh-CN": "🌐 在网页阅读全文"}
REST = {"ko": "이번 주는 검수를 통과한 소식이 모자라 쉬어 갑니다. 다음 주에 만나요!"}


class DiscordError(RuntimeError):
    pass


def _hide(text: str, url: str) -> str:
    text = text.replace(url, "***") if url else text
    return re.sub(r"https://(?:discord|discordapp)\.com/api/webhooks/\S+", "***", text)


def md(text: str) -> str:
    """레터 강조 표시를 Discord 마크다운으로: ==구절== → **구절** (굵게는 그대로)."""
    return re.sub(r"==(.+?)==", r"**\1**", text)


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def web_url(base: str, now: datetime, lang: str) -> str:
    if not base:
        return ""
    name = "index.html" if lang == "ko" else f"index.{lang}.html"
    return f"{base.rstrip('/')}/{now:%Y-%m-%d}/{name}"


def payload(lt: FeatureLetter, ui: dict, lang: str, link: str = "") -> dict:
    head = [f"## {md(lt.title)}", f"*{md(lt.subtitle)}*", "", *(md(p) for p in lt.intro)]
    if link:
        head += ["", f"**[{WEB_LABEL.get(lang, WEB_LABEL['ko'])}]({link})**"]
    content = _cut(f"`{LANG_NAMES.get(lang, lang)}`\n" + "\n".join(head), CONTENT_MAX)
    embeds = []
    for s in lt.sections:
        facts = [f"📍 **{s.place}**" + (f" · {s.address}" if s.address else "")]
        if s.period:
            facts.append(f"🗓 {s.period}")
        desc = (f"**{ui['for_you']}** · {md(s.for_you)}\n\n" if s.for_you else "") + "\n".join(facts)
        e = {"title": _cut(f"{s.emoji} {s.heading}", TITLE_MAX), "description": _cut(desc, DESC_MAX),
             "color": COLOR}
        if s.source_url.startswith("http"):
            e["url"] = s.source_url
        if s.image_url.startswith("http"):
            e["image"] = {"url": s.image_url}
        embeds.append(e)
    ph = lt.phrase
    embeds.append({"title": _cut(f"{ui['phrase']}: {ph.korean}", TITLE_MAX), "color": COLOR,
                   "description": _cut(f"*{ph.romanization}*\n**{ui['meaning']}** · {md(ph.meaning)}\n"
                                       f"**{ui['usage']}** · {md(ph.usage)}", DESC_MAX),
                   "footer": {"text": _cut(md(lt.outro), FOOTER_MAX)}})
    return {"content": content, "embeds": embeds[:10], "allowed_mentions": {"parse": []}}


Post = Callable[[str, dict, Path | None], int]


def _post(url: str, data: dict, file: Path | None) -> int:
    """웹훅에 보낸다. 429면 retry_after만큼 기다려 한 번 더. 실패하면 주소를 지운 DiscordError."""
    for attempt in range(2):
        try:
            if file:
                with open(file, "rb") as fh:
                    r = requests.post(url, params={"wait": "true"}, timeout=30,
                                      data={"payload_json": json.dumps(data, ensure_ascii=False)},
                                      files={"files[0]": (file.name, fh, "text/html")})
            else:
                r = requests.post(url, params={"wait": "true"}, json=data, timeout=30)
        except requests.RequestException as e:
            raise DiscordError(_hide(f"전송 실패: {type(e).__name__}: {e}", url)) from None
        if r.status_code == 429 and attempt == 0:
            time.sleep(float(r.json().get("retry_after", 1)))
            continue
        if r.status_code >= 400:
            raise DiscordError(_hide(f"Discord 응답 {r.status_code}: {r.text[:300]}", url))
        return r.status_code
    raise DiscordError("Discord 응답 429가 계속됨")


@dataclass
class Edition:
    lang: str
    letter: FeatureLetter
    ui: dict
    html: Path | None
    issues: list[str]


def editions(folder: Path) -> tuple[list[Edition], str]:
    """(보낼 후보 언어판들, 쉬는 이유). 쉬는 이유가 있으면 언어판은 비어 있다."""
    from .feature_render import KO_UI
    from .feature_translate import FLANGS

    dpath = folder / "draft.json"
    if not dpath.exists():
        return [], "이번 호 글 초안이 없음(재료가 모자람)"
    d = json.loads(dpath.read_text(encoding="utf-8"))
    if d.get("blocked"):
        return [], d["blocked"]
    out = [Edition("ko", FeatureLetter.model_validate(d["letter"]), KO_UI, folder / "index.html", [])]
    tpath = folder / "translations.json"
    rec = json.loads(tpath.read_text(encoding="utf-8")) if tpath.exists() else {}
    for lang in FLANGS:
        r = rec.get(lang.code)
        if not r:
            out.append(Edition(lang.code, out[0].letter, lang.ui, None, ["번역판이 없음"]))
            continue
        out.append(Edition(lang.code, FeatureLetter.model_validate(r["letter"]), lang.ui,
                           folder / f"index.{lang.code}.html", r.get("issues", [])))
    return out, ""


def publish(folder: Path, now: datetime, url: str | None = None, post: Post = _post,
            langs: tuple[str, ...] = PUBLISH_LANGS, base: str | None = None) -> list[str]:
    """보내고 로그 줄을 돌려준다. 기록은 folder/publish.json (웹훅 주소는 남기지 않는다)."""
    url = url if url is not None else os.getenv("DISCORD_WEBHOOK_URL", "")
    base = base if base is not None else os.getenv("LETTER_BASE_URL", "")
    log, record = [], {"at": now.isoformat(), "sent": [], "skipped": [], "rest": ""}
    if not url:
        log.append("⑧ publish    웹훅 주소(DISCORD_WEBHOOK_URL)가 없어 보내지 않음")
        record["skipped"].append({"lang": "*", "reason": "웹훅 주소 없음"})
    else:
        eds, rest = editions(folder)
        if rest:
            text = f"**{now:%Y.%m.%d}** · {REST['ko']}\n-# 이유: {rest}"
            status = post(url, {"content": text, "allowed_mentions": {"parse": []}}, None)
            record["rest"] = rest
            log.append(f"⑧ publish    보낼 게 없는 날 → 쉬어 간다는 알림 보냄 ({status}) · 이유: {rest}")
        for e in eds:
            if e.lang not in langs:
                continue
            if e.issues:
                record["skipped"].append({"lang": e.lang, "reason": e.issues})
                log.append(f"⑧ publish    {e.lang} 보내지 않음 · 남은 문제 {len(e.issues)}건")
                continue
            link = web_url(base, now, e.lang)
            try:
                status = post(url, payload(e.letter, e.ui, e.lang, link), None)
            except DiscordError as err:
                record["skipped"].append({"lang": e.lang, "reason": str(err)})
                log.append(f"⑧ publish    {e.lang} 실패 · {err}")
                continue
            record["sent"].append({"lang": e.lang, "status": status, "sections": len(e.letter.sections),
                                   "web": link})
            log.append(f"⑧ publish    {e.lang} 보냄 ({status}) · 카드 {len(e.letter.sections) + 1}개"
                       + (f" · 링크 {link}" if link else " · 웹 링크 없음(LETTER_BASE_URL 비어 있음)"))
    (folder / "publish.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return [_hide(x, url or "") for x in log]
