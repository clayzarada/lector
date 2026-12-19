# Lector for Android

The phone version of Lector: the same screens (`../static`, packed into the app as-is), with a small
Java stand-in for the Python server (`Store.java`) reading SQLite on the phone. No Claude calls and no API key on
the phone: it reads the analyses your PC already prepared.

## Where things live on the phone

`Documents/Lector/` (Windows sees it as `CrossDevice\<phone>\storage\Documents\Lector`):

| file | written by | what |
|---|---|---|
| `content-<time>.db` | PC (Settings › Phone › Send library to phone) | books, lines, analyses |
| `pc-<time>.json` | PC, about once a minute while Lector runs | your saved words, marks, reading places |
| `phone.json` | phone, a moment after each change | the same, from the phone |

Cross Device passes **new** files from the PC to the phone, but not overwrites or deletions. So the PC always
writes a new timestamped file and the phone uses the newest one and deletes the older copies. Saved words and
marks carry a `uid` and an `updated` time: the newer edit wins and deletions are kept as tombstones
(`deleted=1`). The PC side is `app/phone.py`.

Your own phone data (words, marks, places, settings) is in the app's private `user.db`, so a new library never
touches it.

## Building and installing

Needs Android Studio's JDK and SDK (already on this PC). From this folder:

```powershell
$env:JAVA_HOME = "C:\Program Files\Android\Android Studio\jbr"
$env:JAVA_TOOL_OPTIONS = "-Djdk.net.unixdomain.tmpdir=$PWD\.jtmp"   # Gradle can't open its socket in %TEMP% here
.\gradlew.bat assembleDebug
& "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" install -r app\build\outputs\apk\debug\app-debug.apk
```

The app asks once for **All files access** (to read Documents/Lector). Over USB it can be granted with
`adb shell appops set --uid app.lector MANAGE_EXTERNAL_STORAGE allow`.

For a first library copy, USB is much faster than Cross Device:
`adb push data\phone\content.db /sdcard/Documents/Lector/content.db` (build it with Send library to phone, or
`python -c "from app import phone; phone.export(copy=False)"`).

Changes to `../static` (the screens) reach the phone only with a rebuild and reinstall.
