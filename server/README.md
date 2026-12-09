# AFRF IP TV Server

AFRF IP TV Server is a self-hosted IPTV portal for Android TV and web browsers on a private network. It ships with the guest TV portal and an administration panel for live channels, media uploads, rooms, and TV devices.

- Import an M3U playlist, approve the channels, and let the playback checker verify that they decode before adding them to the guest list.
- Play live channels through the server, with FFmpeg conversion when the channel allows compatible playback.
- Manage movies and series, including individual episodes. Deletion requires administrator confirmation. The server removes the matching library records and cleans up their unshared uploaded files.
- Download the signed **AFRF IP TV** Android installer from **Dashboard → Android TV app** after signing in.

## Run locally

Install Docker with the Compose plugin and Python 3. Then run the following from the server checkout.

```sh
git clone https://github.com/afrfuniverse/AFRF-IP-TV.git
cd AFRF-IP-TV/server
python3 tools/init_env.py
docker compose up -d --build --wait
```

Open [the admin panel](http://127.0.0.1:8080/admin) and use the `ADMIN_USERNAME` and `ADMIN_PASSWORD` in your local `.env`. After signing in, use **Android TV app** to download the installer. The image caches the pinned release APK from GitHub after verifying its SHA-256 checksum.

## Connect a TV

Set `IPTV_BIND` in `.env` to the server's IP on the private network, then run `docker compose up -d`. Connect the TV to that network and enter the server address and port in the Android app. The guest portal is also available at `/tv`.

Upload a playlist in **IPTV Sources** and approve channels in **Channels**. The playback checker checks one due channel at a time. In **Movies & Series**, upload your videos, enter the applicable hospitality and in-room viewing rights, and publish the title when ready.

## Configure an installation

| Setting | Purpose |
| --- | --- |
| `IPTV_BIND` and `IPTV_PORT` | Select the listening address and port. The shipped defaults bind to loopback. |
| `IPTV_BRAND` | Display name in the portal and management panel. |
| `ANDROID_APP_NAME`, `ANDROID_APP_VERSION`, `ANDROID_APK_PATH` | Label and path for a signed APK. Mount a custom APK read-only under `/app/downloads` and set these values to match. |
| `ADMIN_SECURE_COOKIES` | Set to `true` when the admin panel is served over HTTPS. |
| `TV_DEVICE_REGISTRATION` | Allows TVs on the private network to register and save playback progress. |
| `ALLOW_PRIVATE_UPSTREAMS` | Enable only for a trusted playlist hosted on your private network. |
| `TV_VERIFIED_ONLY` | Show approved channels with a current successful playback check. Defaults to `true`. |

PostgreSQL and uploaded video files are stored in the Compose volumes `db_data` and `vod_media`. Keep your generated `.env` with your backups, since its keys are used to read existing playlist configuration.

## Verify a fresh installation

The integration test uses synthetic channels and uploads. Run it on a fresh isolated Compose installation with `ALLOW_PRIVATE_UPSTREAMS=true` and `CHECK_INTERVAL_SECONDS=2` for the local fixture. The test checks the protected APK, device registration, VOD deletion, preservation of shared files, and verified HLS playback.

```sh
docker compose exec -T -e AFRF_SMOKE_ISOLATED=1 app python - < tests/smoke.py
```

[Android TV source](../) · [Android TV APK](https://github.com/afrfuniverse/AFRF-IP-TV/releases/tag/v1.1.0) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
