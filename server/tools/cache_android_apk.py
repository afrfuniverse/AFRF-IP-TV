from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from app.android_release import APK_FILENAME, APK_SHA256, APK_URL


def main():
    directory = Path("/app/downloads")
    directory.mkdir(parents=True, exist_ok=True)
    digest = sha256()
    pending = None
    try:
        # Keep the published release available locally after image build.
        with urlopen(APK_URL, timeout=30) as response:
            with NamedTemporaryFile(dir=directory, delete=False) as output:
                pending = Path(output.name)
                while chunk := response.read(64 * 1024):
                    digest.update(chunk)
                    output.write(chunk)
        if digest.hexdigest() != APK_SHA256:
            raise RuntimeError("The Android release SHA-256 does not match.")
        pending.chmod(0o644)
        pending.replace(directory / APK_FILENAME)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
