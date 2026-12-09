from __future__ import annotations

import hashlib
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from threading import Thread
import http.client
from http.cookies import SimpleCookie
import json
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time
from urllib.parse import urlencode

from sqlalchemy import func, select

from app.android_release import APK_FILENAME, APK_SHA256
from app.config import settings
from app.db import SessionLocal
from app.models import Channel, ChannelPlaybackCheck, PendingVodMediaRemoval, Source, VodAsset, VodEpisode, VodSeason, VodTitle
from app.vod import media_root

APK_PATH = "/admin/downloads/android"
BODY = b""


class HotelClient:
    def __init__(self):
        self.cookie = None
        self.csrf = ""

    def request(self, method, path, *, fields=None, upload=None, payload=None):
        headers = {"Host": "127.0.0.1:8080"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        body = None
        if payload is not None:
            body = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        elif upload:
            field, filename, content_type, file_data = upload
            boundary = f"HotelIptvFixture{secrets.token_hex(8)}"
            encoded = [
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
                for key, value in fields.items()
            ]
            encoded.append(
                (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
                 f'Content-Type: {content_type}\r\n\r\n').encode()
                + file_data + f"\r\n--{boundary}--\r\n".encode()
            )
            body = b"".join(encoded)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif fields is not None:
            body = urlencode(fields).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        client = http.client.HTTPConnection("127.0.0.1", 8080, timeout=12)
        try:
            client.request(method, path, body=body, headers=headers)
            response = client.getresponse()
            cookie = SimpleCookie()
            cookie.load(response.getheader("Set-Cookie", ""))
            if "session" in cookie:
                self.cookie = f"session={cookie['session'].value}"
            return response.status, {key.lower(): value for key, value in response.getheaders()}, response.read()
        finally:
            client.close()

    def post(self, path, *, upload=None, **fields):
        return self.request("POST", path, upload=upload, fields={"csrf": self.csrf, **fields})

    def assert_response(self, method, path, code, **kwargs):
        status, headers, body = self.request(method, path, **kwargs)
        assert status == code, (method, path, status, code, body[:260])
        return headers, body

    def sign_in(self):
        headers, _ = self.assert_response("POST", "/login", 303, fields={
            "username": settings.admin_username,
            "password": settings.admin_password,
        })
        assert headers["location"] == "/admin"
        _, dashboard = self.assert_response("GET", "/admin", 200)
        assert APK_PATH.encode() in dashboard
        self.csrf = re.search(rb'name="csrf" value="([^"]+)"', dashboard).group(1).decode()

    def create(self, kind, name):
        status, headers, _ = self.post("/admin/vod", content_type=kind, title=name)
        assert status == 303
        return int(headers["location"].rsplit("/", 1)[-1])

    def edit_published(self, title_id, title):
        status, _, _ = self.post(f"/admin/vod/{title_id}/edit", title=title, published="true")
        assert status == 303
        status, _, _ = self.post(f"/admin/vod/{title_id}/licenses", provider="Synthetic fixture",
                                 hospitality_allowed="true", in_room_vod_allowed="true")
        assert status == 303

    def upload_movie(self, title_id):
        status, _, _ = self.post(f"/admin/vod/{title_id}/movie-upload", upload=("media_file", "fixture.mp4", "video/mp4", BODY))
        assert status == 303

    def add_season(self, title_id, number):
        status, _, _ = self.post(f"/admin/vod/{title_id}/seasons", season_number=number)
        assert status == 303
        with SessionLocal() as db:
            return db.scalar(
                select(VodSeason.id).where(VodSeason.series_id == title_id, VodSeason.season_number == number)
            )

    def add_episode(self, season_id, number):
        path = f"/admin/vod/seasons/{season_id}/episodes"
        status, _, _ = self.post(path, upload=("media_file", "fixture.mp4", "video/mp4", BODY), episode_number=number, episode_title=f"Fixture episode {number}")
        assert status == 303
        with SessionLocal() as db:
            return db.scalar(
                select(VodEpisode.id).where(VodEpisode.season_id == season_id, VodEpisode.episode_number == number)
            )


def wait_cleanup():
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        with SessionLocal() as db:
            if db.scalar(select(func.count()).select_from(PendingVodMediaRemoval)) == 0:
                return
        time.sleep(0.15)
    raise RuntimeError("The VOD cleanup queue did not drain")


def assets_for(**kwargs):
    with SessionLocal() as db:
        return db.scalars(select(VodAsset).filter_by(**kwargs).order_by(VodAsset.id)).all()


def test_download(guest, admin):
    health = json.loads(guest.assert_response("GET", "/health", 200)[1])
    assert health == {"ok": True, "environment": "production", "version": "0.5.5"}
    assert APK_PATH.encode() not in guest.assert_response("GET", "/tv", 200)[1]
    for method in ("GET", "HEAD"):
        headers, body = guest.assert_response(method, APK_PATH, 302)
        assert headers["location"] == "/login" and not body
        assert headers["cache-control"] == "private, no-store"
    for route in (f"/static/{APK_FILENAME}", f"/downloads/{APK_FILENAME}"):
        guest.assert_response("GET", route, 404)
    admin.sign_in()
    headers, apk = admin.assert_response("GET", APK_PATH, 200)
    assert APK_FILENAME in headers["content-disposition"]
    assert headers["content-type"] == "application/vnd.android.package-archive"
    assert headers["cache-control"] == "private, no-store"
    assert hashlib.sha256(apk).hexdigest() == APK_SHA256
    headers, body = admin.assert_response("HEAD", APK_PATH, 200)
    assert int(headers["content-length"]) == len(apk) and not body
    print("PASS protected Android APK: dashboard link, anonymous denial, download hash, and HEAD", flush=True)


def test_movie(guest, admin):
    root = media_root()
    movie = admin.create("movie", "Fixture movie")
    keeper = admin.create("movie", "Fixture independent title")
    admin.upload_movie(movie)
    admin.upload_movie(movie)
    admin.upload_movie(keeper)
    admin.edit_published(movie, "Fixture movie")
    old, active = assets_for(title_id=movie)
    assert not old.active and active.active
    keep_asset = assets_for(title_id=keeper)[0]
    with SessionLocal() as db:
        # Keep a canonical path via a variant spelling to exercise shared-file protection.
        db.add(VodAsset(title_id=keeper, kind="extra", filename=active.filename,
                        relative_path="./" + active.relative_path, size_bytes=active.size_bytes))
        db.commit()

    _, media = guest.assert_response("GET", f"/api/v1/vod/assets/{active.id}/stream", 200)
    assert media == BODY
    progress = {"device_uid": "fixture-tv", "asset_id": active.id, "position_seconds": 40, "duration_seconds": 120}
    guest.assert_response("POST", "/api/v1/vod/progress", 200, payload=progress)
    _, state = guest.assert_response("GET", f"/api/v1/vod/titles/{movie}?device_uid=fixture-tv", 200)
    assert json.loads(state)["asset"]["progress_seconds"] == 40
    url = f"/admin/vod/{movie}/delete"
    guest.assert_response("GET", url, 302)
    guest.assert_response("POST", url, 302, fields={"csrf": admin.csrf, "confirmed": "true"})
    confirm = admin.assert_response("GET", url, 200)[1]
    assert b'Delete movie' in confirm and b'Fixture movie' in confirm and b'I confirm this deletion.' in confirm
    admin.assert_response("POST", url, 403, fields={"csrf": "invalid", "confirmed": "true"})
    admin.assert_response("POST", url, 400, fields={"csrf": admin.csrf})
    assert (root / old.relative_path).is_file()
    status, headers, _ = admin.post(url, confirmed="true")
    assert status == 303 and headers["location"] == "/admin/vod"
    assert b"Title deleted." in admin.assert_response("GET", "/admin/vod", 200)[1]
    wait_cleanup()
    assert not (root / old.relative_path).exists()
    assert (root / active.relative_path).is_file()
    assert (root / keep_asset.relative_path).is_file()
    assert not assets_for(title_id=movie)
    admin.assert_response("GET", f"/admin/vod/{movie}", 404)
    guest.assert_response("GET", f"/api/v1/vod/assets/{active.id}/stream", 404)
    admin.assert_response("POST", url, 404, fields={"csrf": admin.csrf, "confirmed": "true"})
    print("PASS movie deletion: authorization, CSRF, explicit confirmation, stale retry, owned file cleanup, shared files retained", flush=True)
    return keeper


def test_series(guest, admin, keeper):
    root = media_root()
    title = admin.create("series", "Fixture series")
    season_one = admin.add_season(title, 1)
    season_two = admin.add_season(title, 2)
    first = admin.add_episode(season_one, 1)
    second = admin.add_episode(season_one, 2)
    third = admin.add_episode(season_two, 1)
    admin.edit_published(title, "Fixture series")
    first_file = root / assets_for(episode_id=first)[0].relative_path
    second_file = root / assets_for(episode_id=second)[0].relative_path
    third_file = root / assets_for(episode_id=third)[0].relative_path
    assert b"Delete episode" in admin.assert_response("GET", f"/admin/vod/{title}", 200)[1]
    assert b"Delete series" in admin.assert_response("GET", f"/admin/vod/{title}", 200)[1]
    admin.assert_response("GET", f"/admin/vod/{keeper}/episodes/{first}/delete", 404)
    episode_url = f"/admin/vod/{title}/episodes/{first}/delete"
    assert b"Delete episode" in admin.assert_response("GET", episode_url, 200)[1]
    status, headers, _ = admin.post(episode_url, confirmed="true")
    assert status == 303 and headers["location"] == f"/admin/vod/{title}"
    wait_cleanup()
    assert not first_file.exists() and second_file.is_file() and third_file.is_file()
    assert b"Episode deleted." in admin.assert_response("GET", f"/admin/vod/{title}", 200)[1]

    manual = root / "manual-import.mp4"
    manual.write_bytes(b"fixture to preserve")
    with SessionLocal() as db:
        db.add(VodAsset(episode_id=second, kind="extra", filename=manual.name,
                        relative_path=manual.name, size_bytes=manual.stat().st_size))
        db.commit()
    assert b"every season and episode" in admin.assert_response("GET", f"/admin/vod/{title}/delete", 200)[1]
    status, headers, _ = admin.post(f"/admin/vod/{title}/delete", confirmed="true")
    assert status == 303 and headers["location"] == "/admin/vod"
    wait_cleanup()
    assert not second_file.exists() and not third_file.exists() and manual.is_file()
    with SessionLocal() as db:
        assert db.get(VodTitle, title) is None
        assert db.get(VodTitle, keeper) is not None
        assert db.get(VodSeason, season_one) is None and db.get(VodSeason, season_two) is None
        assert all(db.get(VodEpisode, id) is None for id in (first, second, third))
    guest.assert_response("GET", f"/api/v1/vod/titles/{title}", 404)
    print("PASS episode and series deletion: proper scope, linked records, upload cleanup, unrelated imports retained", flush=True)


def test_device(guest, admin):
    status, _, first = guest.request("POST", "/api/v1/tv/devices/register",
                                     payload={"device_uid": "fixture-tv", "language_code": "en"})
    assert status == 200 and json.loads(first)["device_uid"] == "fixture-tv"
    status, _, second = guest.request("POST", "/api/v1/tv/devices/register",
                                      payload={"device_uid": "fixture-tv", "language_code": "tr"})
    assert status == 200 and json.loads(second)["id"] == json.loads(first)["id"]
    guest.assert_response("POST", "/api/v1/lab/devices/register", 404,
                          payload={"device_uid": "fixture-tv"})
    assert b"fixture-tv" in admin.assert_response("GET", "/admin/devices", 200)[1]
    print("PASS LAN device registration with production license requirements", flush=True)


def test_live_catalog(guest, admin):
    class QuietFixture(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc2=s=320x180:r=15", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=44100", "-t", "16", "-c:v", "libx264",
                        "-threads:v", "1", "-g", "30", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-f", "hls", "-hls_time", "2", "-hls_list_size", "0", str(path / "live.m3u8")], check=True)

        with ThreadingHTTPServer(("0.0.0.0", 8810), partial(QuietFixture, directory=scratch)) as upstream:
            runner = Thread(target=upstream.serve_forever, daemon=True)
            runner.start()
            try:
                status, _, _ = admin.post(
                    "/admin/sources/upload",
                    upload=("playlist_file", "fixture.m3u", "audio/x-mpegurl",
                            b'#EXTM3U\n#EXTINF:-1 tvg-id="afrf-fixture" group-title="Demo",AFRF Fixture TV\n'
                            b"http://app:8810/live.m3u8\n"),
                    name="AFRF isolated fixture",
                )
                assert status == 303
                with SessionLocal() as db:
                    channel = db.scalar(select(Channel).where(Channel.tvg_id == "afrf-fixture"))
                    assert channel is not None and channel.status == "pending"
                    channel_id = channel.id
                assert json.loads(guest.assert_response("GET", "/api/v1/tv/channels", 200)[1])["total"] == 0
                status, _, _ = admin.post("/admin/channels/bulk", action="approved", channel_ids=channel_id)
                assert status == 303

                deadline = time.monotonic() + 85
                while time.monotonic() < deadline:
                    _, body = guest.assert_response("GET", "/api/v1/tv/channels", 200)
                    channels = json.loads(body)["items"]
                    if channels:
                        assert [row["id"] for row in channels] == [channel_id]
                        break
                    time.sleep(2)
                else:
                    with SessionLocal() as db:
                        check = db.get(ChannelPlaybackCheck, channel_id)
                        raise RuntimeError(f"Sidecar did not verify the sample source (checks recorded: {bool(check)}).")
                status, _, body = guest.request("GET", f"/api/v1/tv/channels/{channel_id}/playback")
                assert status == 200 and json.loads(body)["engine"] == "hls"
                print("PASS M3U import, approval, decoded HLS verification by the sidecar, and guest catalog", flush=True)
            finally:
                upstream.shutdown()
                runner.join()


def main():
    global BODY
    if os.getenv("AFRF_SMOKE_ISOLATED") != "1":
        raise RuntimeError("Run only on a fresh isolated Compose installation.")
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(VodTitle)) or db.scalar(select(func.count()).select_from(Source)):
            raise RuntimeError("The smoke-test database is not empty.")
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "fixture.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=c=black:s=160x90:r=15", "-t", "1", "-threads", "1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
        BODY = path.read_bytes()
    guest, admin = HotelClient(), HotelClient()
    test_download(guest, admin)
    test_device(guest, admin)
    keeper = test_movie(guest, admin)
    test_series(guest, admin, keeper)
    test_live_catalog(guest, admin)
    admin.assert_response("POST", "/logout", 303, fields={"csrf": admin.csrf})
    admin.assert_response("GET", APK_PATH, 302)
    print("PASS logout removes download access", flush=True)


if __name__ == "__main__":
    main()
