# 京东任务助手 iOS（JDTaskHelper-iOS）构建与出包说明

本工程把 `JDTaskHelper_SukiSU_Magisk_v4.0` 安卓模块 + 内置 APK 的全部功能移植为 iOS App：

- SwiftUI 管理界面（状态/任务开关/自动运行/Cookie/日志，对应 WebUI 与 APK 的全部入口）
- 内嵌 CPython 3.13（Python-Apple-support 3.13-b20 XCFramework）+ 原 APK 解密后的 80 个 Python 脚本（54 个任务脚本 + shared 库）与 `runner.py` / `creds.py`
- WKWebView 隐藏签名桥：用与安卓 WebBridge 完全一致的 JSON 行协议（127.0.0.1:JD_BRIDGE_PORT）实现 init/sign/fetch/aar/eid/page/screen/eval/goto/open/listen/sniff/close
- Cookie 管理：检测（`plogin.m.jd.com/cgi-bin/ml/islogin` + `GetJDUserInfoUnion`）、网页登录抓取（WKWebView 共享 Cookie → `creds.merge_manual_webview_cookie`）、手动粘贴/编辑（`creds.build_cookie`）、失效自动拉起登录
- 运行器：批量/单跑、Cookie 预检、空闲卡死判定（JD_IDLE_TIMEOUT）、单脚本硬上限（JD_MAX_TIMEOUT）、秒停（socket 断开 + PyThreadState_SetAsyncExc）、日志落盘、末尾自动收益统计
- 定时/保活：启动延时自动跑一轮、每天 1–2 个定时、静默音频后台保活（UIBackgroundModes: audio + BGAppRefreshTask）

## 安卓专属能力 → iOS 替代（无法 1:1 的部分）

| 安卓原功能 | iOS 处理 |
|---|---|
| Root 内存扫描京东 App 抓 Cookie/wg-token | 内置 WKWebView 网页登录抓取 pt_key/pt_pin/eid/shshshfpa；wg-sdk-token 可手动粘贴（原 WebUI 也有该入口） |
| Magisk 守护进程 + 内核唤醒锁 + OOM 调整 | App 内调度 Timer + 静默音频后台保活 + BGAppRefreshTask + 运行期 beginBackgroundTask |
| 京东 App 拉起刷新 Cookie（等待 N 秒） | 网页登录页自动读取 Cookie（等待秒数沿用「拉起京东等待加载」设置） |
| So 模块安装/卸载脚本 | 不适用；App 直接安装即用 |

## 构建（二选一）

### A. 由助手触发（推荐，需要 PAT）

把有 `repo` + `workflow` 权限的 GitHub classic PAT 发给助手即可：助手会建仓库、写入 3 个 Secrets（`BUILD_CERTIFICATE_BASE64`、`P12_PASSWORD`、`PROVISIONING_PROFILE_APP_BASE64`）、推送 `main` 触发 `.github/workflows/build-ipa.yml`（macos-15），下载 `dist/JDTaskHelper-v4.0-signed-75AAPE8UQH-*.ipa`。

### B. 自己推送

```bash
# 1. 新建 GitHub 仓库（public 不耗 macOS Actions 分钟数）
# 2. 在仓库 Settings → Secrets and variables → Actions 新建仓库级 Secrets：
#    BUILD_CERTIFICATE_BASE64      = base64(cert.p12)            # 全能签证书提取-20261228/cert.p12
#    P12_PASSWORD                  = 1                          # cert.p12 密码（见 密码.txt）
#    PROVISIONING_PROFILE_APP_BASE64 = base64(cert.mobileprovision)
# 3. 推送
git remote add origin https://github.com/<用户名>/JDTaskHelper-iOS.git
git push -u origin main
```

Actions 流程：下载 Python-Apple-support 3.13-b20 → pip 安装 requests/urllib3/certifi/prettytable 到 `build/site-packages` → `xcodegen generate` → `xcodebuild`（`CODE_SIGNING_ALLOWED=NO`）→ `scripts/build-signed-ipa.sh` 组装资源、嵌入并签名 `Python.framework` / `lib-dynload/*.so` / 主 App（Entitlements 取自描述文件）、写入 `embedded.mobileprovision` → 打包 IPA。产物在 Actions Artifacts 里（`JDTaskHelper-iOS-ipa`）。

签名：`nsk-1867.v-team.cn`，Team `75AAPE8UQH`，描述文件 UUID `aeb78ff0-1c59-423a-90b4-24e3ba14352f`（UDID `00008150-0016793A1E22401C`，有效期 2027-12-13）。

## 目录

```
Sources/            SwiftUI + jdpy.c(jdpy.h) 内嵌 CPython + BridgeServer/BridgeWeb + AppModel
Resources/jdkit/    解密后的 80 个 Python 模块（54 个 jd_*.py 任务 + shared 库 + proxy_pool.py）
Resources/runner/   runner.py / creds.py（APK 原版）+ ios_runner.py（iOS 桥接入口）
Resources/bridge/   APK 原版 7 个注入 JS + hook.js（静音 + XHR/fetch 抓包嗅探）
Resources/scripts.json, default_enabled.list
project.yml         XcodeGen 工程定义
scripts/            build-signed-ipa.sh
.github/workflows/  build-ipa.yml
```