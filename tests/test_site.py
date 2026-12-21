"""Pages용 docs/: 언어판 HTML만 복사하고, 발행하지 않은 호는 건너뛴다."""
import json

from newsletter.site import build


def make(out, date, blocked=""):
    f = out / date / "feature"
    f.mkdir(parents=True)
    (f / "draft.json").write_text(json.dumps({"letter": {"title": f"제목{date}", "subtitle": "부제"},
                                              "blocked": blocked}, ensure_ascii=False), encoding="utf-8")
    for name in ("index.html", "index.ja.html", "picks.json", "translations.json"):
        (f / name).write_text("x", encoding="utf-8")


def test_build_copies_html_only_and_lists_issues(tmp_path):
    out, docs = tmp_path / "output", tmp_path / "docs"
    make(out, "2026-12-14")
    make(out, "2026-12-21")
    make(out, "2026-12-28", blocked="소제목 2개")
    assert build(out, docs) == ["2026-12-21", "2026-12-14"]
    assert sorted(p.name for p in (docs / "2026-12-21").iterdir()) == ["index.html", "index.ja.html"]
    assert not (docs / "2026-12-28").exists() and (docs / ".nojekyll").exists()
    index = (docs / "index.html").read_text(encoding="utf-8")
    assert index.index("2026-12-21") < index.index("2026-12-14") and 'href="2026-12-21/index.ja.html"' in index
