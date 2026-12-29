import SwiftUI
import UIKit

struct CardBox<Content: View>: View {
    let title: String
    let content: Content

    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.subheadline).fontWeight(.semibold).foregroundColor(.secondary)
            content
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color(.secondarySystemGroupedBackground)))
        .padding(.horizontal, 12)
    }
}

func chipView(_ text: String) -> some View {
    Text(text)
        .font(.caption2)
        .padding(.horizontal, 8)
        .padding(.vertical, 4)
        .background(Capsule().fill(Color(.tertiarySystemGroupedBackground)))
}

struct ContentView: View {
    @EnvironmentObject var model: AppModel
    @State private var showPaste = false
    @State private var draftCookie = ""
    @State private var draftWg = ""
    @State private var scriptSearch = ""

    var body: some View {
        ZStack(alignment: .bottom) {
            Color(.systemGroupedBackground).ignoresSafeArea()
            ScrollView {
                VStack(spacing: 12) {
                    StatusCard()
                    CookieCard(showPaste: $showPaste, draftCookie: $draftCookie, draftWg: $draftWg)
                    ScriptsCard(scriptSearch: $scriptSearch)
                    AutoCard()
                    LogsCard()
                    Text("京东任务助手 iOS v4.0 · 移植自 SukiSU / Magisk 模块 v4.0")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                        .padding(.bottom, 24)
                }
                .padding(.top, 10)
            }
            if !model.toast.isEmpty {
                Text(model.toast)
                    .font(.footnote)
                    .foregroundColor(.white)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(Capsule().fill(Color.black.opacity(0.82)))
                    .padding(.bottom, 34)
            }
        }
        .sheet(item: $model.loginRequest) { req in
            LoginSheet(request: req).environmentObject(model)
        }
    }
}

struct StatusCard: View {
    @EnvironmentObject var model: AppModel

    private var cookieChip: String {
        guard let st = model.cookieStatus else { return "Cookie 未检测" }
        switch st.status ?? "" {
        case "valid": return "Cookie 有效"
        case "expired": return "Cookie 失效"
        case "missing", "empty": return "Cookie 未配置"
        case "error": return "Cookie 检测异常"
        default: return "Cookie 未检测"
        }
    }

    private var progressValue: Double {
        let total = Double(max(model.state.total ?? 0, 1))
        let idx = Double(max(model.state.index ?? 0, 0))
        return min(1.0, max(0.0, idx / total))
    }

    private var progressText: String {
        let phase = model.state.phase ?? ""
        if phase == "starting" { return "正在启动（Cookie 预检）…" }
        let idx = model.state.index ?? 0
        let total = model.state.total ?? 0
        let name = model.state.name ?? model.state.script ?? ""
        let label = model.state.activity?.label ?? ""
        return "\(idx)/\(total) \(name) · \(label)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("京东任务助手").font(.title3).bold()
                    Text("网页签名桥 · 内嵌 Python 全任务脚本 · 定时/保活")
                        .font(.caption)
                        .foregroundColor(.secondary)
                }
                Spacer()
                Text(model.busy ? "运行中" : "空闲")
                    .font(.caption).bold()
                    .padding(.horizontal, 10).padding(.vertical, 5)
                    .background(Capsule().fill(model.busy ? Color.green.opacity(0.18) : Color.gray.opacity(0.16)))
                    .foregroundColor(model.busy ? .green : .secondary)
            }
            HStack(spacing: 6) {
                chipView(cookieChip)
                chipView("脚本 \(model.config.enabled.count)/\(model.scripts.count)")
                chipView(model.config.scheduleEnabled ? "定时 \(model.config.scheduleTime)" : "未定时")
                if !model.pythonOK { chipView("Python 初始化中") }
            }
            if model.busy {
                VStack(alignment: .leading, spacing: 4) {
                    ProgressView(value: progressValue)
                    Text(progressText).font(.caption).foregroundColor(.secondary).lineLimit(2)
                }
            }
            HStack(spacing: 8) {
                Button { model.runNow() } label: {
                    Label("立即跑一轮", systemImage: "play.fill").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .disabled(model.busy)

                Button { model.stopRun() } label: {
                    Label("停止", systemImage: "stop.fill").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
                .tint(.red)
            }
            HStack(spacing: 8) {
                Button("收益统计") { model.runSingle(file: "jd_sytj.py", name: "收益统计") }
                    .frame(maxWidth: .infinity).buttonStyle(.bordered).controlSize(.small)
                Button("7天京豆统计") { model.runSingle(file: "jd_beans_7days_new.py", name: "豆子7天统计") }
                    .frame(maxWidth: .infinity).buttonStyle(.bordered).controlSize(.small)
                Button("强杀") { model.stopRun() }
                    .frame(maxWidth: .infinity).buttonStyle(.bordered).tint(.red).controlSize(.small)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color(.secondarySystemGroupedBackground)))
        .padding(.horizontal, 12)
    }
}

struct CookieCard: View {
    @EnvironmentObject var model: AppModel
    @Binding var showPaste: Bool
    @Binding var draftCookie: String
    @Binding var draftWg: String

    private var bannerTitle: String {
        guard let st = model.cookieStatus else { return "Cookie 状态：尚未检测" }
        switch st.status ?? "" {
        case "valid":
            let who = (st.nickname?.isEmpty == false) ? (st.nickname ?? "") : (st.pin ?? "")
            var extra = ""
            if let beans = st.bean_count, beans >= 0 { extra = " · 京豆 \(beans)" }
            return "Cookie 有效 · " + who + extra
        case "expired":
            return "Cookie 已失效，请重新网页登录抓取"
        case "missing", "empty":
            return st.message ?? "Cookie 未配置"
        case "error":
            return st.message ?? "Cookie 检测异常"
        default:
            return st.message ?? "Cookie 状态未知"
        }
    }

    private var bannerSub: String {
        guard let st = model.cookieStatus else { return "支持实时接口验活、内嵌京东网页登录抓取或手动粘贴" }
        var parts: [String] = []
        if let p = st.ua_platform, !p.isEmpty { parts.append("平台 " + p) }
        if st.has_wg == true { parts.append("wg-token 正常") } else if st.has_wg == false { parts.append("缺 wg-token（可手动粘贴）") }
        if let t = st.checked_at, !t.isEmpty { parts.append("检测时间 " + t) }
        return parts.joined(separator: " · ")
    }

    private var bannerColor: Color {
        switch model.cookieStatus?.status ?? "" {
        case "valid": return .green
        case "expired", "missing", "empty": return .red
        case "error": return .orange
        default: return .secondary
        }
    }

    var body: some View {
        CardBox("Cookie 状态与续期") {
            VStack(alignment: .leading, spacing: 4) {
                Text(bannerTitle).font(.subheadline).bold().foregroundColor(bannerColor)
                Text(bannerSub).font(.caption).foregroundColor(.secondary)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Color(.tertiarySystemGroupedBackground)))

            HStack(spacing: 8) {
                Button(model.checking ? "检测中…" : "检测 Cookie 有效性") {
                    model.checkCookie()
                }
                .frame(maxWidth: .infinity)
                .buttonStyle(.bordered)
                .controlSize(.small)

                Button("网页登录抓取") {
                    model.loginRequest = LoginRequest(autoGrab: false, waitSec: model.config.jdWaitSec,
                                                      reason: "在页面登录京东后读取 pt_key/pt_pin/eid")
                }
                .frame(maxWidth: .infinity)
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
            }

            Button(showPaste ? "收起手动粘贴" : "手动粘贴 / 编辑 Cookie") {
                showPaste.toggle()
                if showPaste {
                    draftCookie = model.config.cookie
                    draftWg = model.config.wgToken
                }
            }
            .font(.subheadline)
            .buttonStyle(.borderless)

            if showPaste {
                VStack(alignment: .leading, spacing: 6) {
                    Text("JD_COOKIE（支持仅填 pt_key/pt_pin，自动保留原设备参数）")
                        .font(.caption2)
                        .foregroundColor(.secondary)
                    TextEditor(text: $draftCookie)
                        .frame(height: 96)
                        .font(.system(size: 11, design: .monospaced))
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.gray.opacity(0.3)))
                    TextField("wg-sdk-token（可选，jdd01 开头）", text: $draftWg)
                        .font(.system(size: 12))
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .textFieldStyle(.roundedBorder)
                    Button("保存并立即检测") {
                        model.saveManualCookie(cookie: draftCookie, wg: draftWg)
                        showPaste = false
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                }
            }

            Divider()

            Toggle("运行前检测 Cookie 有效性", isOn: $model.config.checkCookieBeforeRun).font(.subheadline)
            Toggle("Cookie 失效时自动拉起网页登录抓取", isOn: $model.config.autoRefreshCookie).font(.subheadline)
            HStack {
                Text("拉起京东等待加载").font(.subheadline)
                Spacer()
                Picker("", selection: $model.config.jdWaitSec) {
                    ForEach([8, 12, 16, 18, 20, 25, 35], id: \.self) { v in
                        Text("\(v) 秒").tag(v)
                    }
                }
                .pickerStyle(.menu)
            }
        }
        .onChange(of: model.config.checkCookieBeforeRun) { _ in model.saveConfig() }
        .onChange(of: model.config.autoRefreshCookie) { _ in model.saveConfig() }
        .onChange(of: model.config.jdWaitSec) { _ in model.saveConfig() }
    }
}

struct ScriptsCard: View {
    @EnvironmentObject var model: AppModel
    @Binding var scriptSearch: String
    @State private var expanded = false

    private var filtered: [ScriptInfo] {
        let kw = scriptSearch.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if kw.isEmpty { return model.scripts }
        return model.scripts.filter { $0.name.lowercased().contains(kw) || $0.file.lowercased().contains(kw) }
    }

    private func enabledBinding(_ file: String) -> Binding<Bool> {
        Binding(get: {
            model.config.enabled.contains(file)
        }, set: { on in
            if on {
                if !model.config.enabled.contains(file) { model.config.enabled.append(file) }
            } else {
                model.config.enabled.removeAll { $0 == file }
            }
        })
    }

    var body: some View {
        CardBox("任务开关（支持单跑调试）") {
            HStack {
                Text("已启用 \(model.config.enabled.count) / \(model.scripts.count) 个脚本")
                    .font(.caption)
                    .foregroundColor(.secondary)
                Spacer()
                Button(expanded ? "收起" : "展开") { expanded.toggle() }
                    .font(.caption)
                    .buttonStyle(.borderless)
            }
            if expanded {
                TextField("搜索脚本名称或文件名（如：农场 / 种豆 / 7days）", text: $scriptSearch)
                    .textFieldStyle(.roundedBorder)
                    .font(.caption)
                HStack(spacing: 6) {
                    Button("推荐默认") { setDefault() }.buttonStyle(.bordered).controlSize(.mini)
                    Button("全选") { model.config.enabled = model.scripts.map { $0.file } }.buttonStyle(.bordered).controlSize(.mini)
                    Button("全不选") { model.config.enabled = [] }.buttonStyle(.bordered).controlSize(.mini)
                    Button("保存开关") { model.saveConfig(); model.showToast("任务开关已保存") }
                        .buttonStyle(.borderedProminent).controlSize(.mini)
                }
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(filtered) { s in
                            HStack(spacing: 8) {
                                Toggle(isOn: enabledBinding(s.file)) {
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(s.name).font(.footnote)
                                        Text(s.file).font(.system(size: 10)).foregroundColor(.secondary)
                                    }
                                }
                                .toggleStyle(.switch)
                                .controlSize(.mini)
                                Button("单跑") {
                                    model.runSingle(file: s.file, name: s.name)
                                }
                                .font(.caption2)
                                .buttonStyle(.bordered)
                                .controlSize(.mini)
                            }
                            .padding(.vertical, 5)
                            Divider()
                        }
                    }
                }
                .frame(maxHeight: 320)
            }
        }
    }

    private func setDefault() {
        let excluded: Set<String> = ["jd_yjwc.py", "jd_pingjia.py"]
        model.config.enabled = model.scripts.map { $0.file }.filter { !excluded.contains($0) }
    }
}

struct AutoCard: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        CardBox("自动运行与保活") {
            Toggle("启动 App 后自动跑一轮", isOn: $model.config.bootRun).font(.subheadline)
            HStack {
                Text("启动延时（秒）").font(.subheadline)
                Spacer()
                TextField("40", value: $model.config.bootDelay, format: .number)
                    .keyboardType(.numberPad).multilineTextAlignment(.trailing)
                    .frame(width: 70).textFieldStyle(.roundedBorder)
            }
            Toggle("每天定时跑", isOn: $model.config.scheduleEnabled).font(.subheadline)
            HStack {
                Text("定时时间（HH:mm）").font(.subheadline)
                Spacer()
                TextField("09:30", text: $model.config.scheduleTime)
                    .multilineTextAlignment(.trailing).frame(width: 70).textFieldStyle(.roundedBorder)
            }
            Toggle("追加第二定时", isOn: $model.config.schedule2Enabled).font(.subheadline)
            HStack {
                Text("第二定时时间（HH:mm）").font(.subheadline)
                Spacer()
                TextField("21:30", text: $model.config.scheduleTime2)
                    .multilineTextAlignment(.trailing).frame(width: 70).textFieldStyle(.roundedBorder)
            }
            Divider()
            Toggle("后台保活（静默音频防挂起）", isOn: $model.config.keepAliveEnabled).font(.subheadline)
            Toggle("末尾自动执行收益统计", isOn: $model.config.runSummaryAtEnd).font(.subheadline)
            HStack {
                Text("请求间隔 JD_REQUEST_GAP").font(.subheadline)
                Spacer()
                TextField("默认", text: $model.config.requestGap)
                    .multilineTextAlignment(.trailing).frame(width: 80).textFieldStyle(.roundedBorder)
            }
            HStack {
                Text("代理 API（JD_PROXY_API）").font(.subheadline)
                Spacer()
                TextField("留空直连", text: $model.config.proxyApi)
                    .multilineTextAlignment(.trailing).frame(width: 150).textFieldStyle(.roundedBorder)
            }
            HStack {
                Text("空闲卡死阈值（秒）").font(.subheadline)
                Spacer()
                TextField("120", value: $model.config.idleTimeout, format: .number)
                    .keyboardType(.numberPad).multilineTextAlignment(.trailing)
                    .frame(width: 70).textFieldStyle(.roundedBorder)
            }
            HStack {
                Text("单脚本硬上限（0=不限）").font(.subheadline)
                Spacer()
                TextField("0", value: $model.config.maxTimeout, format: .number)
                    .keyboardType(.numberPad).multilineTextAlignment(.trailing)
                    .frame(width: 70).textFieldStyle(.roundedBorder)
            }
            HStack(spacing: 8) {
                Button("保存设置") {
                    model.saveConfig()
                    model.applyKeepAlive()
                    model.showToast("设置已保存")
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
                Spacer()
                Button("立即应用保活") {
                    model.applyKeepAlive()
                    model.showToast(model.config.keepAliveEnabled ? "保活已开启" : "保活已关闭")
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }
        }
    }
}

struct LogsCard: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        CardBox("运行日志") {
            HStack(spacing: 6) {
                Menu {
                    if model.logFiles.isEmpty {
                        Text("暂无日志")
                    } else {
                        ForEach(model.logFiles, id: \.self) { name in
                            Button(name) { model.selectLog(name) }
                        }
                    }
                } label: {
                    HStack(spacing: 4) {
                        Text(model.currentLogName.isEmpty ? "暂无运行日志" : model.currentLogName)
                            .lineLimit(1).font(.caption)
                        Spacer()
                        Image(systemName: "chevron.down").font(.caption2)
                    }
                    .padding(8)
                    .background(RoundedRectangle(cornerRadius: 8).fill(Color(.tertiarySystemGroupedBackground)))
                }
                Button("刷新") {
                    model.refreshLogs()
                    model.refreshCurrentLog(force: true)
                }
                .buttonStyle(.bordered).controlSize(.mini)
                Button("复制") {
                    UIPasteboard.general.string = model.logText
                    model.showToast("已复制日志")
                }
                .buttonStyle(.bordered).controlSize(.mini)
                Button("清空") { model.clearLogs() }
                    .buttonStyle(.bordered).tint(.red).controlSize(.mini)
            }
            ScrollView {
                Text(model.logText.isEmpty ? "等待运行日志…" : model.logText)
                    .font(.system(size: 11, design: .monospaced))
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .textSelection(.enabled)
            }
            .frame(height: 260)
            .padding(8)
            .background(RoundedRectangle(cornerRadius: 8).fill(Color(.tertiarySystemGroupedBackground)))
        }
    }
}