"""수집기 모음. 모두 list[Candidate]를 돌려준다."""
from __future__ import annotations

import json
from datetime import datetime

from ..config import CACHE_DIR
from ..schema import Candidate
from . import kopis, kto
from .rss import collect_rss


def collect_all(now: datetime) -> tuple[list[Candidate], list[str]]:
    """RSS, (키가 있으면) TourAPI 행사·K-pop 명소, KOPIS K-pop 공연을 모은다. (후보, 실패 메모)를 돌려준다.

    K-pop 재료에는 tags=["kpop"]이 붙는다: KOPIS 공연, 30팀·K-pop 표시가 있는 TourAPI 행사, K-pop 명소.

    KOPIS 판정 기록(공연마다 K-pop인지·누가·왜)은 data/cache/kopis_screen_날짜.json에 남긴다.
    """
    items, failed = collect_rss(now)
    # 한국어판이 본문이므로 행사는 국문 서비스에서만 가져온다 (번체 서비스는 같은 행사가 겹친다)
    rules = kopis.KpopRules.load()
    try:
        items += [kto.tag_kpop(c, rules) for c in kto.collect_festivals(now.date(), "ko")]
    except Exception as exc:
        failed.append(f"TourAPI festival: {type(exc).__name__}")
    try:
        items += kto.collect_kpop_places(rules, "ko")
    except Exception as exc:
        failed.append(f"TourAPI K-pop places: {type(exc).__name__}")
    try:
        shows, record = kopis.collect_kpop(now.date())
        items += shows
        if missing := [r["prfnm"] for r in record if r["kpop"] and not (r.get("detail") and r.get("address"))]:
            failed.append(f"KOPIS 상세·주소 못 가져옴 {len(missing)}건")
        if record:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            (CACHE_DIR / f"kopis_screen_{now:%Y%m%d}.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:
        failed.append(f"KOPIS: {type(exc).__name__}")
    return items, failed

