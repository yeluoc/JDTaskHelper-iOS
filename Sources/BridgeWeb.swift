import Foundation
import UIKit
import WebKit

/// 给隐藏签名 WebView 找一个宿主容器（不挂在 UIWindow 上会被系统节流 JS 定时器）。
final class BridgeHost {
    static let shared = BridgeHost()
    private var window: UIWindow?

    private init() {}

    func containerView() -> UIView? {
        if let v = window?.rootViewController?.view {
            return v
        }
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        guard let scene = scenes.first else { return nil }
        let w = UIWindow(windowScene: scene)
        w.frame = scene.coordinateSpace.bounds
        let vc = UIViewController()
        vc.view.backgroundColor = .clear
        w.rootViewController = vc
        w.windowLevel = UIWindow.Level.normal
        w.alpha = 0.01
        w.isUserInteractionEnabled = false
        w.isHidden = false
        window = w
        return vc.view
    }
}

/// 一个账号一个隐藏 WKWebView 的签名会话，实现安卓 WebBridge 的 JSON 行协议操作集：
/// init / sign / fetch / aar / eid / page / screen / eval / goto / open / listen / sniff / close。
final class BridgeWeb: NSObject, WKNavigationDelegate {
    private var webView: WKWebView?
    private var env: [String: Any] = [:]
    private var templates: [String: String] = [:]
    private var didFinishLoading = false
    private var gen = 0
    private var pendingInitReply: (([String: Any]) -> Void)?
    private var timers: [DispatchSourceTimer] = []
    private var destroyed = false
    private var lastNavError: String?

    private func tpl(_ name: String) -> String {
        if let t = templates[name] { return t }
        guard let u = Bundle.main.resourceURL?.appendingPathComponent("bridge/" + name + ".js"),
              let s = try? String(contentsOf: u, encoding: .utf8) else {
            return ""
        }
        templates[name] = s
        return s
    }

    func handle(req: [String: Any], op: String, reply: @escaping ([String: Any]) -> Void) {
        switch op {
        case "init":
            handleInit(req: req, reply: reply)
        case "sign":
            let input = req.filter { $0.key != "op" }
            jsAsync("const __ARG__ = JSON.parse(ARG_JSON);\n" + tpl("sign"), ["ARG_JSON": Self.jsonString(input)]) { value, err in
                if let err = err {
                    reply(["error": "签名失败: " + err])
                    return
                }
                if let s = value as? String, !s.isEmpty {
                    reply(["h5st": s])
                } else {
                    reply(["error": "签名结果是空的"])
                }
            }
        case "fetch":
            let input = req.filter { $0.key != "op" }
            jsAsync("const __ARG__ = JSON.parse(ARG_JSON);\n" + tpl("fetch"), ["ARG_JSON": Self.jsonString(input)]) { value, err in
                if let err = err {
                    reply(["error": "页面请求失败: " + err])
                    return
                }
                if let d = value as? [String: Any] {
                    reply(d)
                } else {
                    reply(["error": "页面请求返回异常"])
                }
            }
        case "aar":
            let payload = req["payload"] ?? [:]
            jsAsync("const __PAYLOAD__ = JSON.parse(PAYLOAD_JSON);\n" + tpl("aar"), ["PAYLOAD_JSON": Self.jsonString(payload)]) { value, err in
                if let err = err {
                    reply(["error": "金融签名失败: " + err])
                    return
                }
                if let d = value as? [String: Any] {
                    reply(d)
                } else {
                    reply(["error": "金融签名返回异常"])
                }
            }
        case "eid":
            jsAsync(tpl("eid"), [:]) { value, err in
                if let err = err {
                    reply(["error": "获取 eid 失败: " + err])
                    return
                }
                reply(["eid": (value as? String) ?? ""])
            }
        case "page":
            jsAsync(tpl("page"), [:]) { value, err in
                if let err = err {
                    reply(["error": "读取页面信息失败: " + err])
                    return
                }
                if let d = value as? [String: Any] {
                    reply(d)
                } else {
                    reply(["href": "", "title": "", "actId": ""])
                }
            }
        case "screen":
            jsAsync(tpl("screen"), [:]) { value, _ in
                reply(["screen": (value as? String) ?? ""])
            }
        case "eval":
            let source = req["source"] as? String ?? ""
            jsAsync("return await eval(SRC);", ["SRC": source]) { value, err in
                if let err = err {
                    reply(["error": "执行 JS 失败: " + err])
                    return
                }
                reply(["value": value ?? ""])
            }
        case "goto":
            gotoPage(url: req["url"] as? String ?? "", marker: req["marker"] as? String ?? "", reply: reply)
        case "open":
            openPage(url: req["url"] as? String ?? "", waitMs: intValue(req["wait"], 2000), reply: reply)
        case "listen":
            listen(url: req["url"] as? String ?? "",
                   match: req["match"] as? String ?? "",
                   cookie: req["cookie"] as? String ?? "",
                   waitMs: intValue(req["wait"], 10000),
                   reply: reply)
        case "sniff":
            sniff(url: req["url"] as? String ?? "",
                  cookie: req["cookie"] as? String ?? "",
                  waitMs: intValue(req["wait"], 6000),
                  reply: reply)
        case "close":
            reply(["ok": true])
            teardown()
        default:
            reply(["error": "未知桥接操作: " + op])
        }
    }

    private func intValue(_ any: Any?, _ fallback: Int) -> Int {
        if let i = any as? Int { return i }
        if let d = any as? Double { return Int(d) }
        if let n = any as? NSNumber { return n.intValue }
        return fallback
    }

    private static func jsonString(_ obj: Any) -> String {
        if JSONSerialization.isValidJSONObject(obj),
           let d = try? JSONSerialization.data(withJSONObject: obj, options: []),
           let s = String(data: d, encoding: .utf8) {
            return s
        }
        return "{}"
    }

    // MARK: - init

    private func handleInit(req: [String: Any], reply: @escaping ([String: Any]) -> Void) {
        env = (req["env"] as? [String: Any]) ?? [:]
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = WKWebsiteDataStore.default()
        let uc = WKUserContentController()
        if let hook = Bundle.main.resourceURL?.appendingPathComponent("bridge/hook.js"),
           let src = try? String(contentsOf: hook, encoding: .utf8) {
            uc.addUserScript(WKUserScript(source: src, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        }
        cfg.userContentController = uc
        let wv = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 600), configuration: cfg)
        wv.navigationDelegate = self
        wv.isOpaque = false
        wv.backgroundColor = .clear
        if let host = BridgeHost.shared.containerView() {
            wv.frame = CGRect(x: 0, y: 0, width: max(120, host.bounds.width), height: 200)
            host.addSubview(wv)
        }
        webView = wv
        if let ua = env["FARM_UA"] as? String, !ua.isEmpty {
            wv.customUserAgent = ua
        }
        pendingInitReply = reply
        guard let page = env["FARM_PAGE"] as? String, let url = URL(string: page) else {
            pendingInitReply = nil
            reply(["ready": true, "headless": false])
            return
        }
        gen += 1
        let myGen = gen
        didFinishLoading = false
        lastNavError = nil
        let cookie = (env["FARM_COOKIE"] as? String) ?? ""
        setCookies(cookie) { [weak self] in
            guard let self = self, !self.destroyed, self.gen == myGen else { return }
            wv.load(URLRequest(url: url))
        }
        // 30 秒兜底：页面异常慢时也先放行，让 Python 侧按失败重试
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { [weak self] in
            guard let self = self, self.gen == myGen, let r = self.pendingInitReply else { return }
            self.pendingInitReply = nil
            r(["ready": true, "headless": false, "slow": true])
        }
    }

    // MARK: - navigation delegate

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        didFinishLoading = true
        injectPrepare()
        if let r = pendingInitReply {
            pendingInitReply = nil
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { r(["ready": true, "headless": false]) }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        navFailed(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        navFailed(error)
    }

    private func navFailed(_ error: Error) {
        let e = error as NSError
        if e.domain == NSURLErrorDomain && e.code == NSURLErrorCancelled { return }
        lastNavError = e.localizedDescription
        if let r = pendingInitReply {
            pendingInitReply = nil
            r(["ready": false, "error": "打开签名页面失败: " + e.localizedDescription])
        }
    }

    private func injectPrepare() {
        guard let wv = webView else { return }
        let prep = tpl("prepare")
        if prep.isEmpty { return }
        wv.callAsyncJavaScript(prep, arguments: [:], in: nil, in: .page) { _ in }
    }

    // MARK: - JS 执行

    private func jsAsync(_ body: String, _ arguments: [String: Any], completion: @escaping (Any?, String?) -> Void) {
        guard let wv = webView else {
            completion(nil, "签名网页尚未初始化")
            return
        }
        wv.callAsyncJavaScript(body, arguments: arguments, in: nil, in: .page) { result in
            switch result {
            case .success(let v):
                completion(v, nil)
            case .failure(let e):
                completion(nil, e.localizedDescription)
            }
        }
    }

    // MARK: - cookies

    private func setCookies(_ cookie: String, completion: @escaping () -> Void) {
        let pairs = Self.parseCookiePairs(cookie)
        if pairs.isEmpty {
            completion()
            return
        }
        let store = WKWebsiteDataStore.default().httpCookieStore
        let group = DispatchGroup()
        for (k, v) in pairs {
            var props: [HTTPCookiePropertyKey: Any] = [
                .name: k,
                .value: v,
                .domain: ".jd.com",
                .path: "/",
                .secure: "TRUE",
            ]
            if let c = HTTPCookie(properties: props) {
                group.enter()
                store.setCookie(c) {
                    group.leave()
                }
            }
        }
        group.notify(queue: .main) {
            completion()
        }
    }

    static func parseCookiePairs(_ cookie: String) -> [(String, String)] {
        var out: [(String, String)] = []
        let skip: Set<String> = [
            "user-agent", "ua", "client", "uuid", "openudid", "x-api-eid-token", "eid_token",
            "d_brand", "d_model", "osversion", "os_version", "build", "clientversion", "client_version",
            "screen", "wg-sdk-token", "area", "gps_area", "un_area", "longitude", "latitude",
            "lng", "lat", "tttparams", "partner", "unionid", "union_id",
        ]
        for part in cookie.split(separator: ";") {
            let item = part.trimmingCharacters(in: .whitespacesAndNewlines)
            guard let eq = item.firstIndex(of: "=") else { continue }
            let k = String(item[..<eq]).trimmingCharacters(in: .whitespaces)
            let v = String(item[item.index(after: eq)...]).trimmingCharacters(in: .whitespaces)
            if k.isEmpty || v.isEmpty { continue }
            if skip.contains(k.lowercased()) { continue }
            if k.range(of: "^[A-Za-z0-9_.\\-]+$", options: .regularExpression) == nil { continue }
            out.append((k, v))
        }
        return out
    }

    // MARK: - 定时轮询工具

    private func poll(interval: TimeInterval, deadline: Date, condition: @escaping () -> Bool, onSuccess: @escaping () -> Void, onTimeout: @escaping () -> Void) {
        let timer = DispatchSource.makeTimerSource(queue: .main)
        timer.schedule(deadline: .now() + interval, repeating: interval)
        var done = false
        timer.setEventHandler { [weak self] in
            if done { return }
            if self?.destroyed == true {
                done = true
                timer.cancel()
                return
            }
            if condition() {
                done = true
                timer.cancel()
                onSuccess()
            } else if Date() > deadline {
                done = true
                timer.cancel()
                onTimeout()
            }
        }
        timer.resume()
        timers.append(timer)
        if timers.count > 200 {
            for t in timers.prefix(100) { t.cancel() }
            timers.removeFirst(100)
        }
    }

    // MARK: - goto / open / listen / sniff

    private func gotoPage(url: String, marker: String, reply: @escaping ([String: Any]) -> Void) {
        guard let wv = webView, let u = URL(string: url) else {
            reply(["error": "无效 URL: " + url])
            return
        }
        gen += 1
        let myGen = gen
        didFinishLoading = false
        lastNavError = nil
        wv.load(URLRequest(url: u))
        let deadline = Date().addingTimeInterval(35)
        poll(interval: 0.35, deadline: deadline, condition: { [weak self] in
            guard let self = self, self.gen == myGen else { return false }
            guard self.didFinishLoading else { return false }
            if marker.isEmpty { return true }
            let cur = self.webView?.url?.absoluteString ?? ""
            return cur.contains(marker)
        }, onSuccess: {
            reply(["ok": true])
        }, onTimeout: { [weak self] in
            let cur = self?.webView?.url?.absoluteString ?? ""
            let nav = self?.lastNavError.map { "；加载错误: " + $0 } ?? ""
            reply(["error": "打开页面超时，当前地址: " + String(cur.prefix(160)) + nav])
        })
    }

    private func openPage(url: String, waitMs: Int, reply: @escaping ([String: Any]) -> Void) {
        guard let wv = webView, let u = URL(string: url) else {
            reply(["error": "无效 URL: " + url])
            return
        }
        gen += 1
        let myGen = gen
        didFinishLoading = false
        lastNavError = nil
        wv.load(URLRequest(url: u))
        let started = Date()
        let deadline = Date().addingTimeInterval(15)
        poll(interval: 0.25, deadline: deadline, condition: { [weak self] in
            guard let self = self, self.gen == myGen else { return true }
            return self.didFinishLoading || Date().timeIntervalSince(started) > 14.5
        }, onSuccess: { [weak self] in
            self?.afterDelay(Double(max(0, waitMs)) / 1000.0) {
                if let err = self?.lastNavError, self?.didFinishLoading != true {
                    reply(["error": "打开页面失败: " + err])
                } else {
                    reply(["ok": true])
                }
            }
        }, onTimeout: { [weak self] in
            self?.afterDelay(Double(max(0, waitMs)) / 1000.0) {
                if let err = self?.lastNavError, self?.didFinishLoading != true {
                    reply(["error": "打开页面失败: " + err])
                } else {
                    reply(["ok": true])
                }
            }
        })
    }

    private func afterDelay(_ seconds: Double, _ block: @escaping () -> Void) {
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [weak self] in
            if self?.destroyed == true { return }
            block()
        }
    }

    private func readSniffRows(_ completion: @escaping ([[String: Any]]) -> Void) {
        jsAsync("return JSON.stringify(window.__jdSniff || []);", [:]) { value, _ in
            var rows: [[String: Any]] = []
            if let s = value as? String, let d = s.data(using: .utf8),
               let arr = try? JSONSerialization.jsonObject(with: d) as? [[String: Any]] {
                rows = arr
            }
            completion(rows)
        }
    }

    private func listen(url: String, match: String, cookie: String, waitMs: Int, reply: @escaping ([String: Any]) -> Void) {
        guard let wv = webView, let u = URL(string: url) else {
            reply(["error": "无效 URL: " + url])
            return
        }
        gen += 1
        let myGen = gen
        didFinishLoading = false
        lastNavError = nil
        setCookies(cookie) { [weak self] in
            guard let self = self, !self.destroyed, self.gen == myGen else { return }
            wv.load(URLRequest(url: u))
        }
        let deadline = Date().addingTimeInterval(Double(max(waitMs, 1000)) / 1000.0)
        pollSniff(match: match, deadline: deadline, myGen: myGen, reply: reply)
    }

    private func pollSniff(match: String, deadline: Date, myGen: Int, reply: @escaping ([String: Any]) -> Void) {
        guard !destroyed, gen == myGen else {
            reply(["error": "页面已切换"])
            return
        }
        readSniffRows { [weak self] rows in
            guard let self = self else { return }
            if let row = rows.last(where: { ($0["url"] as? String ?? "").contains(match) }) {
                reply(["status": row["status"] ?? 0, "text": row["text"] ?? ""])
                return
            }
            if Date() > deadline {
                reply(["error": "等待页面请求超时: " + match])
                return
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) {
                self.pollSniff(match: match, deadline: deadline, myGen: myGen, reply: reply)
            }
        }
    }

    private func sniff(url: String, cookie: String, waitMs: Int, reply: @escaping ([String: Any]) -> Void) {
        guard let wv = webView, let u = URL(string: url) else {
            reply(["error": "无效 URL: " + url])
            return
        }
        gen += 1
        let myGen = gen
        didFinishLoading = false
        lastNavError = nil
        setCookies(cookie) { [weak self] in
            guard let self = self, !self.destroyed, self.gen == myGen else { return }
            wv.load(URLRequest(url: u))
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + Double(max(waitMs, 500)) / 1000.0) { [weak self] in
            guard let self = self else { return }
            if self.destroyed || self.gen != myGen {
                reply(["rows": []])
                return
            }
            self.readSniffRows { rows in
                reply(["rows": rows])
            }
        }
    }

    // MARK: - teardown

    func teardown() {
        destroyed = true
        gen += 1
        for t in timers { t.cancel() }
        timers.removeAll()
        pendingInitReply = nil
        webView?.navigationDelegate = nil
        webView?.removeFromSuperview()
        webView = nil
    }
}