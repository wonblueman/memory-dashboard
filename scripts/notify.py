#!/usr/bin/env python3
"""텔레그램으로 갱신 결과를 보낸다 (GitHub Actions notify.yml에서 실행).

환경변수: TELEGRAM_BOT_TOKEN(필수), TELEGRAM_CHAT_ID(없으면 봇에게 온 최근 메시지에서 찾아 로그에 안내),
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
        ups = api(token, "getUpdates").get("result", [])
        chats = [u.get("message", {}).get("chat", {}).get("id") for u in ups if u.get("message")]
        chats = [c for c in chats if c]
        if not chats:
            print("::warning::채팅 ID를 찾지 못했습니다. 텔레그램에서 봇에게 아무 메시지나 보낸 뒤 다시 실행하세요."); return
        chat = str(chats[-1])
        print(f"::notice::채팅 ID {chat} 를 찾았습니다. 저장소 Secret TELEGRAM_CHAT_ID 로 저장하면 이후 안정적으로 보냅니다.")
    msg = (os.environ.get("MESSAGE") or "").strip() or "대시보드 갱신 알림"
    if LINK not in msg:
        msg += "\n\n" + LINK
    r = api(token, "sendMessage", chat_id=chat, text=msg[:4000], disable_web_page_preview="true")
    print("전송 완료" if r.get("ok") else f"전송 실패: {r.get('description')}")
    if not r.get("ok"): sys.exit(1)

if __name__ == "__main__":
    main()
