# 이번 주, 한국 — 여행자용 주간 레터 에이전트

한국을 자유여행하는 대만·홍콩, 일본, 중국 여행자에게 앞으로 4주 안에 가 볼 수 있는 행사와 문화 이야기를 매주 보낸다.
독자는 이 소식을 보고 여행 일정에 넣을 곳을 정할 수 있다.

LangGraph로 만든 파이프라인: 수집 → 재료 고르기 → 글쓰기 → 검수 → 번역 → 발행(Discord, GitHub Pages)

- 지난 호: https://benjy89a.github.io/newsletter/
- 소스: TourAPI(한국관광공사 행사·K-pop 명소), KOPIS(공연예술통합전산망 K-pop 공연), RSS(Korea.net, 연합뉴스)

## 실행

```powershell
uv venv --python 3.12; uv pip install -r requirements.txt     # .env.example을 .env로 복사해 키를 넣는다
.venv/Scripts/python.exe -m newsletter feature                 # 수집 → 고르기 → 글쓰기 → 검수 (output/날짜/feature/)
.venv/Scripts/python.exe -m newsletter feature-translate       # 일본어·번체·간체 번역판
.venv/Scripts/python.exe -m newsletter site                    # GitHub Pages용 docs/
.venv/Scripts/python.exe -m newsletter publish                 # Discord 웹훅으로 한국어판 발행
.venv/Scripts/python.exe -m pytest -q                          # 테스트 (네트워크·LLM 없이)
```

검수 실험: `feature --reuse-picks --inject-error` 는 소제목 하나에 일부러 틀린 문장을 넣고 걸러지는지 기록한다.
