"""경로, 기간, 소스 목록. 소스를 더하거나 빼려면 이 파일만 고친다."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

OUTPUT_DIR = ROOT / "output"
CACHE_DIR = ROOT / "data" / "cache"

KST = timezone(timedelta(hours=9))
RSS_DAYS = 7            # RSS는 최근 7일 기사
EVENT_DAYS = 30         # API 행사는 오늘 ~ 30일 뒤 시작

USER_AGENT ={"User-Agent": "Mozilla/5.0 (kr-tw-travel-newsletter; practice)"}


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    script: str          # "zh-Hans"(간체) | "ko"


FEEDS = [
    Feed("Korea.net 中文·文化",    "https://chinese.korea.net/koreanet/rss/news/7", "zh-Hans"),
    Feed("Korea.net 中文·美食旅遊", "https://chinese.korea.net/koreanet/rss/news/8", "zh-Hans"),
    Feed("韓聯社 文化體育",         "https://cn.yna.co.kr/RSS/culture-sports.xml",   "zh-Hans"),
    Feed("연합뉴스 문화",           "https://www.yna.co.kr/rss/culture.xml",          "ko"),
]

# 공공데이터포털 인증키(일반 인증키, Decoding). 없으면 한국관광공사 수집기를 건너뛴다
DATA_GO_KR_KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
