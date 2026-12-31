"""Pair a personal Telegram bot without exposing credentials."""
import getpass, json, secrets, time
from urllib import request
def main():
    token = getpass.getpass("BotFather token (hidden): ").strip()
    if not token or ":" not in token: raise ValueError("Missing bot token")
    def call(method, data):
        req=request.Request(f"https://api.telegram.org/bot{token}/{method}",data=json.dumps(data).encode(),headers={"Content-Type":"application/json"})
        with request.urlopen(req, timeout=25) as res: reply=json.loads(res.read())
        if not reply.get("ok"): raise RuntimeError("Telegram rejected the request")
        return reply["result"]
    bot=call("getMe",{})
    code=secrets.token_hex(6)
    print(f"Open https://t.me/{bot['username']} and send exactly: /start {code}",flush=True)
    deadline=time.monotonic()+120
    offset=None
    while time.monotonic()<deadline:
        data={"timeout":15,"allowed_updates":["message"]}
        if offset is not None: data["offset"]=offset
        for u in call("getUpdates",data):
            offset=u["update_id"]+1
            m=u.get("message",{}); chat=m.get("chat",{})
            if chat.get("type")=="private" and m.get("text")=="/start "+code:
                cid=chat["id"]; print("Verified private chat ID:",cid)
                call("sendMessage",{"chat_id":cid,"text":"HMT tracker test: Telegram pairing successful. Stock alerts start after deployment."})
                print("Test message accepted by Telegram.")
                return
    raise RuntimeError("Pairing timed out; retry")
if __name__=="__main__":
    try: main()
    except Exception as e: raise SystemExit("Telegram pairing stopped: "+type(e).__name__)
