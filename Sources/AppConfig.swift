import Foundation

enum AppPaths {
    static var docs: URL { FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0] }
    static var dataDir: URL { docs.appendingPathComponent("jd_data", isDirectory: true) }
    static var kitDir: URL { dataDir.appendingPathComponent("jdkit", isDirectory: true) }
    static var logsDir: URL { dataDir.appendingPathComponent("logs", isDirectory: true) }
    static var configFile: URL { docs.appendingPathComponent("config.json") }
}

struct ScriptInfo: Codable, Identifiable, Hashable {
    let file: String
    let name: String
    var id: String { file }
}

struct AppConfig: Codable {
    var cookie: String = ""
    var wgToken: String = ""
    var enabled: [String] = []
    var checkCookieBeforeRun: Bool = true
    var autoRefreshCookie: Bool = true
    var jdWaitSec: Int = 12
    var bootRun: Bool = true
    var bootDelay: Int = 40
    var scheduleEnabled: Bool = false
    var scheduleTime: String = "09:30"
    var schedule2Enabled: Bool = false
    var scheduleTime2: String = "21:30"
    var keepAliveEnabled: Bool = true
    var runSummaryAtEnd: Bool = true
    var requestGap: String = ""
    var proxyApi: String = ""
    var idleTimeout: Int = 120
    var maxTimeout: Int = 0

    init() {}

    enum CodingKeys: String, CodingKey {
        case cookie, wgToken, enabled, checkCookieBeforeRun, autoRefreshCookie, jdWaitSec
        case bootRun, bootDelay, scheduleEnabled, scheduleTime, schedule2Enabled, scheduleTime2
        case keepAliveEnabled, runSummaryAtEnd, requestGap, proxyApi, idleTimeout, maxTimeout
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        cookie = try c.decodeIfPresent(String.self, forKey: .cookie) ?? ""
        wgToken = try c.decodeIfPresent(String.self, forKey: .wgToken) ?? ""
        enabled = try c.decodeIfPresent([String].self, forKey: .enabled) ?? []
        checkCookieBeforeRun = try c.decodeIfPresent(Bool.self, forKey: .checkCookieBeforeRun) ?? true
        autoRefreshCookie = try c.decodeIfPresent(Bool.self, forKey: .autoRefreshCookie) ?? true
        jdWaitSec = try c.decodeIfPresent(Int.self, forKey: .jdWaitSec) ?? 12
        bootRun = try c.decodeIfPresent(Bool.self, forKey: .bootRun) ?? true
        bootDelay = try c.decodeIfPresent(Int.self, forKey: .bootDelay) ?? 40
        scheduleEnabled = try c.decodeIfPresent(Bool.self, forKey: .scheduleEnabled) ?? false
        scheduleTime = try c.decodeIfPresent(String.self, forKey: .scheduleTime) ?? "09:30"
        schedule2Enabled = try c.decodeIfPresent(Bool.self, forKey: .schedule2Enabled) ?? false
        scheduleTime2 = try c.decodeIfPresent(String.self, forKey: .scheduleTime2) ?? "21:30"
        keepAliveEnabled = try c.decodeIfPresent(Bool.self, forKey: .keepAliveEnabled) ?? true
        runSummaryAtEnd = try c.decodeIfPresent(Bool.self, forKey: .runSummaryAtEnd) ?? true
        requestGap = try c.decodeIfPresent(String.self, forKey: .requestGap) ?? ""
        proxyApi = try c.decodeIfPresent(String.self, forKey: .proxyApi) ?? ""
        idleTimeout = try c.decodeIfPresent(Int.self, forKey: .idleTimeout) ?? 120
        maxTimeout = try c.decodeIfPresent(Int.self, forKey: .maxTimeout) ?? 0
    }
}

struct CookieStatus: Codable {
    var valid: Bool?
    var status: String?
    var pin: String?
    var nickname: String?
    var bean_count: Int?
    var ua_platform: String?
    var has_pt_key: Bool?
    var has_wg: Bool?
    var has_eid: Bool?
    var has_ua: Bool?
    var has_uuid: Bool?
    var missing: [String]?
    var message: String?
    var checked_at: String?
}

struct ActivityInfo: Codable {
    var phase: String?
    var label: String?
    var silent_sec: Int?
    var warn: Bool?
    var io_count: Int?
}

struct RunState: Codable {
    var busy: Bool?
    var source: String?
    var title: String?
    var script: String?
    var name: String?
    var index: Int?
    var total: Int?
    var started_at: Double?
    var ended_at: Double?
    var phase: String?
    var log: String?
    var message: String?
    var activity: ActivityInfo?
}