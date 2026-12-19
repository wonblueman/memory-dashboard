#!/usr/bin/env python3
"""네이버 증권 리서치(https://stock.naver.com/research)에서 최근 반도체 관련 증권사 리포트를 모은다.

사용: python3 scripts/naver_research.py [--days 10] [--json]
- 산업분석: 반도체(semiconductor)·전기전자·IT 분류
- 국내종목: 삼성전자·SK하이닉스 등 WATCH 종목 (목표주가·투자의견 포함)
정기 갱신 때 컨센서스·목표가·전망 근거로 참고한다. 접속 호스트: stock.naver.com
"""
import json, re, sys, html, argparse, urllib.request, datetime as dt

API = "https://stock.naver.com/api/stockSecurity/researches/v2/{kind}?index={i}&size=50"
INDUSTRY = {"semiconductor", "electronics", "it"}
WATCH = {"005930": "삼성전자", "000660": "SK하이닉스", "042700": "한미반도체",
         "403870": "HPSP", "240810": "원익IPS", "039030": "이오테크닉스", "058470": "리노공업"}

def get(kind, i):
    req = urllib.request.Request(API.format(kind=kind, i=i), headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(req, timeout=20))

def text(c, n=400):
    t = html.unescape(re.sub(r"<[^>]+>", " ", c or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:n] + ("…" if len(t) > n else "")

def collect(kind, since, keep, max_pages=40):
    out = []
    for i in range(max_pages):
        d = get(kind, i)
        items = d.get("items", [])
        for it in items:
            if it["writeDate"] >= since and keep(it):
                out.append(it)
        if not items or items[-1]["writeDate"] < since or not d.get("hasNext"):
            break
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    since = (dt.date.today() - dt.timedelta(days=a.days)).isoformat()
    ind = collect("industry", since, lambda it: it.get("industry") in INDUSTRY)
    com = collect("company", since, lambda it: it.get("itemCode") in WATCH)
    if a.json:
        json.dump({"since": since, "industry": ind, "company": com}, sys.stdout, ensure_ascii=False, indent=1)
        return
    print(f"# 네이버 증권 리서치 — {since} 이후 반도체 관련\n")
    print(f"## 국내종목 ({len(com)}건)")
    for it in com:
        gp = f"{int(it['goalPrice']):,}원" if (it.get("goalPrice") or "0").isdigit() and int(it["goalPrice"]) else "목표가 없음"
        print(f"- {it['writeDate']} {it['itemName']} | {it['brokerName']} | {it.get('opinionText') or '-'} {gp} | {it['title']}")
        print(f"  {text(it.get('content'))}")
    print(f"\n## 산업분석 ({len(ind)}건)")
    for it in ind:
        print(f"- {it['writeDate']} [{it['industryKoreanName']}] {it['brokerName']} {it.get('analystName','')} | {it['title']}")
        print(f"  {text(it.get('content'))}")

if __name__ == "__main__":
    main()
