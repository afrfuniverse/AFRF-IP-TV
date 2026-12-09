import os
from pathlib import Path

from .android_release import APK_FILENAME, APK_VERSION


def required_setting(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Set {name} before starting the server.")
    return value

class Settings:
    app_env = os.getenv("APP_ENV", "production").lower()
    database_url = required_setting("DATABASE_URL")
    admin_username = os.getenv("ADMIN_USERNAME", "admin")
    admin_password = required_setting("ADMIN_PASSWORD")
    session_secret = required_setting("SESSION_SECRET")
    fernet_key = required_setting("FERNET_KEY")
    stream_signing_key = required_setting("STREAM_SIGNING_KEY")
    vod_cleanup_enabled = os.getenv("VOD_CLEANUP_ENABLED", "true").strip().lower() == "true"
    admin_secure_cookies = os.getenv("ADMIN_SECURE_COOKIES", "true").strip().lower() == "true"
    product_name = os.getenv("IPTV_BRAND", "AFRF IP TV").strip() or "AFRF IP TV"
    android_app_name = os.getenv("ANDROID_APP_NAME", "AFRF IP TV").strip() or "AFRF IP TV"
    android_app_version = os.getenv("ANDROID_APP_VERSION", APK_VERSION).strip() or APK_VERSION
    android_apk_path = Path(os.getenv("ANDROID_APK_PATH") or f"/app/downloads/{APK_FILENAME}")
    lab_source_url = os.getenv("LAB_SOURCE_URL", "").strip()
    block_keywords = [x.strip().lower() for x in os.getenv("BLOCK_KEYWORDS", "adult,18+,xxx").split(",") if x.strip()]
    allow_private_upstreams = os.getenv("ALLOW_PRIVATE_UPSTREAMS", "false").lower() == "true"
    transcode_dir = os.getenv("TRANSCODE_DIR", "/tmp/hotel-iptv-transcode")
    transcode_idle_seconds = int(os.getenv("TRANSCODE_IDLE_SECONDS", "90"))
    ffprobe_timeout_seconds = int(os.getenv("FFPROBE_TIMEOUT_SECONDS", "15"))
    tv_device_registration = os.getenv("TV_DEVICE_REGISTRATION", "true").strip().lower() == "true"
    tv_verified_only = os.getenv("TV_VERIFIED_ONLY", "true").strip().lower() == "true"
    transcode_start_timeout_seconds = int(os.getenv("TRANSCODE_START_TIMEOUT_SECONDS", "45"))
    transcode_profile = os.getenv("TRANSCODE_PROFILE", "lab_compat" if app_env == "lab" else "balanced").lower()
    vod_media_root = os.getenv("VOD_MEDIA_ROOT", "/media/vod")
    vod_upload_max_bytes = int(os.getenv("VOD_UPLOAD_MAX_BYTES", str(20 * 1024 * 1024 * 1024)))

settings = Settings()
