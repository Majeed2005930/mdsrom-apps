
import json
import os
import time
import html
import tempfile
import urllib.request
import urllib.error
from urllib.parse import urlsplit

APPS_FILE = "apps.json"
STATE_FILE = "telegram_state.json"

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = "-1005921773697"

MODE = os.getenv("TELEGRAM_MODE", "test").lower().strip()
BATCH_SIZE = 5


def telegram_request(method, payload):
    if not BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is missing.")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            result = json.loads(
                response.read().decode("utf-8")
            )

        if not result.get("ok"):
            raise RuntimeError(
                f"Telegram rejected {method}: {result}"
            )

        return result

    except urllib.error.HTTPError as error:
        details = error.read().decode(
            "utf-8", errors="replace"
        )
        raise RuntimeError(
            f"Telegram HTTP error ({method}): {details}"
        )

    except urllib.error.URLError as error:
        raise RuntimeError(
            f"Telegram connection error: {error}"
        )


def send_telegram(message):
    payload = {
        "chat_id": CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False
    }

    return telegram_request("sendMessage", payload)


def is_valid_image_url(url):
    if not url:
        return False

    try:
        parsed = urlsplit(url)

        return (
            parsed.scheme == "https"
            and bool(parsed.netloc)
            and not any(char.isspace() for char in url)
        )

    except ValueError:
        return False


def send_telegram_photo(photo_url, caption):
    payload = {
        "chat_id": CHAT_ID,
        "photo": photo_url,
        "caption": caption,
        "parse_mode": "HTML"
    }

    return telegram_request("sendPhoto", payload)


def load_state():
    if not os.path.exists(STATE_FILE):
        return {"published_ids": []}

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)

        if not isinstance(state, dict):
            return {"published_ids": []}

        ids = state.get("published_ids", [])

        if not isinstance(ids, list):
            ids = []

        return {
            "published_ids": [
                str(item).strip()
                for item in ids
                if str(item).strip()
            ]
        }

    except (json.JSONDecodeError, OSError) as error:
        raise RuntimeError(
            f"Could not read publishing state: {error}"
        )


def save_state(state):
    directory = os.path.dirname(
        os.path.abspath(STATE_FILE)
    )

    fd, temporary_file = tempfile.mkstemp(
        prefix="telegram_state_",
        suffix=".tmp",
        dir=directory
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(
                state,
                file,
                ensure_ascii=False,
                indent=2
            )
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary_file, STATE_FILE)

    except Exception:
        if os.path.exists(temporary_file):
            os.remove(temporary_file)
        raise


def make_app_message(app):
    name = html.escape(
        str(app.get("name") or "Android Application")
    )

    version = html.escape(
        str(app.get("ver") or "غير محدد")
    )

    category = html.escape(
        str(app.get("cat") or "Android")
    )

    raw_summary = str(
        app.get("summary") or ""
    ).strip()

    summary = html.escape(raw_summary[:600])

    message = (
        "📱 <b>MDSROM Global Hub</b>\n\n"
        f"📦 <b>{name}</b>\n"
        f"🔖 الإصدار: {version}\n"
        f"📂 التصنيف: {category}\n"
    )

    if summary:
        message += f"\n{summary}\n"

    apk_url = str(app.get("apk") or "").strip()

    if apk_url.startswith(("https://", "http://")):
        safe_url = html.escape(apk_url, quote=True)
        message += (
            f'\n⬇️ <a href="{safe_url}">'
            "تحميل التطبيق</a>\n"
        )

    message += (
        '\n🌐 <a href="https://majeedalgwdi.blogspot.com/">'
        "MDSROM Global Hub</a>"
        '\n📢 <a href="https://t.me/majeedsoftpro">'
        "MAJEEDSOFT</a>"
    )

    return message


def publish_app(app):
    message = make_app_message(app)

    icon_url = str(app.get("icon") or "").strip()

    if is_valid_image_url(icon_url):
        try:
            send_telegram_photo(icon_url, message)

            print(
                f"Photo published: {app.get('name', 'Unknown')}"
            )

            return "photo"

        except RuntimeError as error:
            print(
                f"Image failed for {app.get('name', 'Unknown')}: "
                f"{error}"
            )
            print("Trying text fallback...")

    send_telegram(message)

    print(
        f"Text published: {app.get('name', 'Unknown')}"
    )

    return "text"


def test_mode():
    message = (
        "✅ <b>اختبار الربط بنجاح</b>\n\n"
        "تم ربط MDSROM Global Hub بقناة MAJEEDSOFT.\n"
        "هذه رسالة اختبار فقط، ولم يتم نشر أي تطبيق."
    )

    send_telegram(message)

    print("Telegram test message sent successfully.")


def publish_apps():
    if not os.path.exists(APPS_FILE):
        raise FileNotFoundError(
            f"{APPS_FILE} was not found."
        )

    with open(APPS_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Invalid apps.json structure.")

    apps = data.get("apps", [])

    if not isinstance(apps, list):
        raise ValueError(
            "The apps field must be a list."
        )

    state = load_state()
    published = set(state["published_ids"])

    sent = 0
    photo_count = 0
    text_count = 0
    skipped = 0

    for app in apps:
        if sent >= BATCH_SIZE:
            break

        if not isinstance(app, dict):
            skipped += 1
            continue

        identifier = str(
            app.get("id") or ""
        ).strip()

        if not identifier:
            skipped += 1
            continue

        if identifier in published:
            continue

        # Send photo, or text if the image fails.
        result = publish_app(app)

        # Record only after successful Telegram delivery.
        published.add(identifier)

        state["published_ids"] = sorted(published)
        save_state(state)

        sent += 1

        if result == "photo":
            photo_count += 1
        else:
            text_count += 1

        print(
            f"Published {sent}/{BATCH_SIZE}: "
            f"{app.get('name', 'Unknown')}"
        )

        time.sleep(1.2)

    print("\n========== BATCH SUMMARY ==========")
    print(f"Published: {sent}")
    print(f"With images: {photo_count}")
    print(f"Text fallback: {text_count}")
    print(f"Skipped invalid entries: {skipped}")
    print("===================================")


if __name__ == "__main__":

    if MODE == "test":
        test_mode()

    elif MODE == "apps":
        publish_apps()

    else:
        raise ValueError("Invalid TELEGRAM_MODE")
