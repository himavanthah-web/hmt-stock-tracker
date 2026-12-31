#!/usr/bin/env python3
"""Read-only HMT catalogue watcher. Python 3.11+, standard library only."""
import argparse, base64, datetime as dt, http.cookiejar, json, os, re, subprocess, sys, time
from html.parser import HTMLParser
from pathlib import Path
from urllib import request, parse, error, robotparser

BASE = "https://www.hmtwatches.in"
UA = "PersonalHMTStockTracker/1.0"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STATE = Path(os.environ.get("HMT_STATE", "state.json"))
MAX_BYTES = 12_000_000
MAX_SEND = int(os.environ.get("MAX_ALERTS_PER_RUN", "5"))

def now(): return dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
def clean(s): return " ".join(s.split())
def need(k):
    v = os.environ.get(k, "").strip()
    if not v: raise ValueError(f"Missing configuration: {k}")
    return v

class Cards(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0; self.card = None; self.cards = []; self.more = False
    def handle_starttag(self, tag, attrs):
        a = dict(attrs); classes = (a.get("class") or "").split()
        if a.get("id") == "loadMoreBtnData": self.more = True
        if tag == "div" and "bc_p_item" in classes:
            if self.card is not None: raise ValueError("Nested product cards")
            self.card = {"url":"", "text":[], "buy":False, "out":False}; self.depth = 0
        if self.card is None: return
        if tag == "div": self.depth += 1
        c = self.card
        if tag == "a" and "bc_p_name" in classes: c["url"] = a.get("href") or ""
        if a.get("data-original-title") == "Add to Cart" or re.match(r"add_cart\(", a.get("onclick") or ""): c["buy"] = True
        if "outofstock" in classes or a.get("data-original-title") == "Notify Me" or re.match(r"notifyMe\(", a.get("onclick") or ""): c["out"] = True
    def handle_endtag(self, tag):
        if tag == "div" and self.card is not None:
            self.depth -= 1
            if self.depth == 0: self.cards.append(self.card); self.card = None
    def handle_data(self, data):
        if self.card is not None: self.card["text"].append(data)

def parse_catalog(html):
    p = Cards(); p.feed(html); p.close()
    if p.card is not None or not p.cards: raise ValueError("Empty or incomplete catalogue")
    watches = {}
    for c in p.cards:
        url = parse.urljoin(BASE, c["url"])
        u = parse.urlsplit(url)
        match = re.fullmatch(r"/product-(\d+)-([a-zA-Z0-9-]+)", u.path)
        price = re.search(r"\bRS\.?\s*([\d,]+(?:\.\d{1,2})?)", clean(" ".join(c["text"])), re.I)
        if u.scheme != "https" or u.netloc != "www.hmtwatches.in" or not match or not price or c["buy"] == c["out"]:
            raise ValueError("Unrecognized product card; refusing to infer stock")
        i, slug = match.groups()
        product = {"name": slug.replace("-", " ").upper(), "price": price.group(1).replace(",",""), "url": BASE + u.path, "available": c["buy"]}
        if i in watches: raise ValueError("Duplicate product ID")
        watches[i] = product
    return watches, p.more

def fetch():
    jar = http.cookiejar.CookieJar()
    opener = request.build_opener(request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", UA)]
    def get(url, data=None, headers=None):
        req = request.Request(url, data=data, headers=headers or {})
        with opener.open(req, timeout=35) as resp:
            if not resp.geturl().startswith(BASE + "/"): raise ValueError("Unexpected redirect")
            result = resp.read(MAX_BYTES + 1)
            if len(result) > MAX_BYTES: raise ValueError("Response exceeds safe limit")
            return result.decode("utf-8")
    robots = robotparser.RobotFileParser()
    robots.parse(get(BASE + "/robots.txt").splitlines())
    if not all(robots.can_fetch(UA, BASE + path) for path in ("/watches", "/filter_products")):
        raise ValueError("Site robots policy disallows catalogue checks")
    page = get(BASE + "/watches")
    if "/filter_products" not in page: raise ValueError("Catalogue endpoint changed")
    headers = {"X-Requested-With":"XMLHttpRequest", "Referer":BASE+"/watches", "Origin":BASE, "Accept":"application/json"}
    token = next((parse.unquote(c.value) for c in jar if c.name == "XSRF-TOKEN"), None)
    if token: headers["X-XSRF-TOKEN"] = token
    meta = re.search(r'<meta[^>]+name=["\']csrf-token["\'][^>]+content=["\']([^"\']+)', page)
    if meta: headers["X-CSRF-TOKEN"] = meta.group(1)
    # UI's Load More increases cumulative count by one. Start from last successful count when available.
    count = max(1, min(64, int(os.environ.get("HMT_PAGE_COUNT", "8"))))
    delay = max(3, robots.crawl_delay(UA) or 0)
    while True:
        time.sleep(delay)
        data = parse.urlencode({"load_more_count":count, "menu_val":"", "availability_filter":-1}).encode()
        payload = json.loads(get(BASE+"/filter_products", data, headers))
        if not payload.get("status"): raise ValueError("Catalogue server returned failure")
        products, more = parse_catalog(payload["html"])
        print(f"Catalogue count {count}: {len(products)} products, {sum(w['available'] for w in products.values())} available; more={more}", flush=True)
        if not more: return products
        if count >= 64: raise ValueError("Catalogue exceeds configured safety ceiling")
        count = min(count*2, 64)

def load():
    if not STATE.exists(): return {"products":{}, "pending":{}, "attempted":{}}
    data = json.loads(STATE.read_text())
    if not all(isinstance(data.get(k),dict) for k in ("products","pending","attempted")):
        raise ValueError("Invalid state; do not delete it to restart")
    return data

def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, sort_keys=True, indent=2) + "\n")
    tmp.replace(STATE)
    if os.environ.get("GIT_PERSIST") == "1":
        subprocess.run(["git","add","--",str(STATE)],check=True)
        result = subprocess.run(["git","diff","--cached","--quiet"])
        if result.returncode == 1:
            subprocess.run(["git","commit","-m","Update HMT stock state [skip ci]"],check=True)
            subprocess.run(["git","push"],check=True)
        elif result.returncode: raise RuntimeError("Git state check failed")

def compare(state, current, stamp):
    old = state["products"]; pending = state["pending"]; has_baseline = bool(old)
    for i, w in current.items():
        prior = old.get(i)
        if w["available"] and has_baseline and (prior is None or not prior["available"]):
            pending[i] = {"event": "Newly listed in stock" if prior is None else "Back in stock", **w, "checked":stamp}
        if not w["available"]: pending.pop(i, None)
        elif i in pending: pending[i].update(w)
        old[i] = w
    # Missing cards do not imply out-of-stock. Don't alert about a vanished product.
    for i in set(pending) - set(current): pending.pop(i, None)
    return state

def validate_channel():
    channel = need("ALERT_CHANNEL")
    if channel not in ("whatsapp","sms","telegram"): raise ValueError("Unknown ALERT_CHANNEL")
    if channel == "telegram":
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", need("TELEGRAM_BOT_TOKEN")): raise ValueError("Invalid Telegram bot token")
        if not re.fullmatch(r"[1-9]\d*",need("TELEGRAM_CHAT_ID")): raise ValueError("Telegram destination must be a private chat ID")
        return channel
    if os.environ.get("ALLOW_PAID_MESSAGES") != "yes": raise ValueError("Paid messaging is disabled; explicit approval is required")
    if channel == "whatsapp":
        for k in ("WA_TOKEN","WA_PHONE_ID","WA_RECIPIENT","WA_TEMPLATE","WA_GRAPH_VERSION"): need(k)
        if not re.fullmatch(r"v\d+\.\d+", need("WA_GRAPH_VERSION")): raise ValueError("Invalid Graph API version")
        if not need("WA_PHONE_ID").isdigit() or not re.fullmatch(r"[1-9]\d{7,14}",need("WA_RECIPIENT")): raise ValueError("Invalid WhatsApp phone configuration")
    else:
        for k in ("TWILIO_ACCOUNT_SID","TWILIO_AUTH_TOKEN","TWILIO_FROM","SMS_RECIPIENT"): need(k)
        if not re.fullmatch(r"AC[a-fA-F0-9]{32}",need("TWILIO_ACCOUNT_SID")) or not re.fullmatch(r"\+[1-9]\d{7,14}",need("SMS_RECIPIENT")): raise ValueError("Invalid SMS phone configuration")
    return channel

def send(channel, w):
    if channel == "telegram":
        message = f"HMT STOCK ALERT\n{w['event']}\n{w['name']}\nPrice: ₹{w['price']}\nBuy: {w['url']}\nChecked: {w['checked']}\nStock can change."
        req = request.Request("https://api.telegram.org/bot"+need("TELEGRAM_BOT_TOKEN")+"/sendMessage",
            data=json.dumps({"chat_id":need("TELEGRAM_CHAT_ID"),"text":message,"link_preview_options":{"is_disabled":True}}).encode(),
            headers={"Content-Type":"application/json"})
    elif channel == "whatsapp":
        body = {"messaging_product":"whatsapp","to":need("WA_RECIPIENT"),"type":"template","template":{
            "name":need("WA_TEMPLATE"), "language":{"code":os.environ.get("WA_LANGUAGE","en_US")},
            "components":[{"type":"body","parameters":[{"type":"text","text":x} for x in
            (w["name"], "INR "+w["price"],w["event"],w["url"],w["checked"])]}]}}
        req = request.Request("https://graph.facebook.com/"+need("WA_GRAPH_VERSION")+"/"+need("WA_PHONE_ID")+"/messages",
            data=json.dumps(body).encode(),headers={"Authorization":"Bearer "+need("WA_TOKEN"),"Content-Type":"application/json"})
    else:
        sid = need("TWILIO_ACCOUNT_SID")
        auth = base64.b64encode((sid+":"+need("TWILIO_AUTH_TOKEN")).encode()).decode()
        body = f"HMT {w['event']}: {w['name']}, INR {w['price']}. {w['url']} ({w['checked']})"
        req = request.Request(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            data=parse.urlencode({"To":need("SMS_RECIPIENT"),"From":need("TWILIO_FROM"),"Body":body}).encode(),
            headers={"Authorization":"Basic "+auth})
    with request.urlopen(req, timeout=25) as resp:
        payload = json.loads(resp.read())
    if channel == "telegram" and (not payload.get("ok") or not payload.get("result",{}).get("message_id")): raise ValueError("No Telegram message receipt")
    if channel == "whatsapp" and not payload.get("messages"): raise ValueError("No API receipt")
    if channel == "sms" and (not payload.get("sid") or payload.get("status") in ("failed","undelivered")): raise ValueError("No successful SMS submission")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scan-only", action="store_true", help="No state changes or messages")
    parser.add_argument("--baseline", action="store_true", help="Save baseline, no messaging")
    args = parser.parse_args()
    channel = None if args.scan_only or args.baseline else validate_channel()
    products = fetch()
    if args.scan_only:
        for w in products.values():
            if w["available"]: print(f"{w['name']} | INR {w['price']} | {w['url']}")
        return
    state = load()
    compare(state, products, now())
    save(state)
    if args.baseline: return
    for i in list(state["pending"])[:max(0,min(MAX_SEND,20))]:
        w = state["pending"].pop(i)
        # Persist before sending: at-most-once attempts even if process or network dies.
        # Uncertain attempts are not automatically retried; review logs/state manually.
        state["attempted"][i] = {"event":w["event"],"checked":w["checked"],"status":"attempting"}
        save(state)
        try:
            send(channel, w)
        except error.HTTPError as e:
            state["attempted"][i]["status"] = f"http_{e.code}"
            if 400 <= e.code < 500 and e.code != 429: state["pending"][i] = w
            elif e.code == 429: state["pending"][i] = w
            save(state)
            raise RuntimeError(f"Provider rejected request: HTTP {e.code}; review account configuration") from None
        except Exception:
            state["attempted"][i]["status"] = "uncertain"
            save(state)
            raise RuntimeError("Message outcome uncertain; no automatic retry to avoid duplicate") from None
        state["attempted"][i]["status"] = "accepted"
        save(state)
        print(f"Provider accepted alert for ID {i}")
if __name__ == "__main__":
    try: main()
    except error.HTTPError as e: sys.exit(f"HTTP {e.code}; stopping without further requests")
    except (ValueError, RuntimeError) as e: sys.exit(f"Tracker stopped: {e}")
    except Exception as e: sys.exit(f"Tracker stopped: {type(e).__name__}")
