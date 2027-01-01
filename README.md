# 통계 대시보드

상위 탭: **🔬 반도체**(한눈에·주간·월간·분기·수시·이벤트·운영) | **🌐 경기순환**. 공개 주소는 그대로 https://wonblueman.github.io/memory-dashboard/

반도체(메모리) 주가·가격·수출·실적·자금조달을 한 화면에 모은 대시보드.
공개 링크: https://wonblueman.github.io/memory-dashboard/

## 데이터 업데이트 규칙 (사용자 지정, 최우선)
- **항상 근거자료(뉴스·증권사 리포트·공식 사이트 등)를 바탕으로 업데이트한다. 정확성이 가장 중요하다.**
- 모든 수치에 출처(`src`)와 날짜를 남긴다. 근거를 못 찾은 값은 넣지 않거나 이전 값을 유지한다(추측 금지).
- 계산값은 `class:"derived"`로 계산식이 드러나게, 추정은 `"estimated"`. 1소스 값은 note에 표시하고 다음 갱신에서 재확인. 상충하는 값은 `conflicts`에 기록.

## 폴더 구조

```
index.html        화면 (탭·차트·검증 로직)
snapshots.js      불러올 스냅샷 목록 ← 새 스냅샷은 여기에 한 줄 추가
data/             주간·수시 스냅샷 data-YYYY-MM-DD.js
notebooks/        관세청 품목별 수출 수집 노트북 (Colab)
```

## 스냅샷이 합쳐지는 방식

`snapshots.js` 목록의 파일을 날짜순으로 불러와 겹쳐 씁니다. 최신 파일에 없는 섹션은
이전 스냅샷 값을 그대로 이어받습니다. 그래서 **과거 파일을 지우면 그 파일에만 있던 값이 사라집니다.**
목록에 있는데 `data/`에 없는 파일은 화면 맨 위 빨간 박스에 파일명으로 표시됩니다.

## 갱신 루틴

1. Claude에게 새 스냅샷 `data-YYYY-MM-DD.js`를 받는다.
2. GitHub에서 `data/` 폴더로 들어가 **Add file → Upload files** 로 올린다.
3. `snapshots.js`를 열어(연필 아이콘) 목록 끝에 `"YYYY-MM-DD",` 한 줄을 추가하고 커밋.
4. 1~2분 뒤 공개 링크에서 Ctrl/Cmd+Shift+R.

## 자동 갱신

- **주가·가격·뉴스**: 매주 월요일 오전 8시(KST) Claude 예약 작업이 지난주 수치를 찾아 새 스냅샷을 `data/`에 올리고 `snapshots.js`에 추가합니다.
- **수출 발표일**: 매달 1~3일(산업부 월간)·11~13일(관세청 1~10일)·15~17일(관세청 전월 확정·세부 지표)·21~23일(1~20일) 발표 직후인 오전 9:10에 Claude가 발표를 확인해 반영합니다. 출처가 부족하면 10:10·11:10에 다시 확인합니다(이미 반영됐거나 발표 전이면 건너뜀).
- **관세청 품목별 수출**: `.github/workflows/customs.yml`이 매달 15~25일 매일 `scripts/customs.py`를 실행해
  `data/customs.js`를 갱신합니다. 스냅샷보다 최신이면 월간 탭에 자동으로 쓰입니다.
  처음 한 번 저장소 **Settings → Secrets and variables → Actions → New repository secret**에
  이름 `CUSTOMS`(또는 `DATAGO_KEY`), 값 data.go.kr '일반 인증키(Decoding)'를 넣어야 합니다. Actions 탭에서 **Run workflow**로 바로 돌려볼 수 있습니다.

## 증권사 리포트 참고 (네이버 증권 리서치)
`python3 scripts/naver_research.py --days 10` → 최근 반도체 산업분석(반도체·전기전자·IT)과 삼성전자·SK하이닉스 등 종목 리포트(목표주가·투자의견·요약)를 출력. 정기 갱신 때 컨센서스·목표가·전망 근거로 쓰고, 인용한 리포트는 스냅샷 news/notes에 "증권사·날짜"로 출처 표시. 또한 스냅샷의 `research`(주간 탭 '📑 최근 증권사 리포트' 표: {src, rows:[{d,b,tgt,op,k}], note})를 최근 2주 리포트로 새로 채운다(배열은 통째로 교체되므로 rows 전체를 다시 씀). 목표가는 targets.samsung/sk.series에 월 단위 행 추가. (stock.naver.com 공개 API, 로그인 불필요)

## 텔레그램 알림
`.github/workflows/notify.yml` + `scripts/notify.py`. 관세청·경기순환 Actions가 끝나면 자동 전송하고, Claude 예약 갱신은 끝날 때
`gh api -X POST repos/wonblueman/memory-dashboard/actions/workflows/notify.yml/dispatches -f ref=main -f "inputs[message]=요약"` 으로 보낸다.
저장소 Secrets: `TELEGRAM_BOT_TOKEN`(BotFather 토큰), `TELEGRAM_CHAT_ID`(선택 — 없으면 notify.yml의 기본 채팅 ID 사용). 기존 봇(예: 자동매매 봇) 토큰을 같이 써도 된다 — 보내기만 하고 getUpdates는 호출하지 않는다.

## 수정·갱신 후 전수 검사 (필수)

무엇이든 바꾼 뒤에는 푸시 전에 `node tools/audit.js`를 실행합니다. 모든 탭을 열어
차트 16개·표 31개가 실제로 그려졌는지(빈 차트, 날짜 역행, 빈 표, undefined/NaN, 섹션 렌더 실패,
없는 스냅샷, 페이지 오류)를 확인하고, 하나라도 실패하면 종료 코드 1을 냅니다. 통과해야만 푸시합니다.
(Chart.js는 CDN 대신 `npm pack chart.js@4.4.1`로 받은 `chart.umd.js` 경로를 인자로 줄 수 있습니다.)

## 월간 품목별 수출 (관세청) — 수동

`notebooks/memory_customs_api_v2.ipynb`를 Colab에서 열어 매달 15일 이후 **모두 실행**.
인증키는 Colab Secrets에 `DATAGO_KEY`로 저장합니다 (노트북·저장소에 키를 적지 마세요, 이 저장소는 공개입니다).
출력된 `exports_by_item` 블록을 Claude에게 주면 스냅샷에 반영합니다.

## 경기순환 대시보드 (🌐 경기순환 탭)

대시보드의 **🌐 경기순환** 탭에서 봅니다(단독 화면: https://wonblueman.github.io/memory-dashboard/cycle/).

`cycle/`은 Colab 노트북 `경기순환_대시보드(fable).ipynb`의 코드(FRED·한국은행 ECOS·yfinance 수집 → 국면 판정 → HTML)를 옮긴 것입니다.
`.github/workflows/cycle.yml`이 **매주 월요일 08:00 KST**에 `cycle/run.py`를 실행해 `cycle/index.html`을 새로 만듭니다
(GitHub 예약 실행은 몇 분~수십 분 늦게 시작될 수 있습니다). 수집이 실패해 데모값 비율이 30%를 넘으면 기존 페이지를 덮어쓰지 않습니다.
저장소 Secret `CYCLE`에 FRED 키와 ECOS 키를 함께(줄바꿈이나 쉼표로 구분) 넣습니다. `FRED_API_KEY`·`ECOS_API_KEY`로 따로 넣어도 됩니다. Actions 탭에서 **Run workflow**로 바로 돌려볼 수 있습니다.
