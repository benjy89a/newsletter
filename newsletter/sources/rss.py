"""RSS 수집기. 간체 피드는 여기서 대만 번체로 바꿔서 내보낸다."""
from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

import feedparser
import requests

from ..config import FEEDS, KST, RSS_DAYS, USER_AGENT, Feed
from ..schema import Candidate
from ..zh import to_taiwan

_TAG = re.compile(r"<[^>]+>")
_ISO_LIKE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", text or ""))).strip()


def parse_when(raw: str) -> datetime | None:
    """RSS 날짜 문자열을 시간대가 붙은 datetime으로.

    - RFC 822('Fri, 18 Dec 2026 11:07:22 +0900'): 적힌 시간대 그대로
    - Korea.net('2026-12-17 10:20:00.0'): 시간대가 없으므로 한국 시간으로 본다
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=KST)
    except (TypeError, ValueError):
        pass
    m = _ISO_LIKE.match(raw)
    if m:
        y, mo, d, h, mi = map(int, m.groups())
        return datetime(y, mo, d, h, mi, tzinfo=KST)
    return None


_IMG = re.compile(r"<img[^>]+src=[\"']([^\"']+)")


def entry_image(entry) -> str:
    """피드가 주는 대표 이미지. media:content → media:thumbnail → enclosure → 본문 <img> 순서."""
    for key in ("media_content", "media_thumbnail"):
        for m in entry.get(key) or []:
            if m.get("url"):
                return m["url"]
    for link in entry.get("links") or []:
        if link.get("rel") == "enclosure" and "image" in link.get("type", "image"):
            return link.get("href", "")
    body = entry.get("summary", "") + "".join(c.get("value", "") for c in entry.get("content") or [])
    m = _IMG.search(body)
    return m.group(1) if m else ""


def entry_to_candidate(feed: Feed, entry) -> Candidate:
    title, summary = clean(entry.get("title", "")), clean(entry.get("summary", ""))
    lang = "ko"
    if feed.script == "zh-Hans":
        title, summary, lang = to_taiwan(title), to_taiwan(summary), "zh-TW"
    link = entry.get("link", "")
    return Candidate(
        id=f"rss:{hashlib.md5(link.encode()).hexdigest()[:10]}",
        kind="article", source=feed.name, lang=lang,
        title=title, summary=summary[:800], url=link,
        published=parse_when(entry.get("published", "")),
        image=entry_image(entry),
    )


def fetch_feed(feed: Feed, now: datetime, days: int = RSS_DAYS) -> list[Candidate]:
    resp = requests.get(feed.url, headers=USER_AGENT, timeout=20)
    resp.raise_for_status()
    cutoff = now - timedelta(days=days)
    out = []
    for entry in feedparser.parse(resp.content).entries:
        c = entry_to_candidate(feed, entry)
        if c.published and c.published >= cutoff and c.url:
            out.append(c)
    return out


def collect_rss(now: datetime) -> tuple[list[Candidate], list[str]]:
    """모든 피드를 읽는다. 실패한 피드는 건너뛰고 (이름: 오류)를 돌려준다."""
    items, failed = [], []
    for feed in FEEDS:
        try:
            items += fetch_feed(feed, now)
        except Exception as exc:          # 한 곳이 죽어도 나머지는 계속
            failed.append(f"{feed.name}: {type(exc).__name__}")
    return items, failed
