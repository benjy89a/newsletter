"""글 형식 레터 번역의 조립·코드 검사·다시 번역 루프. 네트워크·LLM 없이 돈다."""
import json
from datetime import datetime

from newsletter.config import KST
from newsletter.feature import FeatureLetter, LetterSection
from newsletter.feature_translate import (ALL_FLANGS, FLANGS, FeatureText, SectionText, UnsureTerm, glossary_for,
                                          load_glossary, text_issues, traditional_chars, translate_letter,
                                          write_editions)
from newsletter.schema import Phrase, PhraseText

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=KST)
JA, TW, CN = ALL_FLANGS


def ko_letter():
    sec = LetterSection(emoji="🎄", heading="광복로 트리축제는 언제?",
                        paragraphs=["==12월 4일== 점등식으로 시작해요.", "**17시 30분**부터 열려요."],
                        place="광복로 겨울빛 트리축제", address="부산광역시 중구 광복로 72-1", period="2026.12.04 ~ 2027.01.31",
                        source_url="https://example.com/1", image_url="https://img.example.com/1.jpg")
    return FeatureLetter(title="빛의 마법 ✨", subtitle="겨울밤 산책", intro=["어디로 갈까요?", "부산으로 가요."],
                         sections=[sec], outro="즐거운 여행 되세요.",
                         phrase=Phrase(korean="여기 정말 예뻐요!", romanization="Yeogi jeongmal yeppeoyo!",
                                       meaning="여기가 아주 예쁘다는 말", usage="야경을 볼 때 써요."))


def tw_text(**kw):
    sec = SectionText(heading="光復路聖誕樹慶典 (광복로 겨울빛 트리축제) 何時開始？",
                      paragraphs=["==12月4日==點燈儀式開始。", "**17點30分**開放。"])
    base = dict(title="燈光魔法 ✨", subtitle="冬夜散步", intro=["要去哪裡呢？", "一起去釜山吧。"], sections=[sec],
                outro="祝旅途愉快。", phrase=PhraseText(meaning="這裡很漂亮", usage="看夜景時使用。"))
    base.update(kw)
    return FeatureText(**base)


class Script:
    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, system, user, schema):
        self.seen.append(user)
        return self.answers.pop(0)


def test_good_translation_passes_and_keeps_korean_fields():
    ko = ko_letter()
    res = translate_letter(ko, TW, Script([tw_text()]))
    assert res.issues == [] and res.rounds == 1
    sec = res.letter.sections[0]
    assert sec.place == "광복로 겨울빛 트리축제" and sec.address.startswith("부산") and sec.emoji == "🎄"
    assert res.letter.phrase.korean == "여기 정말 예뻐요!" and res.letter.phrase.meaning == "這裡很漂亮"


def test_issues_found():
    bad_sec = SectionText(heading="光復路聖誕樹慶典 何时開始？",                       # 병기 없음, 간체 '时'
                          paragraphs=["12月5日點燈儀式開始。광복로"])                   # 문단 1개, 숫자 5, 형광펜 없음, 괄호 밖 한글
    found = " | ".join(text_issues(tw_text(sections=[bad_sec], intro=["要去哪裡呢？"]), ko_letter(), TW))
    for expected in ["intro 문단 1개", "문단 1개 ≠", "(한글) 병기 없음", "형광펜 0개 ≠ 한국어판 1개",
                     "한국어판에 없는 숫자 ['5']", "빠진 숫자", "괄호 밖 한글 ['광복로']", "간체 글자 时"]:
        assert expected in found, expected


def test_script_checks_for_japanese_and_simplified():
    assert any("가나가 없음" in x for x in text_issues(tw_text(), ko_letter(), JA))
    assert traditional_chars("这里很漂亮，點燈") == ["點", "燈"]
    assert any("번체 글자" in x for x in text_issues(tw_text(), ko_letter(), CN))


def test_retranslates_with_issues_then_stops():
    broken = tw_text(intro=["要去哪裡呢？"])
    llm = Script([broken, tw_text()])
    res = translate_letter(ko_letter(), TW, llm)
    assert res.rounds == 2 and res.issues == [] and "[코드 검사가 찾은 문제" in llm.seen[1]
    llm = Script([broken, broken])
    res = translate_letter(ko_letter(), TW, llm)
    assert res.rounds == 2 and res.issues                                         # 2회 뒤 남은 문제는 기록


def test_write_editions(tmp_path):
    draft = tmp_path / "draft_v1.json"
    draft.write_text(json.dumps({"letter": ko_letter().model_dump(mode="json")}, ensure_ascii=False), encoding="utf-8")
    log, paths = write_editions(draft, NOW, lambda s, u, schema: tw_text(), langs=[TW])
    names = [p.replace("\\", "/").rsplit("/", 1)[-1] for p in paths]
    assert names == ["index_v1.html", "index_v1.zh-TW.html", "translations_v1.json", "unsure_terms_v1.md"]
    zh = (tmp_path / "index_v1.zh-TW.html").read_text(encoding="utf-8")
    ko = (tmp_path / "index_v1.html").read_text(encoding="utf-8")
    assert 'lang="zh-Hant-TW"' in zh and "今日一句韓語" in zh and "여기 정말 예뻐요!" in zh
    assert 'href="index_v1.html"' in zh and 'href="index_v1.zh-TW.html"' in ko
    assert 'href="index_v1.ja.html"' in ko and 'href="index_v1.zh-CN.html"' in zh     # 모든 언어판으로 가는 링크
    write_editions(draft, NOW, lambda s, u, schema: tw_text(), langs=[TW])            # 다시 돌려도 기록은 언어별로 유지
    assert set(json.loads((tmp_path / "translations_v1.json").read_text(encoding="utf-8"))) == {"zh-TW"}
    assert "광복로 겨울빛 트리축제" in zh                                             # 📍 장소는 한국어 그대로


def test_native_korean_counts_may_become_digits():
    ko = ko_letter()
    ko.sections[0].paragraphs[1] = "**17시 30분**부터 하루 다섯 가지 빛이 열려요."
    sec = SectionText(heading="光復路聖誕樹慶典 (광복로 겨울빛 트리축제) 何時開始？",
                      paragraphs=["==12月4日==點燈儀式開始。", "**17點30分**起，1天5種光。"])
    found = " ".join(text_issues(tw_text(sections=[sec]), ko, TW))
    assert "없는 숫자" not in found                                                # 하루→1, 다섯→5 는 괜찮다
    sec.paragraphs[1] = "**17點30分**起，99種光。"
    assert "없는 숫자 ['99']" in " ".join(text_issues(tw_text(sections=[sec]), ko, TW))


GLOSS = {"점등식": {"zh-TW": "點燈儀式", "zh-CN": "点灯仪式", "ja": "点灯式"},
         "스노우쇼": {"zh-TW": "人工降雪秀 (Snow Show)", "zh-CN": "人工降雪秀 (Snow Show)", "ja": "スノーショー"}}


def test_glossary_term_is_required_and_injected():
    ko = ko_letter()                                         # 본문에 '점등식'이 있다, '스노우쇼'는 없다
    assert glossary_for(" ".join(ko.sections[0].paragraphs), "zh-TW", GLOSS) == {"점등식": "點燈儀式"}
    bad = tw_text(sections=[SectionText(heading="光復路聖誕樹慶典 (광복로 겨울빛 트리축제) 何時開始？",
                                        paragraphs=["==12月4日==亮燈典禮開始。", "**17點30分**開放。"])])
    assert any("용어집대로 옮기지 않음 '점등식'" in x for x in text_issues(bad, ko, TW, GLOSS))
    good = tw_text(sections=[SectionText(heading="光復路聖誕樹慶典 (광복로 겨울빛 트리축제) 何時開始？",
                                         paragraphs=["==12月4日==點燈儀式開始。", "**17點30分**開放。"])])
    assert text_issues(good, ko, TW, GLOSS) == []
    llm = Script([good])
    translate_letter(ko, TW, llm, GLOSS)
    # 지시문(system)은 Script가 기록하지 않으므로 system을 직접 받는 가짜 모델로 확인
    seen = {}
    def spy(system, user, schema):
        seen["system"] = system
        return good
    translate_letter(ko, TW, spy, GLOSS)
    assert "- 점등식 → 點燈儀式" in seen["system"] and "人工降雪秀" not in seen["system"]


def test_unsure_terms_are_collected(tmp_path):
    draft = tmp_path / "draft.json"
    draft.write_text(json.dumps({"letter": ko_letter().model_dump(mode="json")}, ensure_ascii=False), encoding="utf-8")
    text = tw_text(unsure=[UnsureTerm(korean="모루", used="毛根", note="공예 재료 이름이 맞는지 모름"),
                           UnsureTerm(korean="점등식", used="點燈儀式", note="용어집에 있음")])
    log, paths = write_editions(draft, NOW, lambda s, u, schema: text, langs=[TW])
    rec = json.loads((tmp_path / "translations.json").read_text(encoding="utf-8"))["zh-TW"]
    assert [u["korean"] for u in rec["unsure"]] == ["모루"]                  # 용어집에 있는 말은 뺀다
    md = (tmp_path / "unsure_terms.md").read_text(encoding="utf-8")
    assert "| 모루 |" in md and "毛根" in md and any("모르는 말 1개" in x for x in log)


def test_real_glossary_survives_script_fixers():
    """용어집 번역이 번체·간체 보정(OpenCC)을 거쳐도 그대로여야 검사가 맞는다."""
    for ko_term, row in load_glossary().items():
        for lang in ALL_FLANGS:
            assert lang.fix(row[lang.code]) == row[lang.code], (ko_term, lang.code)
            assert lang.script(row[lang.code]) == [] or lang.code == "ja", (ko_term, lang.code)


def test_active_languages():
    assert [l.code for l in FLANGS] == ["ja", "zh-TW", "zh-CN"]
