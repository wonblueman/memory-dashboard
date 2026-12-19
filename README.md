# 메모리 종합 대시보드

반도체(메모리) 주가·가격·수출·실적·자금조달을 한 화면에 모은 대시보드.
공개 링크: https://wonblueman.github.io/memory-dashboard/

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

## 월간 품목별 수출 (관세청)

`notebooks/memory_customs_api_v2.ipynb`를 Colab에서 열어 매달 15일 이후 **모두 실행**.
인증키는 Colab Secrets에 `DATAGO_KEY`로 저장합니다 (노트북·저장소에 키를 적지 마세요, 이 저장소는 공개입니다).
출력된 `exports_by_item` 블록을 Claude에게 주면 스냅샷에 반영합니다.
