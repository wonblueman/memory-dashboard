"""공통 코어 — 데이터 모델 / 날짜 유틸 / 저장소.

pipeline.py(수집)와 judge.py(판정), 두 레지스트리가 공유한다.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Optional

VERIFY = "⚠"  # 코드/엔드포인트 미확정 표시. series에 들어있으면 mock으로 빠진다.

# 지표 한글 라벨 (대시보드 표시용). id → 한글명.
LABELS = {
    "us_yield_10y2y": "미국 장단기금리차(10Y-2Y)",
    "us_yield_10y3m": "미국 장단기금리차(10Y-3M)",
    "kr_kospi": "코스피",
    "us_sentiment": "미국 소비심리(U.Mich)",
    "kr_consumer_sentiment": "한국 소비심리(CCSI)",
    "us_pmi": "미국 PMI(ISM 제조업)",
    "kr_pmi": "한국 제조업 업황BSI(한은)",
    "us_hours": "미국 주당노동시간(제조업)",
    "kr_hours": "한국 주당노동시간",
    "us_building_permits": "미국 건설허가",
    "us_new_orders": "미국 신규수주(핵심자본재)",
    "kr_inventory_cycle": "한국 재고순환지표",
    "kr_industrial_production": "한국 산업생산",
    "us_industrial_production": "미국 산업생산",
    "kr_retail_sales": "한국 소매판매",
    "us_retail_sales": "미국 소매판매",
    "kr_cap_util": "한국 설비가동률",
    "us_cap_util": "미국 설비가동률",
    "kr_exports": "한국 수출입",
    "world_trade": "세계 교역량",
    "kr_unemployment": "한국 실업률",
    "us_unemployment": "미국 실업률",
    "kr_wage": "한국 임금",
    "us_wage": "미국 임금",
    "kr_gdp": "한국 GDP",
    "us_gdp": "미국 GDP",
    "us_sp500": "미국 S&P500",
    "us_trade": "미국 수출입(교역액)",
    "kr_coin_cyclical": "한국은행 동행지수 순환변동치",
    "kr_lead_cyclical": "한국은행 선행지수 순환변동치",
    "us_coin_activity": "美 경기활동지수 CFNAI(시카고연준)",
    "kr_term_spread": "한국 장단기 금리차(10Y-1Y)",
}


@dataclass
class Indicator:
    id: str
    category: str          # leading | coincident | lagging
    country: str           # KR | US | GLOBAL
    source: str            # fred | kosis | ecos | customs | market | vendor
    series: str            # 네이티브 코드
    freq: str              # D | M | Q
    tier: str              # A | B | C
    release_day: int = 1   # 예상 발표일(일). freq=D 면 무시.
    poll_window: int = 10  # 발표일 이후 폴링 일수
    inverted: bool = False # 역행(예: 실업률) → 판정 시 부호 반전
    weight: float = 1.0    # 종합지수 가중치
    yoy: bool = False      # True면 전년동기비(%)로 변환 후 사용 (계절성 제거)
    unit: str = ""
    note: str = ""


@dataclass
class Obs:
    indicator_id: str
    category: str
    country: str
    source: str
    series: str
    period: str            # YYYY-MM-DD
    value: float
    freq: str
    release_date: str
    vintage: str
    fetched_at: str


# ───────────────────────── 날짜 유틸 ─────────────────────────
def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y = d.year + m // 12
    return date(y, m % 12 + 1, 1)


def month_start(d: date) -> date:
    return d.replace(day=1)


def expected_period(ind: Indicator, today: date) -> date:
    """발표 시차를 감안해 '지금쯤 확보 가능한 최신 기간'."""
    if ind.freq == "D":
        return today
    if ind.freq == "Q":
        q_month = ((today.month - 1) // 3) * 3 + 1
        return add_months(date(today.year, q_month, 1), -3)
    return add_months(month_start(today), -1)


# ───────────────────────── 저장소 ─────────────────────────
import os
DB_PATH = os.environ.get("CYCLE_DB", "cycle.db")


def db(path: str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS obs (
            indicator_id TEXT, category TEXT, country TEXT, source TEXT, series TEXT,
            period TEXT, value REAL, freq TEXT, release_date TEXT, vintage TEXT,
            fetched_at TEXT,
            PRIMARY KEY (indicator_id, period, vintage)
        )""")
    return conn


def latest_period(conn: sqlite3.Connection, ind_id: str) -> Optional[date]:
    row = conn.execute("SELECT MAX(period) FROM obs WHERE indicator_id=?", (ind_id,)).fetchone()
    return date.fromisoformat(row[0]) if row and row[0] else None


def upsert(conn: sqlite3.Connection, rows: list) -> int:
    for o in rows:
        conn.execute("INSERT OR REPLACE INTO obs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (o.indicator_id, o.category, o.country, o.source, o.series,
                      o.period, o.value, o.freq, o.release_date, o.vintage, o.fetched_at))
    conn.commit()
    return len(rows)


def load_series(conn: sqlite3.Connection, ind_id: str, n: int = 24,
                as_of: Optional[str] = None) -> list[tuple[str, float]]:
    """기간별 최신 vintage 값만, 기간 오름차순 최근 n개. as_of 지정 시 그 시점까지만."""
    rows = conn.execute(
        "SELECT period, value, vintage FROM obs WHERE indicator_id=? ORDER BY period ASC, vintage ASC",
        (ind_id,)).fetchall()
    d = {}
    for p, v, _ in rows:
        if as_of and p > as_of:
            continue
        d[p] = v
    return sorted(d.items())[-n:]
