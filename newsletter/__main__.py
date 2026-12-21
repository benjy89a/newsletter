"""명령줄 실행.

    python -m newsletter collect        # 수집만 해서 후보 목록 보기 (LLM 호출 없음)
    python -m newsletter models         # 역할별 LLM 공급자·모델 확인
    python -m newsletter feature        # 글 형식 레터: 재료 고르기(코드) → 글 초안 (output/날짜/feature/)
    python -m newsletter feature --reuse-picks   # 오늘 고른 재료로 글만 다시 쓰기
    python -m newsletter feature --reuse-picks --inject-error   # 검수 실험: 틀린 문장을 넣어 걸러지는지 본다
    python -m newsletter feature-translate --draft draft_v1.json   # 글 초안을 일본어·번체·간체로
    python -m newsletter site           # GitHub Pages용 docs/ 만들기 (언어판 HTML + 지난 호 목록)
    python -m newsletter publish        # 오늘 글을 Discord 웹훅으로 (한국어 메시지 1개, 보낼 게 없으면 쉬는 알림)
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime

from .config import KST


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="newsletter")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("collect", help="수집만 하고 후보를 출력")
    sub.add_parser("models", help="역할별 LLM 확인")
    p_feat = sub.add_parser("feature", help="글 형식 레터: collect → materials → choose → write → judge(→ rewrite) → save")
    p_feat.add_argument("--fresh", action="store_true", help="오늘 캐시를 무시하고 다시 수집")
    p_tr = sub.add_parser("feature-translate", help="글 형식 레터 초안을 일본어·번체·간체로 번역")
    p_tr.add_argument("--lang", nargs="*", help="이 언어만 다시 번역 (ja zh-TW zh-CN)")
    p_tr.add_argument("--draft", default="draft.json", help="오늘 feature 폴더의 초안 파일 (예: draft_v1.json)")
    sub.add_parser("site", help="GitHub Pages용 docs/ 폴더를 만든다")
    p_pub = sub.add_parser("publish", help="오늘 글 형식 레터를 Discord 웹훅으로 보낸다")
    p_pub.add_argument("--dry-run", action="store_true", help="보내지 않고 언어별 메시지 크기만 확인")
    p_feat.add_argument("--reuse-picks", action="store_true", help="오늘 고른 재료로 글만 다시 쓰기")
    p_feat.add_argument("--inject-error", action="store_true", help="검수 실험: 소제목 하나에 틀린 문장을 넣는다")
    args = ap.parse_args(argv)
    now = datetime.now(KST)

    if args.cmd == "models":
        from .llm import describe
        print(describe())
        return 0

    if args.cmd == "collect":
        from .sources import collect_all
        items, failed = collect_all(now)
        for c in items:
            print(f"[{c.kind}|{c.source}] {c.published or c.start} {c.title[:60]}")
        print(f"\n{len(items)}건 · 실패 {failed or '없음'}")
        from .config import CACHE_DIR
        screen = CACHE_DIR / f"kopis_screen_{now:%Y%m%d}.json"
        if screen.exists():
            import json
            rec = json.loads(screen.read_text(encoding="utf-8"))
            print(f"KOPIS 대중음악 {len(rec)}건 → K-pop {sum(r['kpop'] for r in rec)}건 · 기록 {screen}")
        return 0

    if args.cmd == "feature-translate":
        from .config import OUTPUT_DIR
        from .feature_translate import write_editions
        from .deps import default_llm
        draft = OUTPUT_DIR / f"{now:%Y-%m-%d}" / "feature" / args.draft
        from .feature_translate import FLANGS
        langs = [l for l in FLANGS if not args.lang or l.code in args.lang]
        log, paths = write_editions(draft, now, default_llm("translate"), langs)
        print("\n".join(log))
        for p in paths:
            print("  →", p)
        return 0 if not any(line.lstrip().startswith("!") for line in log) else 1

    if args.cmd == "site":
        from .site import DOCS, build
        dates = build()
        print(f"docs/ {len(dates)}호: {dates} → {DOCS}")
        return 0

    if args.cmd == "publish":
        from .config import OUTPUT_DIR
        from .discord import editions, payload, publish
        from .feature_translate import render_editions
        folder = OUTPUT_DIR / f"{now:%Y-%m-%d}" / "feature"
        if (folder / "draft.json").exists():
            render_editions(folder, now)                    # 언어 전환 링크를 지금 언어 목록에 맞춘다
        if args.dry_run:
            eds, rest = editions(folder)
            print(f"쉬는 날: {rest}" if rest else "")
            from .discord import PUBLISH_LANGS
            for e in [x for x in eds if x.lang in PUBLISH_LANGS]:
                data = payload(e.letter, e.ui, e.lang)
                size = len(data["content"]) + sum(len(x.get("title", "")) + len(x.get("description", "")) for x in data["embeds"])
                print(f"{e.lang}: 본문 {len(data['content'])}자 · 카드 {len(data['embeds'])}개 · 합계 {size}자"
                      + (f" · 보내지 않음 {e.issues}" if e.issues else ""))
            return 0
        log = publish(folder, now)
        print("\n".join(log))
        return 0 if not any(("실패" in x or "보내지 않음" in x) for x in log) else 1

    if args.cmd == "feature":
        from .feature import FeatureDeps, run_feature
        result = run_feature(now, FeatureDeps(read_cache=not args.fresh), reuse_picks=args.reuse_picks,
                             inject=args.inject_error)
        print("\n".join(result["log"]))
        for p in result.get("outputs", []):
            print("  →", p)
        return 0 if result.get("letter") and not result.get("blocked") else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
