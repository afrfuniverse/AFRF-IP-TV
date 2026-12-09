# AFRF IP TV

An Android TV client for a compatible, self-hosted IPTV portal. Use the TV remote to browse the portal's channels, switch channels in full screen, and return to the same channel in the list. The portal supplies the catalog and streams.

[Download the signed Android TV APK](https://github.com/afrfuniverse/AFRF-IP-TV/releases/latest)

## Screenshots

These Android TV emulator captures use sample channels and a generated video signal.

| First launch | Native player and programme information |
| --- | --- |
| ![AFRF IP TV server setup](docs/screenshots/setup.png) | ![Native player with Now and Next programme titles](docs/screenshots/live-player.png) |

## Use on Android TV

1. Install the APK on an Android TV device running Android 6.0 or later.
2. Connect the TV to the same private network as your IPTV portal. In **Server address**, enter its private IPv4 address and port, then select **Connect**.
3. Choose a channel. Up and Down switch among the channels in the current list. Back returns to the list. If the remote has a Last Channel button, it switches between the last two channels played in that list.

Media3 plays the portal's stream and asks the portal for a compatible stream when direct playback fails and the server allows conversion. The **Web player** option opens the portal's player. The app displays **Now** and **Next** when the portal provides programme titles.

## Run your own IPTV server

The server in this repository includes an administration dashboard with the signed Android TV installer and tools to upload and delete movies, episodes, and series. The Docker Compose setup runs the portal, PostgreSQL, and the channel verification service. [Server source and installation instructions](server/) · [Server release](https://github.com/afrfuniverse/AFRF-IP-TV/releases/tag/server-v0.5.5)

## Portal integration

The portal serves `/tv`, with channels identified by `#channel-list .channel-card[data-channel-id]`. The app requests `/api/v1/tv/channels/{id}/playback` and uses `/api/v1/tv/channels/{id}/transcode` when compatible playback is allowed. Stream and segment URLs stay on the selected server. The playback response can include the optional string fields `now_playing` and `next_program`.

## Build

Use JDK 17 or later and install Android SDK Platform 36 and Build-Tools 36.0.0. Set `JAVA_HOME` and `ANDROID_HOME`, then build with the Gradle wrapper.

```powershell
.\gradlew.bat assembleCommunityRelease
```

The public variant appears as **AFRF IP TV** and asks for a server address on first launch. The `assembleHotelRelease` task builds the hotel-branded version. Provide its default addresses locally with the Gradle properties `hotelOrigin` and `hotelAlternateOrigin`. Release APKs built from source are unsigned. The signed GitHub APK can update the previous GitHub release in place.

## License

[MIT](LICENSE), copyright 2026 Alireza Foroughifar. [Third-party notices](assets/licenses/THIRD-PARTY.txt).
