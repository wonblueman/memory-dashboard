"""버전 1 — 사용자 정의 분류 (실데이터만).

선행: 주가, 소비심리, 美 장단기 금리차  (PMI는 무료 소스 없어 제외)
동행: 산업생산, 소매판매(美), 설비가동률, 수출  (한국 소매·세계교역량 제외)
후행: 실업률, 임금, GDP, 주당노동시간   ← 주당노동시간을 후행에 둠

제외(무료 API 없음/별도 작업 필요):
  us_pmi(ISM 유료), kr_pmi(S&P 유료·BSI로 대체가능), world_trade(CPB 무API),
  kr_retail_sales(전체지수는 KOSIS), kr_inventory_cycle(계산 필요)
ECOS series 형식: "통계표코드/항목코드[/항목2/항목3]"
"""
from core import Indicator, VERIFY

REGISTRY: list[Indicator] = [
    # 선행 ───────────────────────────────
    Indicator("us_yield_10y2y", "leading", "US", "fred", "T10Y2Y", "D", "A"),
    Indicator("us_yield_10y3m", "leading", "US", "fred", "T10Y3M", "D", "A"),
    Indicator("kr_kospi", "leading", "KR", "market", "^KS11", "D", "A", weight=1.15),  # A안: 리드2개월·상관0.587
    Indicator("us_sp500", "leading", "US", "fred", "SP500", "D", "A"),
    Indicator("us_pmi", "leading", "US", "fred", "GACDISA066MSFRBNY+GACDFSA066MSFRBPHI", "M", "B", release_day=17),
    Indicator("us_sentiment", "leading", "US", "fred", "UMCSENT", "M", "B", release_day=12),
    Indicator("kr_consumer_sentiment", "leading", "KR", "ecos", "511Y002/FME", "M", "B", release_day=25, weight=0.90),  # A안: 상관0.361
    Indicator("kr_pmi", "leading", "KR", "ecos", "512Y013/C0000/AA", "M", "B", release_day=30, weight=0.95),  # A안: 상관0.402 / 제조업 업황실적BSI

    # 동행 ───────────────────────────────
    Indicator("kr_industrial_production", "coincident", "KR", "ecos", "901Y033/A00/2", "M", "B", release_day=28),
    Indicator("us_industrial_production", "coincident", "US", "fred", "INDPRO", "M", "B", release_day=15),
    Indicator("us_retail_sales", "coincident", "US", "fred", "RSAFS", "M", "B", release_day=15),
    Indicator("kr_cap_util", "coincident", "KR", "ecos", "901Y025/I31A", "M", "B", release_day=28),
    Indicator("us_cap_util", "coincident", "US", "fred", "TCU", "M", "B", release_day=15),
    Indicator("kr_exports", "coincident", "KR", "ecos", "901Y118/T002", "M", "B", release_day=15, yoy=True),
    Indicator("us_trade", "coincident", "US", "fred", "BOPTEXP+BOPTIMP", "M", "B", release_day=5),

    # 후행 ───────────────────────────────
    Indicator("kr_unemployment", "lagging", "KR", "ecos", "902Y021/KOR", "M", "B", release_day=15, inverted=True),
    Indicator("us_unemployment", "lagging", "US", "fred", "UNRATE", "M", "B", release_day=5, inverted=True),
    Indicator("kr_wage", "lagging", "KR", "ecos", "901Y052/A/I72BI/1", "M", "B", release_day=28, yoy=True),
    Indicator("us_wage", "lagging", "US", "fred", "AHETPI", "M", "B", release_day=5),
    Indicator("kr_gdp", "lagging", "KR", "ecos", "200Y108/10601", "Q", "B", release_day=25),
    Indicator("us_gdp", "lagging", "US", "fred", "GDPC1", "Q", "B", release_day=28),
    Indicator("kr_hours", "lagging", "KR", "ecos", "901Y052/A/I72BD/1", "M", "B", release_day=28, yoy=True),
    Indicator("us_hours", "lagging", "US", "fred", "AWHMAN", "M", "B", release_day=15),
    # 벤치마크 (한국은행 공식 지수 — 판정엔 미사용, 검증용) ──────────
    Indicator("kr_coin_cyclical", "benchmark", "KR", "ecos", "901Y067/I16D", "M", "B", release_day=28),
    Indicator("kr_lead_cyclical", "benchmark", "KR", "ecos", "901Y067/I16E", "M", "B", release_day=28),
    Indicator("us_coin_activity", "benchmark", "US", "fred", "CFNAI", "M", "B", release_day=25,
              note="시카고연준 경기활동지수. 0=추세성장 — 미국 검증용"),
]
