#!/usr/bin/env python3
"""텔레그램으로 갱신 결과를 보낸다 (GitHub Actions notify.yml에서 실행).

환경변수: TELEGRAM_BOT_TOKEN(필수), TELEGRAM_CHAT_ID(필수),
MESSAGE(보낼 본문). 토큰·키 값은 절대 출력하지 않는다.
"""
import json, os, sys, urllib.request, urllib.parse

LINK = "https://wonblueman.github.io/memory-dashboard/"

def api(token, method, **params):
    data = urllib.parse.urlencode(params).encode() if params else None
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}", data=data, timeout=20) as r:
        return json.load(r)

def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("TELEGRAM_BOT_TOKEN Secret이 없어 알림을 건너뜁니다."); return
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not chat:
        # getUpdates로 찾지 않는다 — 같은 봇을 쓰는 다른 프로그램(예: 자동매매 봇)의 메시지 수신과 충돌할 수 있음
        print("::warning::TELEGRAM_CHAT_ID Secret이 없어 알림을 건너뜁니다."); return
    msg = (os.environ.get("MESSAGE") or "").strip() or "대시보드 갱신 알림"
    if LINK not in msg:
        msg += "\n\n" + LINK
    r = api(token, "sendMessage", chat_id=chat, text=msg[:4000], disable_web_page_preview="true")
    print("전송 완료" if r.get("ok") else f"전송 실패: {r.get('description')}")
    if not r.get("ok"): sys.exit(1)

if __name__ == "__main__":
    main()
