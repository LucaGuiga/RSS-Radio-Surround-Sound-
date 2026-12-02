#!/bin/zsh
# Builds "XM125 Radar.app" next to this script: double click it to open the live radar display.
# The .app is git ignored (it is machine specific); rerun this script to rebuild it.
# Needs the Python env: python3 -m venv ~/.venvs/radar && ~/.venvs/radar/bin/pip install pyserial matplotlib
set -e
cd "$(dirname "$0")"
APP="XM125 Radar.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"

cat > "$APP/Contents/MacOS/xm125-radar" <<'SH'
#!/bin/zsh
# xm125-tools folder = three levels up from Contents/MacOS
HERE="$(cd "$(dirname "$0")/../../.." && pwd)"
PY="$HOME/.venvs/radar/bin/python"
if [[ ! -x "$PY" ]]; then
  osascript -e 'display alert "XM125 Radar" message "Python env missing. Run: python3 -m venv ~/.venvs/radar && ~/.venvs/radar/bin/pip install pyserial matplotlib"'
  exit 1
fi
exec "$PY" "$HERE/radar_display.py" "$@"
SH
chmod +x "$APP/Contents/MacOS/xm125-radar"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>XM125 Radar</string>
<key>CFBundleIdentifier</key><string>local.xm125radar</string>
<key>CFBundleExecutable</key><string>xm125-radar</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
</dict></plist>
PLIST
echo "built $APP"
