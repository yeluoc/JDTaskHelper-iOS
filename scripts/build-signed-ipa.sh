#!/usr/bin/env bash
# 把 xcodebuild 产出的未签名 App 组装资源、嵌入 Python.framework，并用 li jia (75AAPE8UQH) 证书 + 描述文件签名成 IPA。
set -euo pipefail

APP_NAME="JDTaskHelper"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/build/dd/Build/Products/Release-iphoneos/$APP_NAME.app"

if [ ! -d "$APP" ]; then
  echo "未找到构建产物: $APP"
  exit 1
fi

echo "== 1. 嵌入 Python.framework"
FW="$ROOT/vendor/Python.xcframework/ios-arm64/Python.framework"
mkdir -p "$APP/Frameworks"
rm -rf "$APP/Frameworks/Python.framework"
cp -R "$FW" "$APP/Frameworks/Python.framework"

echo "== 2. 复制 Python 3.13 标准库 + lib-dynload + sysconfigdata"
STDLIB="$ROOT/vendor/Python.xcframework/lib/python3.13"
DYNLOAD="$ROOT/vendor/Python.xcframework/ios-arm64/lib-arm64/python3.13/lib-dynload"
SYSCFG="$ROOT/vendor/Python.xcframework/ios-arm64/platform-config/arm64-iphoneos/_sysconfigdata__ios_arm64-iphoneos.py"
rm -rf "$APP/python3.13"
cp -R "$STDLIB" "$APP/python3.13"
rm -rf "$APP/python3.13/site-packages"
mkdir -p "$APP/python3.13/lib-dynload"
cp "$DYNLOAD"/*.so "$APP/python3.13/lib-dynload/"
if [ -f "$SYSCFG" ]; then cp "$SYSCFG" "$APP/python3.13/"; fi

echo "== 3. 复制 site-packages"
rm -rf "$APP/site-packages"
cp -R "$ROOT/build/site-packages" "$APP/site-packages"

echo "== 4. 复制 App 资源（jdkit / bridge / runner / scripts.json）"
cp "$ROOT/Resources/scripts.json" "$APP/scripts.json"
cp "$ROOT/Resources/default_enabled.list" "$APP/default_enabled.list"
rm -rf "$APP/jdkit" "$APP/bridge" "$APP/runner"
mkdir -p "$APP/jdkit" "$APP/bridge" "$APP/runner"
cp "$ROOT/Resources/jdkit/"*.py "$APP/jdkit/"
cp "$ROOT/Resources/bridge/"*.js "$APP/bridge/"
cp "$ROOT/Resources/runner/"*.py "$APP/runner/"

echo "== 5. 导入证书与描述文件"
KEYCHAIN="$RUNNER_TEMP/jd.signing.keychain-db"
KEYCHAIN_PASS="jd-sign-pass"
security delete-keychain "$KEYCHAIN" >/dev/null 2>&1 || true
security create-keychain -p "$KEYCHAIN_PASS" "$KEYCHAIN"
security set-keychain-settings -lut 3600 "$KEYCHAIN"
security unlock-keychain -p "$KEYCHAIN_PASS" "$KEYCHAIN"
security list-keychains -d user -s "$KEYCHAIN" $(security list-keychains -d user | tr -d '"' | xargs -n1 echo | grep -v jd.signing || true)
echo "$P12_BASE64" | base64 -D -o "$RUNNER_TEMP/cert.p12"
security import "$RUNNER_TEMP/cert.p12" -k "$KEYCHAIN" -P "$P12_PASSWORD" -T /usr/bin/codesign -T /usr/bin/security >/dev/null
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$KEYCHAIN_PASS" "$KEYCHAIN" >/dev/null
echo "$PROFILE_BASE64" | base64 -D -o "$RUNNER_TEMP/cert.mobileprovision"

IDENTITY=$(security find-identity -v -p codesigning "$KEYCHAIN" | grep -E "iPhone Distribution|Apple Distribution" | head -1 | awk '{print $2}')
echo "签名身份: $IDENTITY"
if [ -z "${IDENTITY}" ]; then
  security find-identity -v -p codesigning "$KEYCHAIN" || true
  exit 1
fi

echo "== 6. 从描述文件提取 entitlements 并内嵌"
security cms -D -i "$RUNNER_TEMP/cert.mobileprovision" > "$RUNNER_TEMP/profile.plist"
/usr/libexec/PlistBuddy -x -c "Print :Entitlements" "$RUNNER_TEMP/profile.plist" > "$RUNNER_TEMP/entitlements.plist"
cp "$RUNNER_TEMP/cert.mobileprovision" "$APP/embedded.mobileprovision"

sign() {
  codesign --force --timestamp=none --keychain "$KEYCHAIN" --sign "$IDENTITY" "$@"
}

echo "== 7. 签名嵌套代码"
# Python.framework（整体签；失败时回退到二进制 + 框架分开签）
if ! sign "$APP/Frameworks/Python.framework" 2>/tmp/fw_sign.err; then
  cat /tmp/fw_sign.err || true
  sign "$APP/Frameworks/Python.framework/Python"
  sign "$APP/Frameworks/Python.framework"
fi

# lib-dynload 的扩展模块 .so
find "$APP/python3.13" -name "*.so" -type f | while read -r f; do
  sign "$f"
done

# 可执行文件（带描述文件 Entitlements）
sign --entitlements "$RUNNER_TEMP/entitlements.plist" "$APP"

echo "== 8. 校验签名"
codesign --verify --deep --strict --verbose=2 "$APP" || true
codesign -dv "$APP" 2>&1 | sed -n '1,10p' || true

echo "== 9. 打包 IPA"
DIST="$ROOT/dist"
VERSION=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$APP/Info.plist")
STAMP=$(date +%Y%m%d-%H%M)
OUT="$DIST/${APP_NAME}-v${VERSION}-signed-75AAPE8UQH-${STAMP}.ipa"
mkdir -p "$DIST" "$RUNNER_TEMP/pkg/Payload"
rm -rf "${RUNNER_TEMP:?}/pkg/Payload/"*
cp -R "$APP" "$RUNNER_TEMP/pkg/Payload/"
(cd "$RUNNER_TEMP/pkg" && zip -qry "$OUT" Payload)
ls -la "$DIST"
echo "IPA: $OUT"