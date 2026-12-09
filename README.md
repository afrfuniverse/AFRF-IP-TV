# AFRF IP TV

AFRF IP TV opens the Crow Tower Hotel IPTV portal on Android TV. Use the directional buttons, OK, and Back to browse channel groups, search, and watch live TV. The channel catalog and playback come from the hotel server.

[Download AFRF IP TV 1.0.1 for Android TV](https://github.com/afrfuniverse/AFRF-IP-TV/releases/download/v1.0.1/AFRF-IP-TV-1.0.1.apk)

## Install on a TV

1. Connect the TV to the hotel network.
2. Transfer the signed APK to the TV and open it in a file manager. If Android asks, allow installation from that file manager.
3. Open **AFRF IP TV** from the apps screen.

The app requires Android 6.0 or later. The APK from Releases updates Crow Tower TV 1.0.0 in place. The app uses a private hotel address by default. If the TV cannot connect, **Server address** lets you enter the private IPv4 address of a compatible IPTV portal.

## Build from source

On Windows, install PowerShell 7, Python 3, a JDK, Android SDK Platform 36, and Android SDK Build-Tools 36.0.0. Set `JAVA_HOME` and `ANDROID_HOME` to the JDK and SDK directories.

```powershell
pwsh -File .\Build-AFRF-IP-TV.ps1
```

The build writes `build/AFRF-IP-TV-1.0.1.apk` and generates a local signing key on the first run. Keep using the same key for updates to your own build. For updates to the hotel's installed app, use the signed APK from Releases.

The `artwork/` folder contains the launcher icon and banner. On Windows with Pillow installed, `python make_brand.py` regenerates the artwork and its Android resources.
