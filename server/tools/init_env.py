from pathlib import Path
import base64
import os
import secrets


def main():
    root = Path(__file__).resolve().parents[1]
    settings = root / ".env"
    try:
        fd = os.open(settings, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        print(".env already exists. The existing settings were kept.")
        return

    defaults = (root / ".env.example").read_text(encoding="utf-8").rstrip()
    generated = {
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "ADMIN_PASSWORD": secrets.token_hex(16),
        "SESSION_SECRET": secrets.token_urlsafe(48),
        "FERNET_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
        "STREAM_SIGNING_KEY": secrets.token_urlsafe(48),
    }
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write(defaults + "\n\n")
        out.writelines(f"{key}={value}\n" for key, value in generated.items())
    print("Created .env. Open it locally to find ADMIN_USERNAME and ADMIN_PASSWORD.")


if __name__ == "__main__":
    main()
