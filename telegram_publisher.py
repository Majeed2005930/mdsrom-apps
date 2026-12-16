
import json
import os
import time
import html
import urllib.request
import urllib.error

APPS_FILE = "apps.json"
STATE_FILE = "telegram_state.json"

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = "-1005921773697"

MODE = os.getenv("TELEGRAM_MODE", "test").lower()
BATCH_SIZE = 5


def send_telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    payload = {
        "chat_id": CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False
    }

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))

        if not result.get("ok"):
            raise RuntimeError("Telegram rejected the message.")

    except urllib.error.HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram HTTP error: {details}")


def load_state():
    if not os.path.exists(STATE_FILE):
        return {"published_ids": []}

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        state = json.load(file)

    if not isinstance(state, dict):
        return {"published_ids": []}

    if not isinstance(state.get("published_ids"), list):
        state["published_ids"] = []

    return state


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)


def make_app_message(app):
    name = html.escape(str(app.get("name") or "Android Application"))
    version = html.escape(str(app.get("ver") or "غير محدد"))
    category = html.escape(str(app.get("cat") or "Android"))
    summary = html.escape(str(app.get("summary") or ""))

    message = (
        "📱 <b>MDSROM Global Hub</b>\n\n"
        f"📦 <b>{name}</b>\n"
        f"🔖 الإصدار: {version}\n"
        f"📂 التصنيف: {category}\n"
    )

    if summary:
        message += f"\n{summary[:700]}\n"

    apk_url = str(app.get("apk") or "").strip()

    if apk_url.startswith(("https://", "http://")):
        safe_url = html.escape(apk_url, quote=True)
        message += f'\n⬇️ <a href="{safe_url}">تحميل التطبيق</a>\n'

    message += (
        '\n🌐 <a href="https://majeedalgwdi.blogspot.com/">MDSROM Global Hub</a>'
        '\n📢 <a href="https://t.me/majeedsoftpro">MAJEEDSOFT</a>'
    )

    return message[:4000]


def test_mode():
    message = (
        "✅ <b>اختبار الربط بنجاح</b>\n\n"
        "تم ربط MDSROM Global Hub بقناة MAJEEDSOFT.\n"
        "هذه رسالة اختبار فقط، ولم يتم نشر أي تطبيق."
    )

    send_telegram(message)
    print("Telegram test message sent successfully.")


def publish_apps():
    with open(APPS_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)

    apps = data.get("apps", [])

    state = load_state()
    published = set(str(x) for x in state["published_ids"])

    sent = 0

    for app in apps:
        if sent >= BATCH_SIZE:
            break

        if not isinstance(app, dict):
            continue

        identifier = str(
            app.get("id") or app.get("apk") or app.get("name") or ""
        )

        if not identifier or identifier in published:
            continue

        send_telegram(make_app_message(app))

        published.add(identifier)
        state["published_ids"] = sorted(published)
        save_state(state)

        sent += 1
        print(f"Published application {sent}/{BATCH_SIZE}")
        time.sleep(1.2)

    print(f"Batch finished. Published: {sent}")


if __name__ == "__main__":
    if MODE == "test":
        test_mode()
    elif MODE == "apps":
        publish_apps()
    else:
        raise ValueError("Invalid TELEGRAM_MODE")
