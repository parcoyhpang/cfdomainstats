#!/bin/zsh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="CF Domain Stats"
BUNDLE_ID="${CFSTATS_APP_ID:-io.github.cfdomainstats}"
# Optional: the app icon is not shipped in the open-source repo.
# Drop a 1024x1024 PNG at icons/AppIcon.png (or set CFSTATS_ICON) to brand your build.
ICON_SOURCE="${CFSTATS_ICON:-$ROOT/icons/AppIcon.png}"
[[ -f "$ICON_SOURCE" ]] || ICON_SOURCE="$ROOT/icons/Icon-iOS-Default-1024@1x.png"
ICON_PNG="$ROOT/cfstats/assets/AppIcon-1024.png"
ICONSET="$ROOT/cfstats/assets/AppIcon.iconset"
DIST_DIR="$ROOT/dist"
APP_DIR="$DIST_DIR/$APP_NAME.app"
CONTENTS_DIR="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RES_DIR="$CONTENTS_DIR/Resources"
cd "$ROOT"

VERSION="$(
  "$ROOT/.venv/bin/python" -c "from cfstats import __version__; print(__version__)" 2>/dev/null \
    || python3.12 -c "from pathlib import Path; print(Path('$ROOT/cfstats/__init__.py').read_text().split('=')[-1].strip().strip('\"'))"
)"

if [[ ! -x "$ROOT/.venv/bin/python" ]]; then
  python3.12 -m venv "$ROOT/.venv"
fi
"$ROOT/.venv/bin/pip" install -q -r "$ROOT/requirements.txt"

mkdir -p "$ROOT/cfstats/assets"
HAS_ICON=0
if [[ -f "$ICON_SOURCE" ]]; then
HAS_ICON=1

"$ROOT/.venv/bin/python" - "$ICON_SOURCE" "$ICON_PNG" "$ICONSET" <<'PY'
import sys
from pathlib import Path
from AppKit import (
    NSBitmapImageRep,
    NSCompositingOperationCopy,
    NSDeviceRGBColorSpace,
    NSGraphicsContext,
    NSImage,
    NSPNGFileType,
)
from Foundation import NSMakeRect

source, icon_png, iconset = map(Path, sys.argv[1:])
image = NSImage.alloc().initWithContentsOfFile_(str(source))
if image is None:
    raise SystemExit(f"Could not read {source}")

def write_png(path: Path, size: int) -> None:
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, size, size, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0
    )
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    image.drawInRect_fromRect_operation_fraction_(
        NSMakeRect(0, 0, size, size),
        NSMakeRect(0, 0, 0, 0),
        NSCompositingOperationCopy,
        1.0,
    )
    NSGraphicsContext.restoreGraphicsState()
    path.write_bytes(bytes(rep.representationUsingType_properties_(NSPNGFileType, None)))

write_png(icon_png, 1024)
iconset.mkdir(parents=True, exist_ok=True)
for base in (16, 32, 128, 256, 512):
    write_png(iconset / f"icon_{base}x{base}.png", base)
    write_png(iconset / f"icon_{base}x{base}@2x.png", base * 2)
PY
iconutil -c icns "$ICONSET" -o "$ROOT/cfstats/assets/AppIcon.icns"
else
  echo "No icon found; building with the default app icon."
fi

echo "Creating $APP_NAME.app..."
rm -rf "$APP_DIR"
mkdir -p "$MACOS_DIR" "$RES_DIR" "$DIST_DIR"

python3.12 -m venv "$RES_DIR/venv"
"$RES_DIR/venv/bin/pip" install --upgrade pip
"$RES_DIR/venv/bin/pip" install -r "$ROOT/requirements.txt"

rsync -a \
  --delete \
  --exclude "__pycache__" \
  --exclude ".DS_Store" \
  --exclude "assets/AppIcon.iconset" \
  "$ROOT/cfstats" "$RES_DIR/"

if [[ "$HAS_ICON" == 1 ]]; then
  cp "$ROOT/cfstats/assets/AppIcon.icns" "$RES_DIR/AppIcon.icns"
fi

PYTHON_PREFIX="$(python3.12 -c 'import sys; print(sys.base_prefix)')"
PYTHON_LIB="$PYTHON_PREFIX/Frameworks/Python.framework/Versions/3.12/lib"
if [[ ! -e "$PYTHON_LIB/libpython3.12.dylib" ]]; then
  PYTHON_LIB="$PYTHON_PREFIX/lib"
fi

clang \
  "$ROOT/packaging/launcher.c" \
  -o "$MACOS_DIR/$APP_NAME" \
  $(python3.12-config --includes) \
  -L"$PYTHON_LIB" \
  -lpython3.12 \
  -ldl \
  -framework CoreFoundation \
  -Wl,-rpath,"$PYTHON_LIB"
chmod +x "$MACOS_DIR/$APP_NAME"

cat > "$CONTENTS_DIR/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleExecutable</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
</dict>
</plist>
PLIST

printf 'APPL????' > "$CONTENTS_DIR/PkgInfo"

echo "Signing app..."
codesign --force --deep --sign - "$APP_DIR"

echo "Built app: $APP_DIR"
echo "Open with: open \"$APP_DIR\""
