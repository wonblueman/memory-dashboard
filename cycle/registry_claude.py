"""버전 2 — Claude 추천 분류 (실데이터만).

사용자 버전 대비:
  · 주당노동시간(us_hours, kr_hours): 후행 → 선행
  · 선행 보강: us_building_permits(건설허가), us_new_orders(신규수주)
  · GDP: 발표 시차로 '확인' 역할 → 후행 유지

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
    Indicator("kr_kospi", "leading", "KR", "market", "^KS11", "D", "A"),
    Indicator("us_sp500", "leading", "US", "fred", "SP500", "D", "A"),
    Indicator("us_pmi", "leading", "US", "fred", "GACDISA066MSFRBNY+GACDFSA066MSFRBPHI", "M", "B", release_day=17),
    Indicator("us_sentiment", "leading", "US", "fred", "UMCSENT", "M", "B", release_day=12),
    Indicator("kr_consumer_sentiment", "leading", "KR", "ecos", "511Y002/FME", "M", "B", release_day=25),
    Indicator("kr_pmi", "leading", "KR", "ecos", "512Y013/C0000/AA", "M", "B", release_day=30),  # 제조업 업황실적BSI
    Indicator("us_hours", "leading", "US", "fred", "AWHMAN", "M", "B", release_day=15,
              note="후행→선행 이동 (LEI 1번 구성요소)"),
    Indicator("kr_hours", "leading", "KR", "ecos", "901Y052/A/I72BD/1", "M", "B", release_day=28, yoy=True,
              note="후행→선행 이동"),
    Indicator("kr_term_spread", "leading", "KR", "ecos_spread", "721Y001/5050000|721Y001/5030000", "M", "A",
              note="C안: 장단기 금리차 = 국고채10년 − 국고채1년 (월별)"),
    Indicator("us_building_permits", "leading", "US", "fred", "PERMIT", "M", "B", release_day=17,
              note="건설허가, LEI 구성요소"),
    Indicator("us_new_orders", "leading", "US", "fred", "NEWORDER", "M", "B", release_day=26,
              note="핵심 자본재 신규수주, LEI 구성요소"),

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
    # 벤치마크 (한국은행 공식 지수 — 판정엔 미사용, 검증용) ──────────
    Indicator("kr_coin_cyclical", "benchmark", "KR", "ecos", "901Y067/I16D", "M", "B", release_day=28),
    Indicator("kr_lead_cyclical", "benchmark", "KR", "ecos", "901Y067/I16E", "M", "B", release_day=28),
    Indicator("us_coin_activity", "benchmark", "US", "fred", "CFNAI", "M", "B", release_day=25,
              note="시카고연준 경기활동지수. 0=추세성장 — 미국 검증용"),
]
