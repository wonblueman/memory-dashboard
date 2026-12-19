#!/usr/bin/env python3
"""월별 대시보드 생성기 — DB를 읽어 자체완결형 dashboard.html 로 굽는다.

구성: ① 국면 리본(월별 판정)  ② 선·동·후 종합지수 라인차트  ③ 지표별 월간 히트맵

사용:
  python build_dashboard.py --registry claude --since 2023-01
  python build_dashboard.py --registry user --since 2023-01 --out dashboard_user.html
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from statistics import mean, pstdev

from core import db, add_months, LABELS
from pipeline import load_registry
from judge import phase_history, quadrant, sign

PHASE_COLORS = {"회복": "#1D9E75", "성장": "#97C459", "둔화": "#EF9F27", "침체": "#E24B4A", "—": "#3a3f4a"}
CAT_LABEL = {"leading": "선행", "coincident": "동행", "lagging": "후행"}
CAT_COLORS = {"leading": "#D85A30", "coincident": "#1D9E75", "lagging": "#7F77DD"}

# 경기 국면별 자산 가이드 (사용자 제공 프레임워크 — 일반적 경향)
ASSET_GUIDE = {
    "회복": {"region": "DM &gt; EM", "style": "대형주", "usd": "강세"},
    "성장": {"region": "EM &gt; DM", "style": "성장주 · 중소형주 · 경기민감주", "usd": "약세"},
    "둔화": {"region": "DM &gt; EM · 다우 &gt; S&amp;P &gt; 나스닥", "style": "배당주 · 방어주 · 가치주", "usd": "강세"},
    "침체": {"region": "DM &gt; EM", "style": "방어주 · 퀄리티 · 메가캡", "usd": "강세"},
}

# 지표 단위 (히트맵 표시용). ※ 한국 수출·임금·GDP는 ECOS 단위 추정치 — 실제 크기로 확인 권장
UNITS = {
    "us_yield_10y2y": "%p", "us_yield_10y3m": "%p",
    "kr_kospi": "pt", "us_sp500": "pt",
    "us_sentiment": "지수", "kr_consumer_sentiment": "지수", "us_pmi": "확산지수", "kr_pmi": "BSI",
    "us_hours": "시간", "kr_hours": "시간",
    "us_building_permits": "천호", "us_new_orders": "백만$",
    "kr_industrial_production": "지수", "us_industrial_production": "지수",
    "us_retail_sales": "백만$", "kr_cap_util": "%", "us_cap_util": "%",
    "kr_exports": "천$", "us_trade": "백만$",
    "kr_unemployment": "%", "us_unemployment": "%",
    "kr_wage": "천원", "us_wage": "$/시간",
    "kr_gdp": "십억원", "us_gdp": "십억$",
    "kr_coin_cyclical": "100기준", "kr_lead_cyclical": "100기준",
}


def month_grid(since: date, end: date) -> list[str]:
    out, per = [], date(since.year, since.month, 1)
    while per <= end:
        out.append(per.isoformat())
        per = add_months(per, 1)
    return out


def monthly_values(conn, ind_id: str) -> dict[str, float]:
    """기간별 최신 vintage 값을 월(YYYY-MM-01) 단위로 접는다(월말값=그 달 마지막 관측)."""
    rows = conn.execute(
        "SELECT period, value, vintage FROM obs WHERE indicator_id=? ORDER BY period ASC, vintage ASC",
        (ind_id,)).fetchall()
    latest = {}
    for p, v, _ in rows:
        latest[p] = v  # 같은 period면 나중 vintage가 덮음
    out = {}
    for p in sorted(latest):
        mkey = p[:7] + "-01"
        out[mkey] = latest[p]  # 월 내 마지막 관측이 남음
    return out


def yoy_map(mv: dict[str, float]) -> dict[str, float]:
    """월별 값 → 전년동월비 %. 계절성(영업일수·상여금·명절) 제거용."""
    out = {}
    for k, v in mv.items():
        prev = f"{int(k[:4]) - 1}{k[4:]}"
        pv = mv.get(prev)
        if pv and pv > 0:
            out[k] = round((v / pv - 1.0) * 100.0, 2)
    return out


def zseries(vals_by_month: dict[str, float], months: list[str], inverted: bool):
    avail = [vals_by_month[m] for m in months if m in vals_by_month]
    if len(avail) < 3:
        return {m: None for m in months}
    mu, sd = mean(avail), (pstdev(avail) or 1.0)
    sign = -1 if inverted else 1
    return {m: (round(sign * (vals_by_month[m] - mu) / sd, 3) if m in vals_by_month else None)
            for m in months}


def _pearson(xs, ys):
    n = len(xs)
    if n < 6:
        return None
    mx, my = mean(xs), mean(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sx = sum((x - mx) ** 2 for x in xs) ** 0.5
    sy = sum((y - my) ** 2 for y in ys) ** 0.5
    if sx == 0 or sy == 0:
        return None
    return cov / (sx * sy)


def cross_corr(lead, coin, max_lag=12):
    """선행을 0~max_lag개월 당겨가며 공식 동행과의 상관. lag=선행 리드(개월)."""
    out, n = [], len(lead)
    for k in range(max_lag + 1):
        xs, ys = [], []
        for i in range(n - k):
            a, b = lead[i], coin[i + k]
            if a is not None and b is not None:
                xs.append(a); ys.append(b)
        r = _pearson(xs, ys)
        out.append({"lag": k, "corr": round(r, 3) if r is not None else None, "n": len(xs)})
    return out


def best_lag(xc):
    cand = [c for c in xc if c["corr"] is not None]
    return max(cand, key=lambda c: c["corr"]) if cand else None


def detrend(series):
    """월별 계열(None 포함)에서 선형추세를 제거해 사이클만 남긴다.

    코스피 등 추세가 강한 z계열을 그대로 쓰면, 추세 제거된 공식 순환변동치(I16D)와
    상관이 0으로 나온다(우상향 직선 vs 출렁이는 곡선). 추세를 빼야 사이클끼리 비교된다.
    """
    idx = [i for i, v in enumerate(series) if v is not None]
    if len(idx) < 6:
        return list(series)
    mx = mean(idx); my = mean([series[i] for i in idx])
    sxx = sum((i - mx) ** 2 for i in idx)
    sxy = sum((i - mx) * (series[i] - my) for i in idx)
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    out = [None] * len(series)
    for i in idx:
        out[i] = round(series[i] - (intercept + slope * i), 3)
    return out


def _detrend(series):
    """선형추세 제거 잔차(None 위치 보존). 추세 있는 계열을 사이클끼리 비교 가능하게."""
    idx = [i for i, v in enumerate(series) if v is not None]
    if len(idx) < 6:
        return list(series)
    vals = [series[i] for i in idx]
    mx, my = mean(idx), mean(vals)
    sxx = sum((i - mx) ** 2 for i in idx)
    sxy = sum((i - mx) * (v - my) for i, v in zip(idx, vals))
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    out = [None] * len(series)
    for i in idx:
        out[i] = series[i] - (intercept + slope * i)
    return out


def _compute(registry_name: str, conn, months):
    registry = load_registry(registry_name)
    indicators, zmap, mvmap = [], {}, {}
    for ind in registry:
        mv = monthly_values(conn, ind.id)
        if ind.yoy:                      # 계절성 제거: 전년동월비로 변환
            mv = yoy_map(mv)
        mvmap[ind.id] = mv
        z = zseries(mv, months, ind.inverted)
        zmap[ind.id] = z
        unit = UNITS.get(ind.id, "")
        indicators.append({
            "id": ind.id, "label": LABELS.get(ind.id, ind.id),
            "category": ind.category, "country": ind.country,
            "series": ind.series, "inverted": ind.inverted,
            "unit": ("YoY%" if ind.yoy else unit),
            "values": [mv.get(m) for m in months],
            "z": [z[m] for m in months],
        })

    # 카테고리 종합(월별 가중 z 평균) — 국가별 분리, weight 반영(A안)
    def comps(country):
        out = {c: [] for c in CAT_LABEL}
        for m in months:
            for c in CAT_LABEL:
                pairs = [(zmap[i.id][m], i.weight) for i in registry
                         if i.category == c and i.country == country and zmap[i.id][m] is not None]
                if pairs:
                    num = sum(z * w for z, w in pairs)
                    den = sum(w for _, w in pairs) or 1.0
                    out[c].append(round(num / den, 3))
                else:
                    out[c].append(None)
        return out
    composites_kr = comps("KR")
    composites_us = comps("US")

    phases_kr = phase_history(registry, conn, months, country="KR")
    phases_us = phase_history(registry, conn, months, country="US")
    current_kr = phases_kr[-1]["phase"] if phases_kr else "—"
    current_us = phases_us[-1]["phase"] if phases_us else "—"

    # 벤치마크: 한국은행 순환변동치(100 중심) + 美 CFNAI(0 중심)
    bench, bench_full = {}, {}
    for ind in registry:
        if ind.category == "benchmark":
            mv = monthly_values(conn, ind.id)
            bench_full[ind.id] = mv
            bench[ind.id] = [mv.get(m) for m in months]

    def _official_phases(series, center, ma_win=1):
        """벤치마크 계열 → 월별 국면. 수준=값−center, 모멘텀=3개월 변화. sticky 적용."""
        vals = list(series)
        if ma_win > 1:                       # CFNAI는 3개월 이동평균이 표준
            sm = []
            for i in range(len(vals)):
                w = [v for v in vals[max(0, i - ma_win + 1):i + 1] if v is not None]
                sm.append(round(mean(w), 3) if len(w) == ma_win else None)
            vals = sm
        out, prevp = [], None
        for i, m in enumerate(months):
            v = vals[i]
            if v is None:
                out.append({"month": m, "phase": "—"})
                continue
            prev = next((vals[j] for j in range(i - 1, -1, -1)
                         if i - j >= 3 and vals[j] is not None), None)
            mom = (v - prev) if prev is not None else 0.0
            ph = quadrant(sign(v - center), sign(mom), prevp)
            out.append({"month": m, "phase": ph, "value": v})
            prevp = ph
        return out

    official = _official_phases(bench.get("kr_coin_cyclical", [None] * len(months)), 100.0)
    official_us = _official_phases(bench.get("us_coin_activity", [None] * len(months)), 0.0, ma_win=3)

    def _agree(ours, theirs):
        n = d = 0
        for o, p in zip(theirs, ours):
            if o["phase"] != "—" and p["phase"] != "—":
                d += 1
                if o["phase"] == p["phase"]:
                    n += 1
        return round(100 * n / d) if d else 0

    agreement = _agree(phases_kr, official)          # 한국 vs 한국은행 (override라 ≈100%, 동기화 확인용)
    agreement_us = _agree(phases_us, official_us)    # 미국 vs CFNAI (진짜 검증)

    # 리드타임: 표시 구간이 아니라 '전체 이력'(2000~)으로 계산 — 사이클 여러 개 확보
    lt_start = months[0]
    for mv in bench_full.values():
        if mv:
            lt_start = min(lt_start, min(mv))
    lt_end = date.fromisoformat(months[-1])
    lt_months = month_grid(date(int(lt_start[:4]), int(lt_start[5:7]), 1), lt_end)
    coin_full = bench_full.get("kr_coin_cyclical", {})
    coin_lt = detrend([coin_full.get(m) for m in lt_months])

    def _lt_z(ind):
        return detrend([zseries(mvmap[ind.id], lt_months, ind.inverted)[m] for m in lt_months])

    kr_leading = [i for i in registry if i.category == "leading" and i.country == "KR"]
    # 선행 종합(가중)을 전체 이력으로
    zl_cache = {ind.id: _lt_z(ind) for ind in kr_leading}
    lead_long = []
    for m_i in range(len(lt_months)):
        pairs = [(zl_cache[ind.id][m_i], ind.weight) for ind in kr_leading
                 if zl_cache[ind.id][m_i] is not None]
        if pairs:
            lead_long.append(sum(z * w for z, w in pairs) / (sum(w for _, w in pairs) or 1.0))
        else:
            lead_long.append(None)
    comp_xc = cross_corr(lead_long, coin_lt, max_lag=18)
    per_ind = []
    for ind in kr_leading:
        b = best_lag(cross_corr(zl_cache[ind.id], coin_lt, max_lag=18))
        per_ind.append({"label": LABELS.get(ind.id, ind.id),
                        "best_lag": b["lag"] if b else None,
                        "best_corr": b["corr"] if b else None})
    lt_n = sum(1 for i, v in enumerate(coin_lt) if v is not None and lead_long[i] is not None)
    leadtime = {"composite": comp_xc, "compositeBest": best_lag(comp_xc),
                "perInd": per_ind, "n_months": lt_n}

    # 발표 일정 (지표별 갱신 시기)
    schedule = [{"label": LABELS.get(i.id, i.id), "freq": i.freq,
                 "day": i.release_day, "country": i.country, "category": i.category}
                for i in registry]

    data = {
        "meta": {"registry": registry_name, "start": months[0], "end": months[-1],
                 "current_kr": current_kr, "current_us": current_us,
                 "n_months": len(months), "agreement": agreement,
                 "agreement_us": agreement_us},
        "months": months,
        "indicators": indicators,
        "compositesKR": composites_kr, "compositesUS": composites_us,
        "phasesKR": phases_kr, "phasesUS": phases_us,
        "benchmark": bench, "official": official, "officialUS": official_us,
        "leadtime": leadtime,
        "schedule": schedule,
        "phaseColors": PHASE_COLORS, "catLabel": CAT_LABEL, "catColors": CAT_COLORS,
        "assetGuide": ASSET_GUIDE,
    }
    return data


def build(registry_names, since: date, out_path: str):
    """여러 레지스트리를 한 HTML에 담아 토글로 전환. registry_names[0]이 기본 탭."""
    if isinstance(registry_names, str):
        registry_names = [registry_names]
    conn = db()
    end = date.today().replace(day=1)
    months = month_grid(since, end)
    DATA = {name: _compute(name, conn, months) for name in registry_names}
    payload = {"versions": registry_names, "data": DATA}
    html = HTML_TEMPLATE.replace("__DATA__", json.dumps(payload, ensure_ascii=False))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    tabs = " / ".join(f"{n}(한국 {DATA[n]['meta']['current_kr']}·미국 {DATA[n]['meta']['current_us']})"
                      for n in registry_names)
    print(f"생성: {out_path}  ({len(months)}개월 · {tabs})")


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>경기순환 대시보드</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--line:#272b34;--txt:#e6e8ec;--mut:#9aa0aa;}
*{box-sizing:border-box;}
html,body{max-width:100%;overflow-x:hidden;}
body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans KR",sans-serif;}
.wrap{max-width:1180px;margin:0 auto;padding:24px 18px 60px;}
h1{font-size:20px;margin:0 0 2px;}
.sub{color:var(--mut);font-size:13px;margin-bottom:20px;}
.badge{display:inline-block;padding:2px 10px;border-radius:20px;font-weight:600;color:#0f1115;}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin:16px 0;}
.panel h2{font-size:14px;margin:0 0 12px;color:var(--mut);font-weight:600;letter-spacing:.02em;}
.ribbon{display:flex;gap:1px;border-radius:6px;overflow:hidden;}
.ribbon .cell{flex:1;height:34px;position:relative;cursor:default;}
.ribbon .cell:hover{outline:2px solid #fff3;outline-offset:-2px;}
.ribbon .yr{position:absolute;top:-18px;font-size:10px;color:var(--mut);}
.legend{display:flex;gap:16px;flex-wrap:wrap;margin-top:10px;font-size:12px;color:var(--mut);}
.legend span{display:flex;align-items:center;gap:6px;}
.dot{width:11px;height:11px;border-radius:3px;display:inline-block;}
table{border-collapse:collapse;font-size:11px;}
.matrix-wrap{overflow-x:auto;}
#assetTable{width:100%;border-collapse:collapse;font-size:13px;}
#assetTable th{padding:8px 12px;text-align:left;color:var(--mut);font-weight:500;border-bottom:1px solid var(--line);}
#assetTable td{padding:8px 12px;border-bottom:1px solid var(--line);vertical-align:top;}
th,td{padding:3px 5px;text-align:center;white-space:nowrap;}
th.ind,td.ind{position:sticky;left:0;background:var(--panel);text-align:left;z-index:2;min-width:180px;border-right:1px solid var(--line);}
thead th{color:var(--mut);font-weight:500;font-size:10px;}
.catrow td{background:#1e222b;color:var(--mut);font-weight:600;text-align:left;padding-top:8px;}
.tip{position:fixed;pointer-events:none;background:#000d;border:1px solid var(--line);border-radius:6px;padding:6px 9px;font-size:12px;opacity:0;transition:.08s;z-index:9;}
.vertabs{display:flex;gap:8px;margin:6px 0 14px;flex-wrap:wrap;}
.verbtn{background:var(--panel);color:var(--mut);border:1px solid var(--line);border-radius:8px;padding:8px 14px;font-size:13px;font-weight:600;cursor:pointer;}
.verbtn.on{background:#2a6a52;color:#fff;border-color:#2a6a52;}
svg{display:block;width:100%;height:auto;}
#chartKR svg,#chartUS svg,#cycChart svg{height:200px;}
#ltChart svg{height:180px;}
.axis{stroke:var(--line);stroke-width:1;}
.zero{stroke:var(--mut);stroke-width:1;stroke-dasharray:3 3;}
@media (max-width:640px){
  .wrap{padding:14px 10px 48px;}
  .panel{padding:12px 12px;margin:12px 0;border-radius:10px;}
  h1{font-size:18px;}
  .panel h2{font-size:13px;}
  .ribbon .cell{height:26px;}
  #chartKR svg,#chartUS svg,#cycChart svg{height:150px;}
  #ltChart svg{height:150px;}
  .legend{gap:10px;font-size:11px;}
  th.ind,td.ind{min-width:130px;}
  #assetTable thead{display:none;}
  #assetTable tr{display:block;border:1px solid var(--line);border-radius:10px;margin-bottom:10px;padding:4px 2px;}
  #assetTable td{display:flex;gap:8px;border:none;padding:5px 10px;font-size:12px;white-space:normal;}
  #assetTable td::before{content:attr(data-label);color:var(--mut);font-weight:600;flex:0 0 62px;}
  #assetTable td:first-child{padding-bottom:2px;}
  #assetTable td:first-child::before{display:none;}
}
</style></head>
<body><div class="wrap">
<h1>경기순환 대시보드</h1>
<div class="vertabs" id="vertabs"></div>
<div class="sub" id="sub"></div>
<div class="panel"><h2>국면 리본 — 한국 · 미국 (월별 판정)</h2>
<div style="font-size:12px;color:var(--mut);margin:2px 0 3px">🇰🇷 한국</div>
<div class="ribbon" id="ribbonKR"></div>
<div style="font-size:12px;color:var(--mut);margin:10px 0 3px">🇺🇸 미국</div>
<div class="ribbon" id="ribbonUS"></div>
<div class="legend" id="phaseLegend"></div></div>
<div class="panel"><h2>경기 국면별 자산 가이드</h2>
<div class="matrix-wrap"><table id="assetTable" style="border-collapse:collapse;width:100%;font-size:13px"></table></div>
<div style="font-size:11px;color:var(--mut);margin-top:8px">일반적·역사적 경향이며 절대적이지 않습니다. 🇰🇷 한국 · 🇺🇸 미국 현재 국면을 강조합니다.</div></div>
<div class="panel"><h2>공식 지수 검증 — 한국은행 vs 한국 판정</h2>
<div id="agree" style="margin-bottom:12px;font-size:14px"></div>
<div style="font-size:11px;color:var(--mut);margin:2px 0 3px">🇰🇷 우리 한국 판정</div>
<div class="ribbon" id="ribbonOurs"></div>
<div style="font-size:11px;color:var(--mut);margin:10px 0 3px">🏛 한국은행 공식 (동행지수 순환변동치 기준)</div>
<div class="ribbon" id="ribbonBok"></div>
<div id="cycChart" style="margin-top:16px"></div>
<div class="legend" id="cycLegend"></div>
<div style="border-top:1px solid var(--line);margin:16px 0 12px"></div>
<div id="agreeUS" style="margin-bottom:12px;font-size:14px"></div>
<div style="font-size:11px;color:var(--mut);margin:2px 0 3px">🇺🇸 우리 미국 판정</div>
<div class="ribbon" id="ribbonOursUS"></div>
<div style="font-size:11px;color:var(--mut);margin:10px 0 3px">🏦 시카고연준 CFNAI 기준 (3개월 평균 · 0=추세성장)</div>
<div class="ribbon" id="ribbonCfnai"></div></div>
<div class="panel"><h2>선행 리드타임 — 한국 선행이 공식 동행을 얼마나 앞서나</h2>
<div id="ltHead" style="margin-bottom:10px;font-size:14px"></div>
<div id="ltChart"></div>
<div style="font-size:11px;color:var(--mut);margin:6px 0 14px">가로: 선행을 당긴 개월 수 · 세로: 공식 동행지수(I16D)와의 상관 · 막대가 가장 높은 곳이 평균 리드타임</div>
<table id="ltTable" style="font-size:12px;width:auto"></table>
<div style="font-size:11px;color:var(--mut);margin-top:8px">표시 구간과 무관하게 확보된 전체 이력(2000년대~)으로 계산합니다. 최신 개정치 기준이라 실전 리드보다 다소 후하게 나올 수 있습니다.</div></div>
<div class="panel"><h2>선·동·후 종합지수 (z-score)</h2>
<div style="font-size:12px;color:var(--mut);margin:2px 0 3px">🇰🇷 한국</div><div id="chartKR"></div>
<div style="font-size:12px;color:var(--mut);margin:12px 0 3px">🇺🇸 미국</div><div id="chartUS"></div>
<div class="legend" id="catLegend"></div></div>
<div class="panel"><h2>지표 발표 일정 (대략 갱신 시기)</h2>
<div id="schedule"></div>
<div style="font-size:11px;color:var(--mut);margin-top:8px">갱신 시기는 추정치입니다. 이맘때 이후 Colab을 다시 실행하면 새 데이터가 들어옵니다.</div></div>
<div class="panel"><h2>지표별 월간 데이터 (히트맵: 행 기준 상대값)</h2>
<div class="matrix-wrap"><table id="matrix"></table></div></div>
</div>
<div class="tip" id="tip"></div>
<script>
const PAYLOAD = __DATA__;
const DATA = PAYLOAD.data;
const VERSIONS = PAYLOAD.versions;
const VLABEL = {user:'user · A안(가중치)', claude:'claude · C안(금리차)'};
let D = DATA[VERSIONS[0]];
const tip = document.getElementById('tip');
function showTip(e,html){tip.innerHTML=html;tip.style.opacity=1;
  const t=(e.touches&&e.touches[0])?e.touches[0]:e;
  const touch=!!(e.touches)||e.pointerType==='touch';
  tip.style.left=Math.min(t.clientX+12, window.innerWidth-160)+'px';
  tip.style.top=(t.clientY+(touch?-54:12))+'px';
  if(touch){clearTimeout(window._tipT); window._tipT=setTimeout(hideTip,2800);}}
function hideTip(){tip.style.opacity=0;}

function render(){
  ['ribbonKR','ribbonUS','ribbonOurs','ribbonBok','ribbonOursUS','ribbonCfnai',
   'phaseLegend','catLegend','cycLegend','assetTable','matrix','ltTable',
   'cycChart','chartKR','chartUS','ltChart','ltHead','agree','agreeUS','sub','schedule'].forEach(id=>{
    const el=document.getElementById(id); if(el) el.innerHTML='';});

document.getElementById('sub').innerHTML =
  `${D.meta.start} ~ ${D.meta.end} · ${D.meta.n_months}개월 · 분류 <b>${D.meta.registry}</b> · 현재 `
  + `🇰🇷 <span class="badge" style="background:${D.phaseColors[D.meta.current_kr]}">${D.meta.current_kr}</span> `
  + `🇺🇸 <span class="badge" style="background:${D.phaseColors[D.meta.current_us]}">${D.meta.current_us}</span>`;

// ── 국면 리본 (한국·미국) ──
function fillPhaseRibbon(elId, phases){
  const rb=document.getElementById(elId);
  phases.forEach((p,i)=>{
    const c=document.createElement('div'); c.className='cell';
    c.style.background=D.phaseColors[p.phase]||'#444';
    const mo=D.months[i].slice(0,7);
    if(D.months[i].slice(5,7)==='01'){const y=document.createElement('div');y.className='yr';y.textContent=D.months[i].slice(0,4);c.appendChild(y);}
    const fn=e=>showTip(e,`<b>${mo}</b><br>국면: ${p.phase}`+(p.warning?`<br>⚠ → ${p.predicted}`:'')+`<br>선행 ${p.L} · 동행 ${p.C_mom}/${p.C_lvl} · 후행 ${p.G}`);
    c.onmousemove=fn; c.ontouchstart=fn; c.ontouchmove=fn;
    c.onmouseleave=hideTip; rb.appendChild(c);
  });
}
fillPhaseRibbon('ribbonKR', D.phasesKR);
fillPhaseRibbon('ribbonUS', D.phasesUS);
const pl=document.getElementById('phaseLegend');
Object.entries(D.phaseColors).forEach(([k,v])=>{pl.innerHTML+=`<span><i class="dot" style="background:${v}"></i>${k}</span>`;});

// ── 자산 가이드 ──
(function(){
  const g=D.assetGuide; if(!g) return;
  const ck=D.meta.current_kr, cu=D.meta.current_us;
  let head='<thead><tr><th>국면</th><th>지역·지수</th><th>스타일·섹터</th><th>달러</th></tr></thead>';
  let body='<tbody>';
  ['회복','성장','둔화','침체'].forEach(ph=>{
    const r=g[ph]; if(!r) return;
    const badges=(ph===ck?' 🇰🇷':'')+(ph===cu?' 🇺🇸':'');
    const hl=(ph===ck||ph===cu);
    body+=`<tr class="${hl?'hl':''}" style="${hl?`background:${D.phaseColors[ph]}22;`:''}">`
      +`<td data-label="국면"><span class="badge" style="background:${D.phaseColors[ph]};font-size:11px">${ph}</span><b>${badges}</b></td>`
      +`<td data-label="지역·지수">${r.region}</td>`
      +`<td data-label="스타일·섹터">${r.style}</td>`
      +`<td data-label="달러">${r.usd}</td></tr>`;
  });
  document.getElementById('assetTable').innerHTML=head+body+'</tbody>';
})();

// ── 종합지수 라인차트 (국가별) ──
function drawComposite(elId, comps){
  const W=1120,H=200,pad={l:34,r:12,t:12,b:22}, xs=D.months.length;
  let allv=[]; Object.values(comps).forEach(a=>a.forEach(v=>{if(v!=null)allv.push(v);}));
  const mn=Math.min(-1,...allv), mx=Math.max(1,...allv);
  const X=i=>pad.l+(W-pad.l-pad.r)*(i/(xs-1));
  const Y=v=>pad.t+(H-pad.t-pad.b)*(1-(v-mn)/(mx-mn));
  let svg=`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">`;
  svg+=`<line class="zero" x1="${pad.l}" y1="${Y(0)}" x2="${W-pad.r}" y2="${Y(0)}"/>`;
  D.months.forEach((m,i)=>{ if(m.slice(5,7)==='01'){ svg+=`<line class="axis" x1="${X(i)}" y1="${pad.t}" x2="${X(i)}" y2="${H-pad.b}" opacity="0.4"/><text x="${X(i)}" y="${H-6}" fill="#9aa0aa" font-size="10" text-anchor="middle">${m.slice(0,4)}</text>`; }});
  Object.entries(comps).forEach(([cat,arr])=>{
    let d='',st=false; arr.forEach((v,i)=>{ if(v==null)return; d+=(st?'L':'M')+X(i).toFixed(1)+' '+Y(v).toFixed(1)+' '; st=true; });
    svg+=`<path d="${d}" fill="none" stroke="${D.catColors[cat]}" stroke-width="2"/>`;
  });
  const step=(W-pad.l-pad.r)/(xs-1);
  for(let i=0;i<xs;i++){ svg+=`<rect x="${Math.max(0,X(i)-step/2).toFixed(1)}" y="0" width="${step.toFixed(1)}" height="${H}" fill="transparent" class="cmpHover" data-i="${i}"/>`; }
  svg+=`</svg>`;
  const el=document.getElementById(elId); el.innerHTML=svg;
  el.querySelectorAll('.cmpHover').forEach(r=>{
    const fn=e=>{ const i=+r.dataset.i, mo=D.months[i].slice(0,7), f=v=>v!=null?v.toFixed(2):'—';
      showTip(e, `<b>${mo}</b><br>선행 ${f(comps.leading[i])} · 동행 ${f(comps.coincident[i])} · 후행 ${f(comps.lagging[i])}`); };
    r.onmousemove=fn; r.ontouchstart=fn; r.ontouchmove=fn; r.onmouseleave=hideTip;
  });
}
drawComposite('chartKR', D.compositesKR);
drawComposite('chartUS', D.compositesUS);
(function(){
  const cl=document.getElementById('catLegend');
  Object.entries(D.catLabel).forEach(([k,v])=>{cl.innerHTML+=`<span><i class="dot" style="background:${D.catColors[k]}"></i>${v}종합</span>`;});
})();

// ── 공식 지수 검증 패널 ──
(function(){
  if(!D.official || !D.official.some(o=>o.phase!=='—')){
    document.getElementById('agree').innerHTML='한국은행 공식 지수 데이터가 없습니다 (ECOS 키 확인).'; return;
  }
  document.getElementById('agree').innerHTML =
    `우리 판정과 한국은행 공식 국면 <b>일치율 ${D.meta.agreement}%</b> `
    + `<span style="color:var(--mut)">(겹치는 달 기준)</span>`;
  function fillRibbon(elId, arr){
    const el=document.getElementById(elId);
    arr.forEach((ph,i)=>{
      const c=document.createElement('div'); c.className='cell';
      c.style.background=D.phaseColors[ph]||'#444';
      const mo=D.months[i].slice(0,7);
      if(D.months[i].slice(5,7)==='01'){const y=document.createElement('div');y.className='yr';y.textContent=D.months[i].slice(0,4);c.appendChild(y);}
      const fn=e=>showTip(e,`<b>${mo}</b><br>${ph}`);
      c.onmousemove=fn; c.ontouchstart=fn; c.ontouchmove=fn; c.onmouseleave=hideTip;
      el.appendChild(c);
    });
  }
  fillRibbon('ribbonOurs', D.phasesKR.map(p=>p.phase));
  fillRibbon('ribbonBok', D.official.map(p=>p.phase));

  // 순환변동치 라인차트 (100 중심) — 리본과 축 정렬 + 월별 호버
  const lead=D.benchmark.kr_lead_cyclical||[], coin=D.benchmark.kr_coin_cyclical||[];
  const all=[...lead,...coin].filter(v=>v!=null);
  if(all.length){
    const W=1120,H=200,t=12,b=22, n=D.months.length;
    const mn=Math.min(98,...all), mx=Math.max(102,...all);
    const X=i=>((i+0.5)/n)*W;                       // 리본 칸 중심과 정렬
    const Y=v=>t+(H-t-b)*(1-(v-mn)/(mx-mn));
    let svg=`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">`;
    svg+=`<line class="zero" x1="0" y1="${Y(100)}" x2="${W}" y2="${Y(100)}"/>`;
    svg+=`<text x="${W-4}" y="${Y(100)-3}" fill="#9aa0aa" font-size="9" text-anchor="end">기준 100</text>`;
    D.months.forEach((m,i)=>{ const mm=m.slice(5,7);
      if(['01','04','07','10'].includes(mm)){ const op=mm==='01'?0.45:0.16;
        svg+=`<line class="axis" x1="${X(i)}" y1="${t}" x2="${X(i)}" y2="${H-b}" opacity="${op}"/>`; }
      if(mm==='01') svg+=`<text x="${X(i)}" y="${H-6}" fill="#9aa0aa" font-size="10" text-anchor="middle">${m.slice(0,4)}</text>`;
    });
    [['#D85A30',lead],['#1D9E75',coin]].forEach(([col,arr])=>{
      let d='',st=false; arr.forEach((v,i)=>{ if(v==null)return; d+=(st?'L':'M')+X(i).toFixed(1)+' '+Y(v).toFixed(1)+' '; st=true; });
      svg+=`<path d="${d}" fill="none" stroke="${col}" stroke-width="2"/>`;
    });
    for(let i=0;i<n;i++){ svg+=`<rect x="${(i/n*W).toFixed(1)}" y="0" width="${(W/n).toFixed(1)}" height="${H}" fill="transparent" class="cycHover" data-i="${i}"/>`; }
    svg+=`</svg>`;
    const el=document.getElementById('cycChart'); el.innerHTML=svg;
    el.querySelectorAll('.cycHover').forEach(r=>{
      const fn=e=>{ const i=+r.dataset.i, lv=lead[i], cv=coin[i], mo=D.months[i].slice(0,7);
        showTip(e, `<b>${mo}</b><br>선행 ${lv!=null?lv.toFixed(1):'—'} · 동행 ${cv!=null?cv.toFixed(1):'—'}`); };
      r.onmousemove=fn; r.ontouchstart=fn; r.ontouchmove=fn;
      r.onmouseleave=hideTip;
    });
    document.getElementById('cycLegend').innerHTML=
      `<span><i class="dot" style="background:#D85A30"></i>선행지수 순환변동치</span>`
      +`<span><i class="dot" style="background:#1D9E75"></i>동행지수 순환변동치</span>`;
  }

  // 미국: CFNAI(시카고연준) 기준 검증
  if(D.officialUS && D.officialUS.some(o=>o.phase!=='—')){
    document.getElementById('agreeUS').innerHTML =
      `미국 판정과 CFNAI 기준 국면 <b>일치율 ${D.meta.agreement_us}%</b> `
      + `<span style="color:var(--mut)">(겹치는 달 기준 · CFNAI는 판정에 미사용, 검증 전용)</span>`;
    fillRibbon('ribbonOursUS', D.phasesUS.map(p=>p.phase));
    fillRibbon('ribbonCfnai', D.officialUS.map(p=>p.phase));
  } else {
    document.getElementById('agreeUS').innerHTML =
      '<span style="color:var(--mut)">美 CFNAI 데이터가 아직 없습니다 (FRED 키 확인 또는 재실행).</span>';
  }
})();

// ── 선행 리드타임 패널 ──
(function(){
  const lt=D.leadtime; if(!lt||!lt.composite) return;
  const xc=lt.composite, best=lt.compositeBest;
  document.getElementById('ltHead').innerHTML = (best && best.corr!=null)
    ? `한국 선행 종합이 공식 동행을 평균 <b>${best.lag}개월</b> 앞섬 <span style="color:var(--mut)">(최대 상관 ${best.corr} · 전체 이력 ${lt.n_months||'—'}개월 기준)</span>`
    : '데이터가 부족해 리드타임을 추정할 수 없습니다.';
  const corrs=xc.map(c=>c.corr).filter(v=>v!=null).map(Math.abs);
  if(corrs.length){
    const W=760,H=180,pad={l:36,r:12,t:12,b:24}, n=xc.length;
    const mx=Math.max(0.2,...corrs), bw=(W-pad.l-pad.r)/n;
    const Y=v=>pad.t+(H-pad.t-pad.b)*(1-(v+mx)/(2*mx));
    let svg=`<svg viewBox="0 0 ${W} ${H}">`;
    svg+=`<line x1="${pad.l}" y1="${Y(0)}" x2="${W-pad.r}" y2="${Y(0)}" stroke="var(--line)"/>`;
    svg+=`<text x="${pad.l-5}" y="${Y(mx)+3}" fill="#9aa0aa" font-size="9" text-anchor="end">${mx.toFixed(1)}</text>`;
    svg+=`<text x="${pad.l-5}" y="${Y(-mx)+3}" fill="#9aa0aa" font-size="9" text-anchor="end">-${mx.toFixed(1)}</text>`;
    xc.forEach((c,i)=>{
      if(c.corr==null) return;
      const x=pad.l+i*bw+2, y0=Y(0), y1=Y(c.corr);
      const isBest=best&&c.lag===best.lag;
      svg+=`<rect x="${x}" y="${Math.min(y0,y1)}" width="${bw-4}" height="${Math.abs(y1-y0)}" fill="${isBest?'#1D9E75':'#3a6ea5'}"><title>${c.lag}개월: ${c.corr}</title></rect>`;
      svg+=`<text x="${x+(bw-4)/2}" y="${H-9}" fill="#9aa0aa" font-size="9" text-anchor="middle">${c.lag}</text>`;
    });
    svg+=`</svg>`;
    document.getElementById('ltChart').innerHTML=svg;
  }
  let t='<tr><th style="text-align:left;color:#9aa0aa;font-weight:500;padding-right:18px">선행지표</th><th style="color:#9aa0aa;font-weight:500;padding-right:18px">리드타임</th><th style="color:#9aa0aa;font-weight:500">상관</th></tr>';
  (lt.perInd||[]).forEach(r=>{
    t+=`<tr><td style="text-align:left;padding-right:18px">${r.label}</td><td style="text-align:center">${r.best_lag!=null?r.best_lag+'개월':'—'}</td><td style="text-align:center">${r.best_corr!=null?r.best_corr:'—'}</td></tr>`;
  });
  document.getElementById('ltTable').innerHTML=t;
})();

// ── 발표 일정 ──
(function(){
  const s=D.schedule; if(!s||!s.length) return;
  const flag=c=>c==='KR'?'🇰🇷':(c==='US'?'🇺🇸':'');
  const groups=[
    {key:'매 거래일', test:x=>x.freq==='D'},
    {key:'매월 초 (1~10일경)', test:x=>x.freq==='M'&&x.day<=10},
    {key:'매월 중순 (11~20일경)', test:x=>x.freq==='M'&&x.day>=11&&x.day<=20},
    {key:'매월 말 (21일~말일경)', test:x=>x.freq==='M'&&x.day>=21},
    {key:'분기마다', test:x=>x.freq==='Q'},
  ];
  let html='<div style="display:flex;flex-direction:column;gap:10px">';
  groups.forEach(g=>{
    const items=s.filter(g.test); if(!items.length) return;
    const names=items.map(x=>`${flag(x.country)} ${x.label}`).join('  ·  ');
    html+=`<div style="display:flex;gap:10px;align-items:baseline">`
      +`<div style="flex:0 0 132px;color:var(--mut);font-weight:600;font-size:13px">${g.key}</div>`
      +`<div style="font-size:13px;line-height:1.7">${names}</div></div>`;
  });
  document.getElementById('schedule').innerHTML=html+'</div>';
})();

// ── 히트맵 매트릭스 ──
(function(){
  const t=document.getElementById('matrix');
  const fmtVal=v=>{const a=Math.abs(v);
    return a>=10000?Math.round(v).toLocaleString():a>=100?v.toFixed(0):v.toFixed(1);};
  let head='<thead><tr><th class="ind">지표</th>';
  D.months.forEach(m=>{head+=`<th>${m.slice(2,7)}</th>`;});
  head+='</tr></thead>';
  let body='<tbody>';
  ['leading','coincident','lagging'].forEach(cat=>{
    body+=`<tr class="catrow"><td class="ind">${D.catLabel[cat]}</td><td colspan="${D.months.length}"></td></tr>`;
    D.indicators.filter(x=>x.category===cat).forEach(ind=>{
      const vv=ind.values.filter(v=>v!=null);
      const lo=Math.min(...vv), hi=Math.max(...vv), rng=(hi-lo)||1;
      const u=ind.unit?` <span style="color:#5a6069">(${ind.unit})</span>`:'';
      body+=`<tr><td class="ind"><div>${ind.label}${u}${ind.inverted?' <span style="color:#9aa0aa">(역)</span>':''}</div><div style="color:#5a6069;font-size:9px">${ind.id}</div></td>`;
      ind.values.forEach((v,i)=>{
        if(v==null){body+='<td></td>';return;}
        const t01=(v-lo)/rng;
        const col=`hsl(${(210-200*t01).toFixed(0)},55%,${(22+30*t01).toFixed(0)}%)`;
        const tip=`<b>${ind.label}</b><br>${D.months[i].slice(0,7)}: ${fmtVal(v)} ${ind.unit}`;
        body+=`<td style="background:${col}" onmousemove="showTip(event,'${tip}')" ontouchstart="showTip(event,'${tip}')" onmouseleave="hideTip()">${fmtVal(v)}</td>`;
      });
      body+='</tr>';
    });
  });
  body+='</tbody>';
  t.innerHTML=head+body;
})();

}  // ── end render() ──

// 버전 토글 탭
(function(){
  const box=document.getElementById('vertabs');
  VERSIONS.forEach((k,idx)=>{
    const b=document.createElement('button');
    b.className='verbtn'+(idx===0?' on':''); b.dataset.k=k;
    b.textContent='🇰🇷 '+(VLABEL[k]||k);
    b.onclick=()=>{ D=DATA[k];
      box.querySelectorAll('.verbtn').forEach(x=>x.classList.toggle('on', x.dataset.k===k));
      hideTip(); render(); window.scrollTo({top:0,behavior:'smooth'}); };
    box.appendChild(b);
  });
})();

render();
</script></body></html>
"""


def main():
    p = argparse.ArgumentParser(description="월별 대시보드 생성기 (user+claude 토글)")
    p.add_argument("--default", choices=["user", "claude"], default="user",
                   help="기본으로 보일 탭")
    p.add_argument("--since", default="2023-01", help="YYYY-MM 시작")
    p.add_argument("--out", default="dashboard.html")
    args = p.parse_args()
    y, m = args.since.split("-")
    order = ["user", "claude"] if args.default == "user" else ["claude", "user"]
    build(order, date(int(y), int(m), 1), args.out)


if __name__ == "__main__":
    main()
