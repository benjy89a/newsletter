from datetime import datetime

from newsletter.config import KST, Feed
from newsletter.sources.rss import entry_to_candidate, parse_when


def test_rfc822_keeps_zone():
    assert parse_when("Fri, 18 Dec 2026 11:07:22 +0900") == datetime(2026, 12, 18, 11, 7, 22, tzinfo=KST)


def test_korea_net_format_is_kst():
    assert parse_when("2026-12-17 10:20:00.0") == datetime(2026, 12, 17, 10, 20, tzinfo=KST)


def test_unknown_date():
    assert parse_when("") is None
    assert parse_when("어제") is None


def test_simplified_feed_becomes_traditional():
    feed = Feed("test", "https://example.com/rss", "zh-Hans")
    c = entry_to_candidate(feed, {"title": "韩国国立中央博物馆", "summary": "<p>参观人数&ldquo;创新高&rdquo;</p>",
                                  "link": "https://example.com/a", "published": "2026-12-17 10:20:00.0"})
    assert c.lang == "zh-TW"
    assert c.title == "韓國國立中央博物館"
    assert "<p>" not in c.summary and "參觀" in c.summary
