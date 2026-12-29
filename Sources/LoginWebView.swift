import SwiftUI
import WebKit

/// 内置京东网页登录（用于抓取 pt_key/pt_pin/eid 等 Cookie，替代安卓端读取京东 App 内存）。
struct LoginWebView: UIViewRepresentable {
    let url: URL
    var onLoad: ((String) -> Void)? = nil
    var onFail: ((String) -> Void)? = nil

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
        cfg.defaultWebpagePreferences.allowsContentJavaScript = true
        let wv = WKWebView(frame: .zero, configuration: cfg)
        wv.navigationDelegate = context.coordinator
        wv.load(URLRequest(url: url))
        return wv
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKNavigationDelegate {
        var parent: LoginWebView

        init(_ parent: LoginWebView) {
            self.parent = parent
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            parent.onLoad?(webView.url?.absoluteString ?? "")
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            let e = error as NSError
            if e.domain == NSURLErrorDomain && e.code == NSURLErrorCancelled { return }
            parent.onFail?(e.localizedDescription)
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            let e = error as NSError
            if e.domain == NSURLErrorDomain && e.code == NSURLErrorCancelled { return }
            parent.onFail?(e.localizedDescription)
        }
    }
}

struct LoginSheet: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    let request: LoginRequest

    @State private var loadCount = 0
    @State private var didAutoGrab = false
    @State private var loadError = ""
    @State private var loading = true
    @State private var reloadToken = 0

    private var loginURL: URL {
        URL(string: "https://plogin.m.jd.com/login/login?returnurl=https%3A%2F%2Fm.jd.com%2F")!
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("京东网页登录抓取").font(.headline)
                    Text(request.reason).font(.caption).foregroundColor(.secondary)
                }
                Spacer()
                Button("关闭") { dismiss() }
            }
            .padding(12)
            .background(Color(.secondarySystemBackground))

            ZStack(alignment: .top) {
                LoginWebView(url: loginURL, onLoad: { url in
                    loadCount += 1
                    loading = false
                    loadError = ""
                    if request.autoGrab && !didAutoGrab {
                        didAutoGrab = true
                        let delay = Double(max(4, request.waitSec))
                        DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
                            model.grabWebCookies(auto: true) { ok in
                                if ok { dismiss() }
                            }
                        }
                    }
                }, onFail: { msg in
                    loading = false
                    loadError = msg
                })
                .id(reloadToken)

                if loading {
                    VStack(spacing: 8) {
                        ProgressView()
                        Text("正在打开京东登录页…").font(.caption).foregroundColor(.secondary)
                    }
                    .padding(.top, 60)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            if !loadError.isEmpty {
                HStack(spacing: 8) {
                    Text("页面加载失败：" + loadError)
                        .font(.caption)
                        .foregroundColor(.red)
                        .lineLimit(2)
                    Spacer()
                    Button("重试") {
                        loading = true
                        loadError = ""
                        reloadToken += 1
                    }
                    .font(.caption)
                    .buttonStyle(.bordered)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
            }

            VStack(spacing: 8) {
                Text("登录成功后点下方按钮读取 Cookie（已登录过会自动带出）。")
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .multilineTextAlignment(.center)
                HStack(spacing: 8) {
                    Button {
                        model.grabWebCookies(auto: false) { ok in
                            if ok { dismiss() }
                        }
                    } label: {
                        Text("读取 Cookie 并保存").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)

                    Button {
                        loading = true
                        loadError = ""
                        reloadToken += 1
                    } label: {
                        Text("重新加载").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.large)
                }
            }
            .padding(12)
        }
        .onAppear {
            if request.autoGrab {
                DispatchQueue.main.asyncAfter(deadline: .now() + Double(max(6, request.waitSec))) {
                    if !didAutoGrab {
                        didAutoGrab = true
                        model.grabWebCookies(auto: true) { ok in
                            if ok { dismiss() }
                        }
                    }
                }
            }
        }
    }
}