#!/usr/bin/env python3
"""판정 알고리즘 — 현재 경기 국면 추정.

설계 (Claude 추천):
  1) 동행 종합 → 경기순환시계 4분면 판정
       수준(level, 추세 대비)  ×  모멘텀(최근 방향)
         · 추세 위 + 상승 → 성장
         · 추세 아래 + 상승 → 회복
         · 추세 위 + 하락 → 둔화
         · 추세 아래 + 하락 → 침체
  2) 선행 종합 → 다음 국면 '조기경보'
       선행이 가리키는 모멘텀이 현재와 다르면 전환 예고.
  3) 후행 종합 → 직전 전환 '확인' (false signal 억제).
  역행 지표(실업률 inverted=True)는 부호를 반전해 '상승=확장' 으로 통일.

사용:
  python judge.py --registry claude            # 추천 분류로 판정
  python judge.py --registry user --verbose    # 사용자 분류 + 지표별 방향
"""
from __future__ import annotations

import argparse
from statistics import mean, pstdev

from core import db, load_series
from pipeline import load_registry

EXPANSION = {"회복", "성장"}


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def direction(vals: list[float], win: int = 3) -> float:
    """최근 모멘텀 방향 [-1,1]: (최근 평균 − 직전 평균) / 표준편차."""
    if len(vals) < win + 1:
        return 0.0
    recent = mean(vals[-win:])
    prior = mean(vals[-2 * win:-win]) if len(vals) >= 2 * win else mean(vals[:-win])
    sd = pstdev(vals) or 1.0
    return _clamp((recent - prior) / sd, -1.0, 1.0)


def zlevel(vals: list[float], win: int = 24) -> float:
    """추세 대비 수준 [-3,3]: 선형추세를 제거한 잔차의 z.

    롤링평균은 데이터가 짧을 때 기준선이 추세를 따라 올라가, 반등을 '아직 평균 아래'
    로 오판한다. 선형추세를 빼면(순환변동치 개념) 추세 위로 올라서는 순간을 제대로 잡는다.
    """
    v = vals[-win:]
    n = len(v)
    if n < 6:
        return 0.0
    mx = (n - 1) / 2.0
    sxx = sum((i - mx) ** 2 for i in range(n))
    my = mean(v)
    sxy = sum((i - mx) * (val - my) for i, val in enumerate(v))
    slope = sxy / sxx if sxx else 0.0
    intercept = my - slope * mx
    resid = [val - (intercept + slope * i) for i, val in enumerate(v)]
    sd = pstdev(resid) or 1.0
    return _clamp(resid[-1] / sd, -3.0, 3.0)


# 한국 동행은 z-score 대신 한국은행 동행지수 순환변동치(I16D, 100 중심)를 직접 사용.
KR_COIN_OVERRIDE = "kr_coin_cyclical"


def _cyclical_level_mom(conn, ind_id, as_of):
    """순환변동치(100 중심) → (수준=값−100, 모멘텀=3개월 변화). 데이터 부족 시 None."""
    vals = [v for _, v in load_series(conn, ind_id, n=24, as_of=as_of)]
    if len(vals) < 4:
        return None
    return (vals[-1] - 100.0, vals[-1] - vals[-4])


def quadrant(level_sign: int, mom_sign: int, prev: str | None = None) -> str:
    """4분면 판정. 경계(부호 0)에 걸리면 직전 국면(prev)을 유지해 깜빡임 억제."""
    if prev and prev != "—" and (level_sign == 0 or mom_sign == 0):
        return prev
    if level_sign >= 0 and mom_sign >= 0:
        return "성장"
    if level_sign < 0 and mom_sign >= 0:
        return "회복"
    if level_sign >= 0 and mom_sign < 0:
        return "둔화"
    return "침체"


def sign(x: float, dead: float = 0.05) -> int:
    if x > dead:
        return 1
    if x < -dead:
        return -1
    return 0


def to_yoy(pairs: list[tuple[str, float]], span: int) -> list[float]:
    """(period, value) → 전년동기비 % 리스트. span=12(월)/4(분기)."""
    d = dict(pairs)
    keys = [p for p, _ in pairs]
    out = []
    for p in keys:
        y, m = int(p[:4]), p[5:]
        prev_key = f"{y - 1}-{m}"
        pv = d.get(prev_key)
        if pv and pv > 0:
            out.append((d[p] / pv - 1.0) * 100.0)
    return out


def assess(registry, conn, verbose=False, as_of=None, country=None, prev_phase=None):
    cats = {"leading": [], "coincident": [], "lagging": []}
    rows = []
    for ind in registry:
        if ind.category not in cats:        # benchmark 등은 판정에서 제외
            continue
        if country and ind.country != country:   # 국가 필터 (KR/US)
            continue
        if ind.yoy:                          # 계절성 제거: 전년동기비 변환
            span = 4 if ind.freq == "Q" else 12
            pairs = load_series(conn, ind.id, n=24 + span, as_of=as_of)
            vals = to_yoy(pairs, span)
        else:
            vals = [v for _, v in load_series(conn, ind.id, n=24, as_of=as_of)]
        if len(vals) < 4:
            continue
        d = direction(vals) * (-1 if ind.inverted else 1)
        z = zlevel(vals) * (-1 if ind.inverted else 1)
        cats[ind.category].append((d, z, ind.weight))
        rows.append((ind.id, ind.category, d, z, ind.inverted))

    def wmean(items, idx):
        if not items:
            return 0.0
        num = sum(it[idx] * it[2] for it in items)
        den = sum(it[2] for it in items) or 1.0
        return num / den

    L = wmean(cats["leading"], 0)
    C_mom = wmean(cats["coincident"], 0)
    C_lvl = wmean(cats["coincident"], 1)
    G = wmean(cats["lagging"], 0)

    # 한국 동행: z-score 대신 한국은행 동행지수 순환변동치(I16D) 직접 사용
    coin_src = "composite"
    has_coin = bool(cats["coincident"])
    if country == "KR":
        cm = _cyclical_level_mom(conn, KR_COIN_OVERRIDE, as_of)
        if cm is not None:
            C_lvl, C_mom = cm
            coin_src, has_coin = "official_I16D", True

    phase = predicted = "—"
    warning = confirmed = False
    if has_coin:                                            # 동행 신호가 있어야 판정
        phase = quadrant(sign(C_lvl), sign(C_mom), prev_phase)
        predicted = quadrant(sign(C_lvl), sign(L))          # 선행이 모멘텀을 선반영
        warning = predicted != phase
        confirmed = (phase in EXPANSION and G > 0) or (phase not in EXPANSION and G < 0)

    return {
        "phase": phase, "predicted": predicted, "warning": warning,
        "confirmed": confirmed, "L": L, "C_mom": C_mom, "C_lvl": C_lvl, "G": G,
        "coin_src": coin_src, "rows": rows,
    }


def render(r, registry_name, verbose):
    bar = lambda x: ("+" if x >= 0 else "−") + f"{abs(x):.2f}"
    print(f"┌─ 경기 국면 판정  [{registry_name}] ─────────────────")
    print(f"│  현재 국면 : {r['phase']}   ({'확정' if r['confirmed'] else '미확정'})")
    if r["warning"]:
        print(f"│  ⚠ 전환 예고 : {r['phase']} → {r['predicted']}  (선행지표 선반영)")
    else:
        print(f"│  전환 신호 : 없음 (선행·동행 모멘텀 일치)")
    print(f"│")
    print(f"│  선행 확산 L   : {bar(r['L'])}   (다음 국면 방향)")
    print(f"│  동행 모멘텀 C : {bar(r['C_mom'])}   동행 수준 : {bar(r['C_lvl'])}")
    print(f"│  후행 확산 G   : {bar(r['G'])}   (직전 전환 확인)")
    print(f"└────────────────────────────────────────────")
    if verbose:
        print(f"\n  {'indicator':28s} {'cat':10s} {'dir':>6s} {'level':>6s}  inv")
        for rid, cat, d, z, inv in r["rows"]:
            print(f"  {rid:28s} {cat:10s} {d:>+6.2f} {z:>+6.2f}  {'Y' if inv else ''}")


def phase_history(registry, conn, months: list[str], country=None):
    """월별 시점 판정 이력. months: ['2023-01-01', ...]. country로 KR/US 분리."""
    out = []
    prev = None
    for m in months:
        r = assess(registry, conn, as_of=m, country=country, prev_phase=prev)
        out.append({"month": m, "phase": r["phase"],
                    "warning": r["warning"], "predicted": r["predicted"],
                    "L": r["L"], "C_mom": r["C_mom"], "C_lvl": r["C_lvl"], "G": r["G"]})
        if r["phase"] != "—":
            prev = r["phase"]
    return out


def main():
    p = argparse.ArgumentParser(description="경기 국면 판정")
    p.add_argument("--registry", choices=["user", "claude"], default="claude")
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args()
    registry = load_registry(args.registry)
    conn = db()
    r = assess(registry, conn, args.verbose)
    render(r, args.registry, args.verbose)


if __name__ == "__main__":
    main()
