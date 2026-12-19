#!/usr/bin/env python3
"""경기순환 지표 수집 스케줄러 (3-Tier) — 수집 파이프라인.

레지스트리 두 버전:
  --registry user    (사용자 분류: 주당노동시간=후행)
  --registry claude  (추천 분류: 주당노동시간=선행 + 선행지표 보강)

백필:
  --since 2023-01    (2023년 1월부터 월별 전체 수집; --all 자동)

판정 알고리즘은 judge.py, 월별 대시보드는 build_dashboard.py 참조.
환경변수: FRED_API_KEY, KOSIS_API_KEY, ECOS_API_KEY, DATAGO_API_KEY, CYCLE_DB
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import ssl
import urllib.parse
import urllib.request
from datetime import date, datetime

from core import (Indicator, Obs, VERIFY, db, latest_period, upsert,
                  expected_period, add_months)

FRED_KEY = os.environ.get("FRED_API_KEY", "")
KOSIS_KEY = os.environ.get("KOSIS_API_KEY", "")
ECOS_KEY = os.environ.get("ECOS_API_KEY", "")
DATAGO_KEY = os.environ.get("DATAGO_API_KEY", "")

MOCK_HISTORY = 3          # mock 합성 이력 길이(기간 수). 비백필 시.
BACKFILL_SINCE = None     # date. 설정 시 이 시점부터 월별 전체 백필.

# 합성 경기 사이클 (mock 전용): 선행·동행·후행에 위상차를 줘 릴레이 재현.
_CYCLE_MONTHS = 48
_CYCLE_AMP = 8.0
_CYCLE_OFFSET = {"leading": 6, "coincident": 0, "lagging": -6}  # 개월


def load_registry(name: str) -> list[Indicator]:
    if name == "claude":
        from registry_claude import REGISTRY
    else:
        from registry_user import REGISTRY
    return REGISTRY


# ───────────────────────── HTTP ─────────────────────────
_CTX = ssl.create_default_context()
_CTX.check_hostname = False
_CTX.verify_mode = ssl.CERT_NONE  # 사내 프록시 대비. 운영 시 제거 권장.


def http_json(url: str, timeout: int = 20):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "cycle-scheduler/1.0"})
        with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"  [http] 실패 → mock 사용: {e}")
        return None


# ───────────────────────── 수집기 ─────────────────────────
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def _mock_periods(ind: Indicator, today: date) -> list[date]:
    end = expected_period(ind, today) if ind.freq != "D" else today.replace(day=1)
    if BACKFILL_SINCE:
        step = 3 if ind.freq == "Q" else 1
        per = date(BACKFILL_SINCE.year, BACKFILL_SINCE.month, 1)
        if ind.freq == "Q":
            qm = ((per.month - 1) // 3) * 3 + 1
            per = date(per.year, qm, 1)
        out = []
        while per <= end:
            out.append(per)
            per = add_months(per, step)
        return out
    n = MOCK_HISTORY
    out = []
    for i in range(n):
        out.append(add_months(end, -(3 * i if ind.freq == "Q" else i)))
    return out[::-1]


def _mock(ind: Indicator, today: date) -> list[Obs]:
    out = []
    for per in _mock_periods(ind, today):
        h = int(hashlib.md5(f"{ind.id}{per}".encode()).hexdigest(), 16)
        months = (per.year - 2000) * 12 + (per.month - 1)
        off = _CYCLE_OFFSET.get(ind.category, 0)
        base = 100 + _CYCLE_AMP * math.sin(2 * math.pi * (months + off) / _CYCLE_MONTHS)
        if ind.inverted:
            base = 200 - base
        val = round(base + (h % 100) / 100.0 - 0.5, 2)
        out.append(Obs(ind.id, ind.category, ind.country, ind.source, ind.series,
                       per.isoformat(), val, ind.freq, _today(), _today(), _now()))
    return out


def _fred_fetch_one(series_id: str):
    params = {"series_id": series_id, "api_key": FRED_KEY, "file_type": "json"}
    if BACKFILL_SINCE:
        params["observation_start"] = BACKFILL_SINCE.isoformat()
        params["sort_order"] = "asc"
    else:
        params["sort_order"] = "desc"
        params["limit"] = 12
    js = http_json("https://api.stlouisfed.org/fred/series/observations?"
                   + urllib.parse.urlencode(params))
    if not js or "observations" not in js:
        return None
    d = {}
    for o in js["observations"]:
        if o.get("value") in (".", "", None):
            continue
        d[o["date"]] = float(o["value"])
    return d


def collect_fred(ind: Indicator, today: date) -> list[Obs]:
    """FRED 수집. series에 '+'가 있으면 여러 계열을 날짜별로 합산(예: 수출+수입=교역액)."""
    if not FRED_KEY or VERIFY in ind.series:
        return _mock(ind, today)
    codes = [c.strip() for c in ind.series.split("+")]
    maps = []
    for code in codes:
        m = _fred_fetch_one(code)
        if m is None:
            return _mock(ind, today)
        maps.append(m)
    if len(maps) == 1:
        combined = maps[0]
    else:
        common = set(maps[0])
        for m in maps[1:]:
            common &= set(m)
        combined = {dt: sum(m[dt] for m in maps) for dt in common}
    out = [Obs(ind.id, ind.category, ind.country, ind.source, ind.series,
               dt, combined[dt], ind.freq, _today(), _today(), _now())
           for dt in sorted(combined)]
    return out or _mock(ind, today)


def collect_kosis(ind, today):  # tblId/itmId 확정 후 실호출로 교체
    return _mock(ind, today)


def collect_ecos(ind, today):
    """한국은행 ECOS 실수집. series 형식: 'STATCODE' 또는 'STATCODE/ITEMCODE'.
    코드 미확정(⚠)이거나 키 없으면 mock."""
    if not ECOS_KEY or VERIFY in ind.series:
        return _mock(ind, today)
    parts = [s.strip() for s in ind.series.split("/")]
    stat = parts[0]
    items = parts[1:] if len(parts) > 1 else ["?"]
    cyc = "Q" if ind.freq == "Q" else ("D" if ind.freq == "D" else "M")
    start_d = BACKFILL_SINCE or add_months(expected_period(ind, today), -(MOCK_HISTORY - 1))

    def fmt(d):
        if cyc == "M":
            return f"{d.year}{d.month:02d}"
        if cyc == "Q":
            return f"{d.year}Q{(d.month - 1) // 3 + 1}"
        return d.strftime("%Y%m%d")

    url = (f"https://ecos.bok.or.kr/api/StatisticSearch/{ECOS_KEY}/json/kr/1/10000/"
           f"{stat}/{cyc}/{fmt(start_d)}/{fmt(today)}/" + "/".join(items))
    js = http_json(url)
    try:
        rows = js["StatisticSearch"]["row"]
    except Exception:
        return _mock(ind, today)
    out = []
    for r in rows:
        t, v = r.get("TIME", ""), r.get("DATA_VALUE")
        if v in (None, "", "."):
            continue
        if cyc == "M" and len(t) >= 6:
            per = f"{t[:4]}-{t[4:6]}-01"
        elif cyc == "Q" and len(t) >= 5:
            per = f"{t[:4]}-{int(t[-1]) * 3 - 2:02d}-01"
        elif cyc == "D" and len(t) >= 8:
            per = f"{t[:4]}-{t[4:6]}-{t[6:8]}"
        else:
            continue
        out.append(Obs(ind.id, ind.category, ind.country, ind.source, ind.series,
                       per, float(v), ind.freq, _today(), _today(), _now()))
    return out or _mock(ind, today)


def collect_customs(ind, today):  # data.go.kr 엔드포인트 확정 후 교체
    return _mock(ind, today)


def collect_market(ind, today):
    """KOSPI 등 시장지수. yfinance(^KS11)로 월말 종가 수집. 미설치/실패 시 mock."""
    try:
        import yfinance as yf
    except Exception:
        return _mock(ind, today)
    start = (BACKFILL_SINCE or add_months(expected_period(ind, today), -(MOCK_HISTORY - 1))).isoformat()
    try:
        df = yf.download(ind.series, start=start, interval="1mo", progress=False, auto_adjust=True)
    except Exception:
        return _mock(ind, today)
    if df is None or len(df) == 0 or "Close" not in df:
        return _mock(ind, today)
    close = df["Close"]
    if hasattr(close, "columns"):      # 멀티컬럼 DataFrame이면 첫 컬럼
        close = close.iloc[:, 0]
    out = []
    for ts, val in close.dropna().items():
        per = f"{ts.year}-{ts.month:02d}-01"
        out.append(Obs(ind.id, ind.category, ind.country, ind.source, ind.series,
                       per, float(val), ind.freq, _today(), _today(), _now()))
    return out or _mock(ind, today)


def _ecos_series(stat, items, cyc, start_d, today_d):
    """ECOS 단일 계열 → {period: value} 딕셔너리."""
    def fmt(d):
        if cyc == "M":
            return f"{d.year}{d.month:02d}"
        if cyc == "Q":
            return f"{d.year}Q{(d.month - 1) // 3 + 1}"
        return d.strftime("%Y%m%d")
    url = (f"https://ecos.bok.or.kr/api/StatisticSearch/{ECOS_KEY}/json/kr/1/10000/"
           f"{stat}/{cyc}/{fmt(start_d)}/{fmt(today_d)}/" + "/".join(items))
    js = http_json(url)
    try:
        rows = js["StatisticSearch"]["row"]
    except Exception:
        return {}
    out = {}
    for r in rows:
        t, v = r.get("TIME", ""), r.get("DATA_VALUE")
        if v in (None, "", "."):
            continue
        if cyc == "M" and len(t) >= 6:
            per = f"{t[:4]}-{t[4:6]}-01"
        elif cyc == "D" and len(t) >= 8:
            per = f"{t[:4]}-{t[4:6]}-01"   # 일별은 월키로 접어 월말값이 남음
        else:
            continue
        out[per] = float(v)
    return out


def collect_ecos_spread(ind, today):
    """금리차. series 형식 'STATA/ITEMA|STATB/ITEMB' → A−B (국고채10Y − 국고채1Y)."""
    if not ECOS_KEY or VERIFY in ind.series or "|" not in ind.series:
        return _mock(ind, today)
    cyc = "M"
    start_d = BACKFILL_SINCE or add_months(expected_period(ind, today), -(MOCK_HISTORY - 1))
    legA, legB = [s.strip() for s in ind.series.split("|")]
    pA = [s.strip() for s in legA.split("/")]
    pB = [s.strip() for s in legB.split("/")]
    A = _ecos_series(pA[0], pA[1:], cyc, start_d, today)
    B = _ecos_series(pB[0], pB[1:], cyc, start_d, today)
    common = sorted(set(A) & set(B))
    if not common:
        return _mock(ind, today)
    return [Obs(ind.id, ind.category, ind.country, ind.source, ind.series,
                per, A[per] - B[per], ind.freq, _today(), _today(), _now())
            for per in common]


def collect_vendor(ind, today):   # ISM/S&P PMI, CPB WTM (프로프라이어터리)
    return _mock(ind, today)


COLLECTORS = {
    "fred": collect_fred, "kosis": collect_kosis, "ecos": collect_ecos,
    "ecos_spread": collect_ecos_spread,
    "customs": collect_customs, "market": collect_market, "vendor": collect_vendor,
}


def _has_key(ind: Indicator) -> bool:
    return {"fred": bool(FRED_KEY), "kosis": bool(KOSIS_KEY), "market": True,
            "ecos": bool(ECOS_KEY), "ecos_spread": bool(ECOS_KEY),
            "customs": bool(DATAGO_KEY)}.get(ind.source, False) \
        and VERIFY not in ind.series


# ───────────────────────── 스케줄러 ─────────────────────────
def is_due(ind: Indicator, today: date, conn) -> bool:
    last = latest_period(conn, ind.id)
    exp = expected_period(ind, today)
    if last is not None and last >= exp:
        return False
    if ind.freq == "D":
        return today.weekday() < 5
    if ind.source == "customs":
        return today.day in {1, 2, 3, 11, 12, 13, 21, 22, 23}
    return ind.release_day <= today.day <= ind.release_day + ind.poll_window


def select(registry, tier):
    return [i for i in registry if tier is None or i.tier == tier]


# ───────────────────────── CLI ─────────────────────────
def cmd_due(args, registry):
    today, conn = date.today(), db()
    due = [i for i in select(registry, args.tier) if is_due(i, today, conn)]
    tag = f" (tier {args.tier})" if args.tier else ""
    print(f"[{today}] [{args.registry}] 수집 대상 {len(due)}건{tag}")
    for i in due:
        print(f"  · {i.id:30s} {i.category:10s} {i.source:8s} {i.series}")
    if not due:
        print("  (오늘 발표 예정 항목 없음)")


def cmd_run(args, registry):
    today, conn = date.today(), db()
    targets = select(registry, args.tier)
    if not args.all:
        targets = [i for i in targets if is_due(i, today, conn)]
    flags = (" [DRY-RUN]" if args.dry_run else "") + (" [ALL]" if args.all else "")
    flags += f" [SINCE {BACKFILL_SINCE}]" if BACKFILL_SINCE else ""
    print(f"[{today}] [{args.registry}] 수집: {len(targets)}건{flags}")
    total = 0
    for ind in targets:
        rows = COLLECTORS[ind.source](ind, today)
        mock = "" if _has_key(ind) else "(mock)"
        if not args.dry_run:
            total += upsert(conn, rows)
        n = len(rows)
        rng = f"{rows[0].period}~{rows[-1].period}" if rows else "—"
        print(f"  · {ind.id:30s} {n:3d}건  {rng}  {mock}")
    print(f"완료. 저장 {total}건." if not args.dry_run else "완료 (저장 생략).")


def cmd_summary(args, registry):
    conn = db()
    print(f"{'indicator':30s} {'cat':10s} {'period':12s} {'value':>10s}")
    print("-" * 66)
    for cat in ("leading", "coincident", "lagging"):
        for ind in [i for i in registry if i.category == cat]:
            row = conn.execute(
                "SELECT period, value FROM obs WHERE indicator_id=? ORDER BY period DESC LIMIT 1",
                (ind.id,)).fetchone()
            if row:
                print(f"{ind.id:30s} {cat:10s} {row[0]:12s} {row[1]:>10.2f}")


def main():
    global MOCK_HISTORY, BACKFILL_SINCE
    p = argparse.ArgumentParser(description="경기순환 지표 수집 스케줄러")
    p.add_argument("--registry", choices=["user", "claude"], default="user")
    p.add_argument("--due", action="store_true")
    p.add_argument("--run", action="store_true")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--tier", choices=["A", "B", "C"])
    p.add_argument("--all", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--since", help="YYYY-MM 백필 시작 (예: 2023-01)")
    p.add_argument("--mock-history", type=int, default=3)
    args = p.parse_args()

    MOCK_HISTORY = args.mock_history
    if args.since:
        y, m = args.since.split("-")
        BACKFILL_SINCE = date(int(y), int(m), 1)
        args.all = True

    registry = load_registry(args.registry)
    if args.due:
        cmd_due(args, registry)
    elif args.run:
        cmd_run(args, registry)
    elif args.summary:
        cmd_summary(args, registry)
    else:
        p.print_help()


if __name__ == "__main__":
    main()
