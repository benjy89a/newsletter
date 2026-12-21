from newsletter.zh import bare_hangul, paren_korean, simplified_chars, to_taiwan


def test_taiwan_vocabulary():
    assert to_taiwan("信息") == "資訊"
    assert to_taiwan("网络") == "網路"
    assert to_taiwan("出租车") == "計程車"
    assert to_taiwan("质量") == "品質"          # OpenCC는 質量(질량)으로 바꾸므로 보정표가 필요
    assert to_taiwan("地铁") in ("地鐵", "捷運")
    assert to_taiwan("视频") == "影片"


def test_hangul_is_untouched():
    assert to_taiwan("景福宫 (경복궁)") == "景福宮 (경복궁)"


def test_simplified_detection():
    assert simplified_chars("韓國國立中央博物館") == []
    assert simplified_chars("韩国国立中央博物馆") == ["韩", "国", "馆"]


def test_shared_characters_are_not_simplified():
    # 대만에서도 쓰는 글자. 실제 실행에서 群山(군산)을 간체로 잘못 잡았던 사례
    assert simplified_chars("群山 台北 公里 皇后 若干") == []


def test_bare_hangul():
    assert bare_hangul("景福宮 (경복궁) 很美") == []
    assert bare_hangul("景福宮（경복궁）很美") == []          # 전각 괄호도 허용
    assert bare_hangul("搭到 안국역 下車") == ["안국역"]
    assert bare_hangul("請在 Naver 地圖搜尋「정동길」") == []       # 검색어 인용은 허용


def test_quotes_to_parens():
    from newsletter.zh import quotes_to_parens
    assert quotes_to_parens("曹溪寺「조계사」聖誕樹") == "曹溪寺 (조계사)聖誕樹"
    assert quotes_to_parens("請在 Naver 地圖搜尋「정동길」") == "請在 Naver 地圖搜尋「정동길」"
    assert quotes_to_parens("搜尋 「조계사」 前往") == "搜尋 「조계사」 前往"
    assert quotes_to_parens("他說「很好」") == "他說「很好」"            # 한글이 아닌 인용은 건드리지 않는다
    # 검색어를 이어 쓴 두 번째 인용도 검색어다 (추적 실행에서 「서울아트책보고」가 괄호로 바뀐 일이 있었다)
    chained = "在 Naver 地圖搜尋「서울책보고」或「서울아트책보고」確認"
    assert quotes_to_parens(chained) == chained


def test_paren_korean():
    assert paren_korean("景福宮 (경복궁) 與 安國站 (안국역)") == ["경복궁", "안국역"]
    assert paren_korean("N首爾塔 (N)") == []
