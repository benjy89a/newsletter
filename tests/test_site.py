"""Pages용 docs/: 첫 화면은 최신 호 한국어판, 지난 호는 archive.html. 발행하지 않은 호는 건너뛴다."""
import json

from newsletter.feature import FeatureLetter, LetterSection
from newsletter.schema import Phrase
from newsletter.site import build


def letter(title):
    sec = LetterSection(emoji="✨", heading="소제목", paragraphs=["본문이에요."], for_you="저녁에 가요.", place="행사",
                        address="부산", period="", source_url="https://example.com", image_url="")
    return FeatureLetter(title=title, subtitle="부제", intro=["어디 갈까요?"], sections=[sec], outro="안녕",
                         phrase=Phrase(korean="예뻐요", romanization="yeppeoyo", meaning="예쁘다", usage="사진"))


def make(out, date, blocked=""):
    f = out / date / "feature"
    f.mkdir(parents=True)
    lt = letter(f"제목{date}").model_dump(mode="json")
    (f / "draft.json").write_text(json.dumps({"letter": lt, "blocked": blocked}, ensure_ascii=False), encoding="utf-8")
    (f / "translations.json").write_text(json.dumps({"ja": {"letter": lt}}, ensure_ascii=False), encoding="utf-8")
    (f / "picks.json").write_text("{}", encoding="utf-8")


def test_latest_issue_is_front_page_and_archive_lists_all(tmp_path):
    out, docs = tmp_path / "output", tmp_path / "docs"
    make(out, "2026-12-14")
    make(out, "2026-12-21")
    make(out, "2026-12-28", blocked="소제목 2개")
    assert build(out, docs) == ["2026-12-21", "2026-12-14"]
    assert sorted(p.name for p in (docs / "2026-12-21").iterdir()) == ["index.html", "index.ja.html"]   # 기록 JSON은 없음
    assert not (docs / "2026-12-28").exists() and (docs / ".nojekyll").exists()
    front = (docs / "index.html").read_text(encoding="utf-8")
    assert "제목2026-12-21" in front                                        # 첫 화면 = 최신 호
    assert 'href="2026-12-21/index.ja.html"' in front and 'href="archive.html"' in front
    page = (docs / "2026-12-14" / "index.ja.html").read_text(encoding="utf-8")
    assert 'href="index.html"' in page and 'href="../archive.html"' in page and "バックナンバー" in page
    archive = (docs / "archive.html").read_text(encoding="utf-8")
    assert archive.index("2026-12-21") < archive.index("2026-12-14") and 'href="2026-12-14/index.ja.html"' in archive
    assert 'href="index.html">← 최신 호' in archive
