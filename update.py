
import json
import urllib.request
import urllib.error
from urllib.parse import urljoin, quote

INDEX_URL = "https://f-droid.org/repo/index-v2.json"
REPO_BASE = "https://f-droid.org/repo/"
USER_AGENT = "MDSROM-Global-Hub/1.0"

def localized(value, fallback=""):
    if isinstance(value, str):
        return value

    if isinstance(value, dict):
        for lang in ("ar", "en-US", "en"):
            if lang in value:
                result = localized(value[lang], fallback)
                if result:
                    return result

        for item in value.values():
            result = localized(item, fallback)
            if result:
                return result

    return fallback

def version_code(version):
    manifest = version.get("manifest") or {}
    try:
        return int(manifest.get("versionCode", 0))
    except (TypeError, ValueError):
        return 0

def make_icon_url(icon):
    if not icon:
        return ""

    if isinstance(icon, dict):
        icon = icon.get("name", "")

    if not isinstance(icon, str) or not icon:
        return ""

    if icon.startswith(("https://", "http://")):
        return icon

    if icon.startswith("/"):
        return "https://f-droid.org" + icon

    if "icons-" in icon:
        return urljoin(REPO_BASE, icon)

    return urljoin(REPO_BASE, "icons-640/" + quote(icon))

def main():
    request = urllib.request.Request(
        INDEX_URL,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": "identity"
        }
    )

    print("Downloading official F-Droid index...")

    with urllib.request.urlopen(request, timeout=180) as response:
        status = response.status
        content_type = response.headers.get("Content-Type", "")
        raw = response.read()

    if status != 200:
        raise RuntimeError(f"HTTP error: {status}")

    if not raw:
        raise RuntimeError("F-Droid returned an empty response")

    if raw.lstrip().startswith(b"<"):
        raise RuntimeError(
            "Received HTML instead of JSON. Check the index URL."
        )

    data = json.loads(raw.decode("utf-8-sig"))

    packages = data.get("packages")

    if not isinstance(packages, dict):
        raise RuntimeError(
            "Invalid F-Droid index: packages object not found"
        )

    apps = []
    skipped = 0

    for package_id, package_data in packages.items():
        try:
            metadata = package_data.get("metadata") or {}
            versions = package_data.get("versions") or {}

            if not isinstance(versions, dict) or not versions:
                skipped += 1
                continue

            latest = max(
                versions.values(),
                key=version_code
            )

            manifest = latest.get("manifest") or {}
            file_info = latest.get("file") or {}

            filename = file_info.get("name", "")

            if not isinstance(filename, str):
                skipped += 1
                continue

            if not filename.lower().endswith(".apk"):
                skipped += 1
                continue

            apk_url = urljoin(REPO_BASE, filename.lstrip("/"))

            size_bytes = file_info.get("size", 0)

            try:
                size_mb = round(float(size_bytes) / 1048576, 2)
            except (TypeError, ValueError):
                size_mb = 0

            categories = metadata.get("categories") or ["General"]

            if not isinstance(categories, list) or not categories:
                categories = ["General"]

            app = {
                "id": str(package_id),
                "name": str(
                    localized(metadata.get("name"), package_id)
                ),
                "summary": str(
                    localized(metadata.get("summary"), "")
                ),
                "description": str(
                    localized(metadata.get("description"), "")
                ),
                "cat": str(categories[0]),
                "categories": categories,
                "ver": str(manifest.get("versionName", "")),
                "versionCode": version_code(latest),
                "size": size_mb,
                "icon": make_icon_url(metadata.get("icon")),
                "apk": apk_url,
                "source": "F-Droid"
            }

            if app["versionCode"] <= 0:
                skipped += 1
                continue

            apps.append(app)

        except (AttributeError, TypeError, ValueError, KeyError):
            skipped += 1
            continue

    if not apps:
        raise RuntimeError(
            "No valid APK entries were extracted. "
            "The old apps.json will not be replaced."
        )

    apps.sort(key=lambda app: app["name"].lower())

    output = {
        "source": "F-Droid",
        "source_index": INDEX_URL,
        "count": len(apps),
        "apps": apps
    }

    with open("apps.json", "w", encoding="utf-8") as file:
        json.dump(
            output,
            file,
            ensure_ascii=False,
            separators=(",", ":")
        )

    print("--------------------------------")
    print(f"SUCCESS: {len(apps)} apps extracted")
    print(f"SKIPPED: {skipped}")
    print("Created apps.json successfully")
    print("--------------------------------")

if __name__ == "__main__":
    main()
