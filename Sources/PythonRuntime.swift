import Foundation
import UIKit
import Darwin

/// 内嵌 CPython（Python-Apple-support 3.13）调用封装。
final class PythonRuntime {
    static let shared = PythonRuntime()

    private(set) var ready = false
    private(set) var lastError: String = ""
    private let queue = DispatchQueue(label: "jd.python.calls", qos: .userInitiated, attributes: .concurrent)

    private init() {}

    /// 在主线程调用一次：复制 jdkit、设置环境变量并初始化解释器。
    func start() -> Bool {
        if ready { return true }
        let fm = FileManager.default
        try? fm.createDirectory(at: AppPaths.dataDir, withIntermediateDirectories: true)
        try? fm.createDirectory(at: AppPaths.logsDir, withIntermediateDirectories: true)
        try? fm.createDirectory(at: AppPaths.kitDir, withIntermediateDirectories: true)
        Self.syncKit()
        guard let res = Bundle.main.resourcePath else {
            lastError = "no resource path"
            return false
        }
        setenv("JD_IOS_DATA", AppPaths.dataDir.path, 1)
        setenv("HOME", AppPaths.docs.path, 1)
        setenv("TMPDIR", NSTemporaryDirectory(), 1)
        setenv("PYTHONUTF8", "1", 1)
        let rc = jdpy_init(res + "/python3.13",
                           res + "/site-packages",
                           AppPaths.kitDir.path,
                           res + "/runner",
                           AppPaths.dataDir.path)
        if rc != 0 {
            lastError = String(cString: jdpy_last_error())
            return false
        }
        ready = true
        _ = call("init", arg: "{}")
        return true
    }

    /// 把 App 内置的 jdkit 明文脚本同步到 Documents（bundle 只读，cache/earnings 需要可写目录）。
    static func syncKit() {
        let fm = FileManager.default
        guard let srcRoot = Bundle.main.resourceURL?.appendingPathComponent("jdkit") else { return }
        let dstRoot = AppPaths.kitDir
        let short = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "1"
        let build = (Bundle.main.infoDictionary?["CFBundleVersion"] as? String) ?? "1"
        let marker = short + "-" + build
        let key = "jd.kit.synced.marker"
        let prev = UserDefaults.standard.string(forKey: key)
        let missing = !fm.fileExists(atPath: dstRoot.appendingPathComponent("account_common.py").path)
        if prev == marker && !missing { return }
        if let items = try? fm.contentsOfDirectory(at: srcRoot, includingPropertiesForKeys: nil) {
            for item in items where item.pathExtension == "py" {
                let dst = dstRoot.appendingPathComponent(item.lastPathComponent)
                try? fm.removeItem(at: dst)
                try? fm.copyItem(at: item, to: dst)
            }
        }
        UserDefaults.standard.set(marker, forKey: key)
    }

    @discardableResult
    func call(_ fn: String, arg: String = "{}") -> String {
        if !ready { return "{\"ok\":false,\"error\":\"python not ready\"}" }
        var out = "{\"ok\":false,\"error\":\"empty result\"}"
        arg.withCString { argPtr in
            fn.withCString { fnPtr in
                if let p = jdpy_call("ios_runner", fnPtr, argPtr) {
                    out = String(cString: p)
                    jdpy_free(p)
                }
            }
        }
        return out
    }

    func callAsync(_ fn: String, arg: String = "{}", completion: @escaping (String) -> Void) {
        queue.async {
            let r = self.call(fn, arg: arg)
            DispatchQueue.main.async { completion(r) }
        }
    }
}