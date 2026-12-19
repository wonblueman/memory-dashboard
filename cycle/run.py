#!/usr/bin/env python3
"""경기순환 대시보드 — 수집부터 HTML 생성까지 한 번에 (Colab 노트북 실행 셀과 같은 동작).

GitHub Actions(.github/workflows/cycle.yml)가 매주 월요일 08:00 KST에 실행한다.
환경변수: FRED_API_KEY, ECOS_API_KEY 또는 둘을 함께 담은 CYCLE (저장소 Secrets). 결과: cycle/index.html
"""
from __future__ import annotations

import os
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("CYCLE_DB", os.path.join(HERE, "cycle.db"))

import core, pipeline, build_dashboard  # noqa: E402

DEFAULT_TAB = "user"       # 처음 보일 탭
DISPLAY_SINCE = "2023-01"  # 화면 표시 시작(리본·히트맵)
SINCE = "2000-01"          # 수집 시작 (장기 백필)
MAX_MOCK_RATIO = 0.3       # 데모값으로 빠진 지표가 이 비율을 넘으면 실패 처리(덮어쓰지 않음)

# 저장소 Secret 하나(CYCLE)에 두 키를 함께 넣은 경우: 모양으로 구분한다.
#   FRED 키 = 소문자/숫자 32자,  ECOS 키 = 대문자/숫자 20자 안팎
import re
for tok in re.findall(r"[A-Za-z0-9]{16,}", os.environ.get("CYCLE", "")):
    if re.fullmatch(r"[0-9a-f]{32}", tok) and not pipeline.FRED_KEY:
        pipeline.FRED_KEY = tok
    elif re.fullmatch(r"[0-9A-Z]{16,24}", tok) and not pipeline.ECOS_KEY:
        pipeline.ECOS_KEY = tok
print(f"키 확인: FRED {'있음' if pipeline.FRED_KEY else '없음'}, ECOS {'있음' if pipeline.ECOS_KEY else '없음'}")

if not pipeline.FRED_KEY or not pipeline.ECOS_KEY:
    sys.exit("FRED_API_KEY / ECOS_API_KEY 환경변수가 없습니다. 저장소 Secrets를 확인하세요.")

# 수집 실패로 데모값(mock)이 쓰인 지표를 기록
mocked: list[str] = []
_orig_mock = pipeline._mock
def _tracking_mock(ind, today):
    mocked.append(ind.id)
    return _orig_mock(ind, today)
pipeline._mock = _tracking_mock

y, m = SINCE.split("-")
pipeline.BACKFILL_SINCE = date(int(y), int(m), 1)

if os.path.exists(core.DB_PATH):
    os.remove(core.DB_PATH)
conn = core.db()
seen, total = set(), 0
for rn in ["user", "claude"]:
    for ind in pipeline.load_registry(rn):
        if ind.id in seen:
            continue
        seen.add(ind.id)
        total += core.upsert(conn, pipeline.COLLECTORS[ind.source](ind, date.today()))
print(f"수집 완료: {total}건, 지표 {len(seen)}개")

print("\n최근값 확인:")
for iid in sorted(seen):
    s = core.load_series(conn, iid, n=1)
    print(f"   {iid}: {s[-1] if s else '없음'}{'  ← 데모값' if iid in mocked else ''}")

mocked = sorted(set(mocked))
if mocked:
    print(f"\n데모값으로 대체된 지표 {len(mocked)}개: {', '.join(mocked)}")
if len(mocked) > MAX_MOCK_RATIO * len(seen):
    sys.exit("데모값 비율이 너무 높아 대시보드를 갱신하지 않습니다 (키 또는 접속 문제 가능).")

out = os.path.join(HERE, "index.html")
order = ["user", "claude"] if DEFAULT_TAB == "user" else ["claude", "user"]
dy, dm = DISPLAY_SINCE.split("-")
build_dashboard.build(order, date(int(dy), int(dm), 1), out)
print("생성:", out)
