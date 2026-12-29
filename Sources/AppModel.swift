import Foundation
import SwiftUI
import UIKit
import WebKit
import BackgroundTasks

struct LoginRequest: Identifiable {
    let id = UUID()
    var autoGrab: Bool
    var waitSec: Int
    var reason: String
}

let kBGTaskID = "com.jdrunner.helper.refresh"

final class AppModel: ObservableObject {
    static let shared = AppModel()

    @Published var config = AppConfig()
    @Published var scripts: [ScriptInfo] = []
    @Published var cookieStatus: CookieStatus?
    @Published var state = RunState()
    @Published var busy = false
    @Published var pythonOK = false
    @Published var checking = false
    @Published var logText = ""
    @Published var logFiles: [String] = []
    @Published var currentLogName = ""
    @Published var loginRequest: LoginRequest?
    @Published var toast = ""
    @Published var kitCount = 0

    private var pollTimer: Timer?
    private var scheduleTimer: Timer?
    private var bootTimer: Timer?
    private var toastWork: DispatchWorkItem?
    private var bgTask: UIBackgroundTaskIdentifier = .invalid
    private var lastLogSize = 0
    private var didSetup = false

    private init() {}

    // MARK: - setup

    func setup() {
        if didSetup { return }
        didSetup = true
        loadScripts()
        loadConfig()
        refreshLogs()
        DispatchQueue.main.async {
            // CPython 嵌入初始化放在主线程（释放首屏渲染时间后再启动）
            let ok = PythonRuntime.shared.start()
            self.pythonOK = ok
            if ok {
                if BridgeServer.shared.port == 0 { _ = BridgeServer.shared.start() }
                self.checkCookie(silent: true)
            } else {
                self.showToast("Python 运行时初始化失败: " + PythonRuntime.shared.lastError, long: true)
            }
            self.startPolling()
            self.startScheduleTimer()
            self.startBootRun()
            if self.config.keepAliveEnabled { KeepAliveManager.shared.start() }
        }
    }

    func loadScripts() {
        guard let u = Bundle.main.url(forResource: "scripts", withExtension: "json"),
              let d = try? Data(contentsOf: u),
              let list = try? JSONDecoder().decode([ScriptInfo].self, from: d) else {
            scripts = []
            return
        }
        scripts = list
        kitCount = list.count
    }

    func loadConfig() {
        if let d = try? Data(contentsOf: AppPaths.configFile),
           let c = try? JSONDecoder().decode(AppConfig.self, from: d) {
            config = c
        }
        if config.enabled.isEmpty {
            let excluded: Set<String> = ["jd_yjwc.py", "jd_pingjia.py"]
            config.enabled = scripts.map { $0.file }.filter { !excluded.contains($0) }
        }
    }

    func saveConfig() {
        if let d = try? JSONEncoder().encode(config) {
            try? d.write(to: AppPaths.configFile, options: .atomic)
        }
    }

    func applyKeepAlive() {
        if config.keepAliveEnabled { KeepAliveManager.shared.start() } else { KeepAliveManager.shared.stop() }
    }

    // MARK: - toast

    func showToast(_ msg: String, long: Bool = false) {
        toastWork?.cancel()
        toast = msg
        let w = DispatchWorkItem { [weak self] in
            if self?.toast == msg { self?.toast = "" }
        }
        toastWork = w
        DispatchQueue.main.asyncAfter(deadline: .now() + (long ? 5.0 : 2.6), execute: w)
    }

    // MARK: - cookie

    func checkCookie(silent: Bool = false) {
        if checking { return }
        if !pythonOK {
            if !silent { showToast("Python 运行时尚未就绪") }
            return
        }
        let cookie = config.cookie.trimmingCharacters(in: .whitespacesAndNewlines)
        if cookie.isEmpty {
            cookieStatus = CookieStatus(valid: false, status: "empty", pin: "", nickname: "", bean_count: -1,
                                        ua_platform: "", has_pt_key: false, has_wg: false, has_eid: false,
                                        has_ua: false, has_uuid: false, missing: [], message: "尚未配置 Cookie", checked_at: "")
            if !silent { showToast("尚未配置 Cookie") }
            return
        }
        checking = true
        let arg = Self.json(["cookie": cookie])
        PythonRuntime.shared.callAsync("check_cookie", arg: arg) { [weak self] res in
            guard let self = self else { return }
            self.checking = false
            if let d = res.data(using: .utf8), let st = try? JSONDecoder().decode(CookieStatus.self, from: d) {
                self.cookieStatus = st
                if !silent { self.showToast(st.message ?? "检测完成") }
            } else {
                if !silent { self.showToast("检测异常: " + String(res.prefix(140)), long: true) }
            }
        }
    }

    func saveManualCookie(cookie: String, wg: String) {
        let c = cookie.trimmingCharacters(in: .whitespacesAndNewlines)
        let w = wg.trimmingCharacters(in: .whitespacesAndNewlines)
        if c.isEmpty {
            showToast("Cookie 不能为空")
            return
        }
        let arg = Self.json(["cookie": c, "wg": w])
        PythonRuntime.shared.callAsync("fix_cookie", arg: arg) { [weak self] res in
            guard let self = self else { return }
            if let d = res.data(using: .utf8), let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
               let saved = obj["jd_cookie"] as? String {
                self.config.cookie = saved
                if !w.isEmpty { self.config.wgToken = w }
                self.saveConfig()
                self.showToast("已保存，正在检测 Cookie…")
                self.checkCookie(silent: true)
            } else {
                self.showToast("保存失败: " + String(res.prefix(140)), long: true)
            }
        }
    }

    /// 从 WKWebView 共享 Cookie 仓库读取京东登录态并合并进 JD_COOKIE。
    func grabWebCookies(auto: Bool, completion: @escaping (Bool) -> Void) {
        if !pythonOK {
            showToast("Python 运行时尚未就绪")
            completion(false)
            return
        }
        WKWebsiteDataStore.default().httpCookieStore.getAllCookies { [weak self] cookies in
            guard let self = self else { return }
            let names: Set<String> = ["pt_key", "pt_pin", "3AB9D23F7A4B3CSS", "3AB9D23F7A4B3C9B",
                                      "shshshfpa", "shshshfpb", "wq_skey", "wskey", "wg-sdk-token"]
            var got: [String: String] = [:]
            for c in cookies {
                let domain = c.domain.lowercased()
                guard domain.contains("jd.com") || domain.contains("3.cn") || domain.contains("jdl.com") || domain.contains("jd.hk") else { continue }
                guard names.contains(c.name) else { continue }
                if let old = got[c.name], old.count >= c.value.count { continue }
                got[c.name] = c.value
            }
            guard let key = got["pt_key"], let pin = got["pt_pin"], !key.isEmpty, !pin.isEmpty else {
                DispatchQueue.main.async {
                    self.showToast("未读取到 pt_key/pt_pin，请先在页面完成登录")
                    completion(false)
                }
                return
            }
            var raw = ""
            for (k, v) in got { raw += "\(k)=\(v); " }
            let arg = Self.json(["existing": self.config.cookie, "raw": raw, "wg": self.config.wgToken])
            PythonRuntime.shared.callAsync("merge_web_cookie", arg: arg) { res in
                if let d = res.data(using: .utf8),
                   let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                   let merged = obj["jd_cookie"] as? String, !merged.isEmpty {
                    DispatchQueue.main.async {
                        self.config.cookie = merged
                        self.saveConfig()
                        self.showToast(auto ? "已自动抓取并保存 Cookie" : "Cookie 已保存")
                        self.checkCookie(silent: true)
                        completion(true)
                    }
                } else {
                    DispatchQueue.main.async {
                        self.showToast("Cookie 合并失败: " + String(res.prefix(120)), long: true)
                        completion(false)
                    }
                }
            }
        }
    }

    // MARK: - run

    private func titleFor(_ source: String) -> String {
        switch source {
        case "boot": return "开机/启动自动"
        case "schedule": return "定时任务"
        case "single": return "单跑"
        default: return "手动"
        }
    }

    func runNow(source: String = "manual") {
        if busy { showToast("已有任务在运行"); return }
        guard pythonOK else { showToast("Python 运行时尚未就绪"); return }
        let fileSet = Set(config.enabled)
        let list: [[String: String]] = scripts.filter { fileSet.contains($0.file) }.map {
            ["file": $0.file, "name": $0.name]
        }
        if list.isEmpty {
            showToast("没有勾选任何任务")
            return
        }
        startRun(scripts: list, source: source, title: titleFor(source) + " · 跑一轮",
                 checkCookie: config.checkCookieBeforeRun, summary: config.runSummaryAtEnd)
    }

    func runSingle(file: String, name: String) {
        if busy { showToast("已有任务在运行"); return }
        guard pythonOK else { showToast("Python 运行时尚未就绪"); return }
        let stats = (file == "jd_sytj.py" || file == "jd_beans_7days_new.py")
        startRun(scripts: [["file": file, "name": name]], source: "single", title: "单跑 · " + name,
                 checkCookie: !stats && config.checkCookieBeforeRun, summary: false)
    }

    private func startRun(scripts list: [[String: String]], source: String, title: String, checkCookie: Bool, summary: Bool) {
        let port = BridgeServer.shared.port != 0 ? BridgeServer.shared.port : BridgeServer.shared.start()
        let extra: [String: Any] = ["JD_REQUEST_GAP": config.requestGap, "JD_PROXY_API": config.proxyApi]
        let arg: [String: Any] = [
            "scripts": list,
            "cookie": config.cookie,
            "port": Int(port),
            "source": source,
            "title": title,
            "extra": extra,
            "check_cookie": checkCookie,
            "summary": summary,
            "idle_timeout": config.idleTimeout,
            "max_timeout": config.maxTimeout,
        ]
        let argStr = Self.json(arg)
        busy = true
        UIApplication.shared.isIdleTimerDisabled = true
        bgTask = UIApplication.shared.beginBackgroundTask(withName: "jdrun") { [weak self] in
            if let t = self?.bgTask, t != .invalid {
                UIApplication.shared.endBackgroundTask(t)
                self?.bgTask = .invalid
            }
        }
        PythonRuntime.shared.callAsync("start_run", arg: argStr) { [weak self] res in
            guard let self = self else { return }
            var needLogin: (Bool, String)?
            if let d = res.data(using: .utf8), let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
                if (obj["need_login"] as? Bool) == true {
                    needLogin = (true, (obj["message"] as? String) ?? "Cookie 已失效")
                } else if let err = obj["error"] as? String, !err.isEmpty {
                    self.showToast("运行出错: " + String(err.prefix(80)), long: true)
                } else if let stopped = obj["stopped"] as? Bool, stopped {
                    self.showToast("任务已停止")
                } else {
                    self.showToast("本轮任务已结束")
                }
            } else {
                self.showToast("运行返回异常: " + String(res.prefix(140)), long: true)
            }
            self.busy = false
            UIApplication.shared.isIdleTimerDisabled = false
            if self.bgTask != .invalid {
                UIApplication.shared.endBackgroundTask(self.bgTask)
                self.bgTask = .invalid
            }
            self.refreshLogs()
            self.refreshCurrentLog(force: true)
            if let login = needLogin, login.0 {
                self.handleNeedLogin(reason: login.1)
            }
        }
    }

    private func handleNeedLogin(reason: String) {
        if config.autoRefreshCookie && sourceIsInteractive() {
            loginRequest = LoginRequest(autoGrab: true, waitSec: config.jdWaitSec, reason: reason)
        } else {
            showToast(reason + "（请打开网页登录抓取）", long: true)
        }
    }

    private var lastSource = ""

    private func sourceIsInteractive() -> Bool {
        return true
    }

    func stopRun() {
        guard pythonOK else { return }
        PythonRuntime.shared.callAsync("stop", arg: "{}") { _ in }
        showToast("已发送停止指令")
    }

    // MARK: - polling

    private func startPolling() {
        pollTimer?.invalidate()
        pollTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            self?.pollState()
        }
    }

    private func pollState() {
        guard pythonOK else { return }
        PythonRuntime.shared.callAsync("get_state", arg: "{}") { [weak self] res in
            guard let self = self else { return }
            guard let d = res.data(using: .utf8), let st = try? JSONDecoder().decode(RunState.self, from: d) else { return }
            let wasBusy = self.busy
            let wasPhase = self.state.phase
            self.state = st
            if let b = st.busy { self.busy = b }
            if self.busy || (st.log ?? "").isEmpty == false && self.currentLogName == "" {
                self.refreshCurrentLog()
            }
            if wasBusy && !self.busy {
                self.refreshLogs()
                self.refreshCurrentLog(force: true)
            }
            if wasPhase == "starting" && st.phase == "need_login" {
                self.handleNeedLogin(reason: st.message ?? "Cookie 已失效")
            }
        }
    }

    // MARK: - logs

    func refreshLogs() {
        let fm = FileManager.default
        var names: [String] = []
        if let items = try? fm.contentsOfDirectory(atPath: AppPaths.logsDir.path) {
            names = items.filter { $0.hasSuffix(".log") }.sorted(by: >)
        }
        logFiles = names
        if currentLogName.isEmpty || !names.contains(currentLogName) {
            currentLogName = names.first ?? ""
        }
    }

    func refreshCurrentLog(force: Bool = false) {
        let name = (state.log?.isEmpty == false) ? state.log! : currentLogName
        if name.isEmpty { return }
        if name != currentLogName {
            currentLogName = name
            lastLogSize = 0
            logText = ""
        }
        let url = AppPaths.logsDir.appendingPathComponent(name)
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
              let sizeNum = attrs[.size] as? NSNumber else { return }
        let size = sizeNum.intValue
        if size == lastLogSize && !force { return }
        if size > 400_000 {
            if let fh = try? FileHandle(forReadingFrom: url) {
                try? fh.seek(toOffset: UInt64(max(0, size - 400_000)))
                if let d = try? fh.readToEnd(), let s = String(data: d, encoding: .utf8) {
                    logText = s
                }
                try? fh.close()
            }
        } else if let s = try? String(contentsOf: url, encoding: .utf8) {
            logText = s
        }
        lastLogSize = size
    }

    func selectLog(_ name: String) {
        currentLogName = name
        lastLogSize = 0
        logText = ""
        refreshCurrentLog(force: true)
    }

    func clearLogs() {
        let fm = FileManager.default
        if let items = try? fm.contentsOfDirectory(atPath: AppPaths.logsDir.path) {
            for n in items where n.hasSuffix(".log") {
                try? fm.removeItem(at: AppPaths.logsDir.appendingPathComponent(n))
            }
        }
        logFiles = []
        currentLogName = ""
        logText = ""
        lastLogSize = 0
        showToast("日志已清空")
    }

    // MARK: - schedule / boot / background

    private func startScheduleTimer() {
        scheduleTimer?.invalidate()
        scheduleTimer = Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { [weak self] _ in
            self?.checkScheduleSlots()
        }
    }

    private func dayStamp() -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyyMMdd"
        return f.string(from: Date())
    }

    private func clockStamp() -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "HH:mm"
        return f.string(from: Date())
    }

    func checkScheduleSlots() {
        guard pythonOK, !busy else { return }
        let hm = clockStamp()
        let day = dayStamp()
        let ud = UserDefaults.standard
        if config.scheduleEnabled && hm == config.scheduleTime {
            if ud.string(forKey: "jd.fired.slot1") != day {
                ud.set(day, forKey: "jd.fired.slot1")
                runNow(source: "schedule")
                return
            }
        }
        if config.schedule2Enabled && hm == config.scheduleTime2 {
            if ud.string(forKey: "jd.fired.slot2") != day {
                ud.set(day, forKey: "jd.fired.slot2")
                runNow(source: "schedule")
            }
        }
    }

    private func startBootRun() {
        guard config.bootRun else { return }
        let delay = Double(max(5, config.bootDelay))
        bootTimer?.invalidate()
        bootTimer = Timer.scheduledTimer(withTimeInterval: delay, repeats: false) { [weak self] _ in
            guard let self = self, !self.busy else { return }
            if self.config.cookie.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return
            }
            self.runNow(source: "boot")
        }
    }

    func didEnterBackground() {
        let req = BGAppRefreshTaskRequest(identifier: kBGTaskID)
        req.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
        try? BGTaskScheduler.shared.submit(req)
    }

    func handleBackgroundRefresh(_ task: BGAppRefreshTask) {
        didEnterBackground()
        task.expirationHandler = {
            task.setTaskCompleted(success: false)
        }
        DispatchQueue.main.async {
            self.checkScheduleSlots()
            task.setTaskCompleted(success: true)
        }
    }

    // MARK: - helpers

    static func json(_ obj: Any) -> String {
        if JSONSerialization.isValidJSONObject(obj),
           let d = try? JSONSerialization.data(withJSONObject: obj, options: []),
           let s = String(data: d, encoding: .utf8) {
            return s
        }
        return "{}"
    }
}