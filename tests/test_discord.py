"""Discord 발행: 네트워크 없이 가짜 전송으로 확인한다."""
import json
from datetime import datetime

import pytest
import requests

from newsletter import discord
from newsletter.config import KST
from newsletter.discord import DiscordError, md, payload, publish
from newsletter.feature import FeatureLetter, LetterSection
from newsletter.feature_render import KO_UI
from newsletter.schema import Phrase

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=KST)
URL = "https://discord.com/api/webhooks/123/SECRET-TOKEN"


def letter(n=3):
    secs = [LetterSection(emoji="✨", heading=f"소제목{i}", paragraphs=["==핵심==이에요."], for_you="저녁에 가요.",
                          place=f"행사{i}", address="부산광역시 중구", period="2026.12.04 ~ 2027.01.31",
                          source_url=f"https://example.com/{i}", image_url=f"https://img.example.com/{i}.jpg")
            for i in range(n)]
    return FeatureLetter(title="이번 주 가 볼 곳", subtitle="부산", intro=["어디 갈까요? ==부산==이에요."], sections=secs,
                         outro="좋은 여행 되세요.",
                         phrase=Phrase(korean="여기 예뻐요", romanization="yeogi yeppeoyo", meaning="예쁘다", usage="사진 찍을 때"))


def write_folder(tmp_path, blocked="", tr_issues=None, draft=True):
    if draft:
        (tmp_path / "draft.json").write_text(json.dumps({"letter": letter().model_dump(mode="json"),
                                                         "blocked": blocked}, ensure_ascii=False), encoding="utf-8")
        (tmp_path / "index.html").write_text("<html>ko</html>", encoding="utf-8")
    rec = {}
    for code in ("ja", "zh-TW", "zh-CN"):
        rec[code] = {"letter": letter().model_dump(mode="json"), "issues": (tr_issues or {}).get(code, [])}
        (tmp_path / f"index.{code}.html").write_text("<html></html>", encoding="utf-8")
    (tmp_path / "translations.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return tmp_path


class FakePost:
    def __init__(self, fail=()):
        self.sent, self.fail = [], fail

    def __call__(self, url, data, file):
        lang = data["content"].split("`")[1] if data["content"].startswith("`") else "rest"
        if lang in self.fail:
            raise DiscordError("Discord 응답 400: bad")
        self.sent.append((data, file))
        return 200


def test_payload_cards_and_markdown():
    data = payload(letter(), KO_UI, "ko")
    assert data["content"].startswith("`한국어`") and "**부산**" in data["content"] and "==" not in data["content"]
    assert len(data["embeds"]) == 4                                         # 소제목 3 + 한마디 1
    e = data["embeds"][0]
    assert e["url"] == "https://example.com/0" and e["image"]["url"] == "https://img.example.com/0.jpg"
    assert "✈️ 여행자에게" in e["description"] and "📍 **행사0**" in e["description"]
    assert data["allowed_mentions"] == {"parse": []}                        # @everyone 같은 멘션을 막는다
    assert md("==a== **b**") == "**a** **b**"


def test_publish_sends_korean_only_without_attachment(tmp_path):
    post = FakePost()
    log = publish(write_folder(tmp_path), NOW, URL, post, base="")
    assert [d["content"].split("`")[1] for d, _ in post.sent] == ["한국어"]
    assert post.sent[0][1] is None                                          # HTML 파일은 붙이지 않는다
    assert "웹에서" not in post.sent[0][0]["content"] and "웹 링크 없음" in log[0]
    rec = json.loads((tmp_path / "publish.json").read_text(encoding="utf-8"))
    assert len(rec["sent"]) == 1 and rec["skipped"] == [] and rec["rest"] == ""
    assert "SECRET" not in (tmp_path / "publish.json").read_text(encoding="utf-8") and "SECRET" not in " ".join(log)


def test_web_link_when_base_url_set(tmp_path):
    post = FakePost()
    publish(write_folder(tmp_path), NOW, URL, post, base="https://me.github.io/letter/")
    assert "[🌐 웹에서 전체 글 보기](https://me.github.io/letter/2026-12-21/index.html)" in post.sent[0][0]["content"]


def test_language_with_translation_issues_is_held_back(tmp_path):
    post = FakePost()
    langs = ("ko", "ja", "zh-TW", "zh-CN")
    log = publish(write_folder(tmp_path, tr_issues={"ja": ["가나가 없음"]}), NOW, URL, post, langs=langs, base="")
    assert "日本語" not in " ".join(d["content"] for d, _ in post.sent) and len(post.sent) == 3
    assert any("ja 보내지 않음" in x for x in log)


@pytest.mark.parametrize("blocked,draft", [("검수를 통과한 소제목 2개 (최소 3)", True), ("", False)])
def test_nothing_to_send_posts_rest_notice(tmp_path, blocked, draft):
    post = FakePost()
    log = publish(write_folder(tmp_path, blocked=blocked, draft=draft), NOW, URL, post)
    assert len(post.sent) == 1 and "쉬어 갑니다" in post.sent[0][0]["content"] and post.sent[0][1] is None
    assert any("보낼 게 없는 날" in x for x in log)


def test_no_webhook_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    post = FakePost()
    log = publish(write_folder(tmp_path), NOW, None, post)
    assert post.sent == [] and "웹훅 주소" in log[0]


def test_failure_message_hides_webhook(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError(f"Max retries exceeded with url: {URL}?wait=true")
    monkeypatch.setattr(discord.requests, "post", boom)
    log = publish(write_folder(tmp_path), NOW, URL)
    text = " ".join(log) + (tmp_path / "publish.json").read_text(encoding="utf-8")
    assert "ko 실패" in text and "SECRET" not in text and "webhooks/123" not in text


def test_http_error_hides_webhook(monkeypatch):
    class R:
        status_code, text = 404, f"Unknown Webhook {URL}"
    monkeypatch.setattr(discord.requests, "post", lambda *a, **k: R())
    with pytest.raises(DiscordError) as e:
        discord._post(URL, {"content": "x"}, None)
    assert "SECRET" not in str(e.value) and "404" in str(e.value)
