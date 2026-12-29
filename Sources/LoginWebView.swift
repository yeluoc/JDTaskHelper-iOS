import SwiftUI
import WebKit

/// 内置京东网页登录（用于抓取 pt_key/pt_pin/eid 等 Cookie，替代安卓端读取京东 App 内存）。
struct LoginWebView: UIViewRepresentable {
    let url: URL
    var onLoad: ((String) -> Void)? = nil

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .default()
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
    }
}

struct LoginSheet: View {
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    let request: LoginRequest
    @State private var loadCount = 0
    @State private var didAutoGrab = false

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

            LoginWebView(url: URL(string: "https://home.m.jd.com/")!, onLoad: { _ in
                loadCount += 1
                if request.autoGrab && !didAutoGrab && loadCount >= 1 {
                    didAutoGrab = true
                    let delay = Double(max(3, request.waitSec))
                    DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
                        model.grabWebCookies(auto: true) { ok in
                            if ok { dismiss() }
                        }
                    }
                }
            })
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            VStack(spacing: 8) {
                Text("在页面里登录京东账号（可用验证码/密码登录），完成后点下方按钮读取 Cookie。")
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .multilineTextAlignment(.center)
                Button {
                    model.grabWebCookies(auto: false) { ok in
                        if ok { dismiss() }
                    }
                } label: {
                    Text("读取 Cookie 并保存").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
            }
            .padding(12)
        }
        .onAppear {
            if request.autoGrab {
                // 页面若已登录（Cookie 仍有效），即使没触发 didFinish 也能自动抓一次
                DispatchQueue.main.asyncAfter(deadline: .now() + Double(max(4, request.waitSec))) {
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