#!/usr/bin/env python3
"""관세청 품목별 수출(getItemtradeList) → data/customs.js

GitHub Actions가 매달 15~25일 매일 실행. 키는 저장소 Secrets의 DATAGO_KEY.
대시보드는 data/customs.js 의 window.CUSTOMS_EXPORTS 가 스냅샷의
monthly.exports_by_item 보다 최신이면 그것을 표시한다.
검산(개별합=총계) 실패·미공개 달은 넣지 않는다. 노트북 v2와 같은 규칙.
"""
import json, os, sys, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import date, timedelta, timezone, datetime

URLS = ["https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList",
        "http://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"]  # https 우선, 안 되면 http
KEY = os.environ.get("DATAGO_KEY", "").strip()
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "customs.js")

ITEMS = [  # (이름, 호출 HS4, 매칭: 문자열=10단위 일치 / 리스트=접두어 합산)
    ("DRAM", "8542", "8542321010"), ("NAND", "8542", "8542321030"),
    ("MCP", "8542", "8542323000"), ("MCOs", "8542", "8542324000"),
    ("로직", "8542", ["854231"]), ("기타IC", "8542", ["854239"]),
    ("모듈", "8473", "8473304060"), ("SSD", "8523", "8523511000"),
]
ORDER = [k for k, *_ in ITEMS]
MEMORY_CORE = ["DRAM", "NAND", "MCP"]
_cache = {}

def fetch(hs4, ym):
    if (hs4, ym) in _cache: return _cache[(hs4, ym)]
    q = urllib.parse.urlencode({"serviceKey": KEY, "strtYymm": ym, "endYymm": ym, "hsSgn": hs4})
    body, errs = None, []
    for i in range(3):
        for url in URLS:
            try:
                with urllib.request.urlopen(f"{url}?{q}", timeout=30) as r: body = r.read(); break
            except Exception as e:
                errs.append(f"{url.split(':')[0]}: {e}")
        if body is not None: break
        time.sleep(3 * (i + 1))
    if body is None: raise RuntimeError(f"{ym}/{hs4}: 응답 없음 — {' | '.join(errs[-2:])}")
    root = ET.fromstring(body)
    err = root.findtext(".//errMsg")
    if err: raise RuntimeError(f"{ym}/{hs4}: API 오류 — {err} / {root.findtext('.//returnAuthMsg')}")
    code = root.findtext(".//resultCode")
    if code in ("03", "04"): out = ([], None)
    elif code not in ("00", None): raise RuntimeError(f"{ym}/{hs4}: [{code}] {root.findtext('.//resultMsg')}")
    else:
        rows, total = [], None
        for it in root.iter("item"):
            hs = (it.findtext("hsCode") or "").strip()
            e, w = int(it.findtext("expDlr") or 0), int(it.findtext("expWgt") or 0)
            if hs == "-": total = e
            else: rows.append((hs, e, w))
        out = (rows, total)
    _cache[(hs4, ym)] = out
    return out

def match(rows, spec):
    sel = [x for x in rows if x[0] == spec] if isinstance(spec, str) else \
          [x for x in rows if len(x[0]) == 10 and any(x[0].startswith(p) for p in spec)]
    return sum(x[1] for x in sel), sum(x[2] for x in sel)

def shift(y, m, d):
    m += d
    while m <= 0: m += 12; y -= 1
    while m > 12: m -= 12; y += 1
    return y, m

def main():
    if not KEY: sys.exit("DATAGO_KEY 가 없습니다 (저장소 Settings → Secrets → Actions)")
    today = datetime.now(timezone(timedelta(hours=9))).date()     # 한국 날짜
    ey, em = shift(today.year, today.month, -(2 if today.day < 15 else 1))
    months = [shift(ey, em, -i) for i in range(24, -1, -1)]      # 25개월: 최근 12개월 + 전년 동월
    data, excluded = {}, []
    for y, m in months:
        ym = f"{y}{m:02d}"
        rows, total = fetch("8542", ym)
        if not rows: excluded.append((ym, "8542 미공개")); continue
        s = sum(x[1] for x in rows)
        if total is not None and abs(s - total) >= 1_000_000:
            excluded.append((ym, f"검산 실패 {s/1e8:.2f}≠{total/1e8:.2f}억")); continue
        amt, wgt, missing = {}, {}, []
        for k, hs4, spec in ITEMS:
            r = rows if hs4 == "8542" else fetch(hs4, ym)[0]
            if not r: missing.append(hs4)
            amt[k], wgt[k] = match(r, spec)
        if missing: excluded.append((ym, f"{','.join(sorted(set(missing)))} 미공개")); continue
        data[ym] = {"amt": amt, "wgt": wgt, "total": total if total is not None else s}
        print(ym, "✓", " ".join(f"{k}={amt[k]/1e8:.1f}" for k in ORDER))
    for ym, why in excluded: print(ym, "제외 —", why)
    if not data: sys.exit("확정된 달이 없습니다")

    yms = sorted(data)
    show = yms[-12:]
    lab = lambda ym: f"{ym[:4]}-{ym[4:]}"
    py = lambda ym: f"{int(ym[:4]) - 1}{ym[4:]}"
    def amt(ym, k):
        if ym not in data: return None
        a = data[ym]["amt"]; return sum(a[x] for x in MEMORY_CORE) if k == "메모리칩" else a[k]
    def asp(ym, k):
        w = data[ym]["wgt"][k]; return round(data[ym]["amt"][k] / w) if w else None
    def pct(a, b): return None if (a is None or not b) else round((a / b - 1) * 100, 1)

    block = {
        "class": "measured", "label": "품목별 반도체 수출 (HS 10단위 분해)",
        "as_of": lab(yms[-1]),
        "src": "관세청 getItemtradeList · HS 8542 10단위 + 8473(모듈) + 8523(SSD) 직접 조회 (월 확정) · GitHub Actions 자동 수집 "
               + today.isoformat(),
        "unit": "억달러",
        "codes": {"DRAM": "8542321010", "NAND": "8542321030", "MCP": "8542323000(HBM포함)", "MCOs": "8542324000",
                  "로직": "8542.31계열", "기타IC": "8542.39계열", "모듈": "8473304060(디램모듈)", "SSD": "8523511000(솔리드스테이트)"},
        "order": ORDER,
        "series": [{"m": lab(ym), **{k: round(amt(ym, k) / 1e8, 2) for k in ORDER}} for ym in show],
        "asp": {"class": "derived", "unit": "$/kg", "note": "△ 금액÷중량 역산. 방향성만.",
                "series": [{"m": lab(ym), **{k: asp(ym, k) for k in ORDER}} for ym in show]},
        "yoy": {"class": "derived", "unit": "%",
                "series": [{"m": lab(ym), **{k: pct(amt(ym, k), amt(py(ym), k)) for k in ORDER + ["메모리칩"]}} for ym in show]},
        "memory_total": {"class": "derived", "def": "+".join(MEMORY_CORE),
                         "series": [{"m": lab(ym), "v": round(amt(ym, "메모리칩") / 1e8, 2),
                                     "share_of_8542": round(amt(ym, "메모리칩") / data[ym]["total"] * 100, 1)} for ym in show]},
        "excluded": [{"m": lab(ym), "why": w} for ym, w in excluded],
        "note": "HBM은 MCP(8542323000)에 포함(분리불가). 모듈=8473, SSD=8523.51(별도호출). 산업부 총액과 다름. 최근 12개월.",
    }
    js = ("/* 자동 생성 — scripts/customs.py (GitHub Actions). 손으로 고치지 마세요. */\n"
          "window.CUSTOMS_EXPORTS = " + json.dumps(block, ensure_ascii=False, indent=1) + ";\n")
    old = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else ""
    strip = lambda s: "\n".join(l for l in s.splitlines() if '"src"' not in l)   # 수집일만 바뀐 경우는 커밋 안 함
    if strip(old) == strip(js): print("변화 없음"); return
    open(OUT, "w", encoding="utf-8").write(js)
    print("갱신:", block["as_of"])

if __name__ == "__main__":
    main()
