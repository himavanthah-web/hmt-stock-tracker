import json, os, urllib.request, sys
def main():
    token=os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id=os.environ["TELEGRAM_CHAT_ID"]
    req=urllib.request.Request("https://api.telegram.org/bot"+token+"/sendMessage",
        data=json.dumps({"chat_id":chat_id,"text":"HMT STOCK TRACKER — test message. Your Telegram notification channel is connected. This is not a stock alert."}).encode(),
        headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=25) as response:
        result=json.loads(response.read())
    if not result.get("ok") or not result.get("result",{}).get("message_id"): raise RuntimeError("No Telegram confirmation")
    print("Telegram test message accepted.")
if __name__=="__main__":
    try: main()
    except Exception as e: sys.exit("Telegram test failed: "+type(e).__name__)
