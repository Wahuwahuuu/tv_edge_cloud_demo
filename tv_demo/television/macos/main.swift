import AppKit
import WebKit
import AVFoundation
import Speech

private let appName = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "SparkLabTV"

// A desktop window for the same local TV. A browser or another window can
// already own the service, so only terminate a process that we launched.
final class Television: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate {
    private let home = URL(string: "http://127.0.0.1:8767/")!
    private var window: NSWindow!
    private var screen: WKWebView!
    private var provider: ProviderView?
    private var process: Process?
    private var launching = false
    private let speech = LocalSpeech()
    private let label = NSTextField(labelWithString: "正在打开 \(appName)…")

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.appearance = NSAppearance(named: .darkAqua)
        let menu = NSMenu()
        for (name, commands) in [
            (appName, [("退出 \(appName)", "terminate:", "q")]),
            ("文件", [("关闭窗口","performClose:","w")]),
            ("编辑", [("撤销","undo:","z"), ("剪切","cut:","x"), ("复制","copy:","c"),
                      ("粘贴","paste:","v"), ("全选","selectAll:","a")]),
            ("显示", [("重新载入","reload:","r"), ("进入全屏","toggleFullScreen:","f")])
        ] {
            let item = menu.addItem(withTitle: name, action: nil, keyEquivalent: "")
            let sub = NSMenu(title: name)
            for (title, action, key) in commands {
                sub.addItem(withTitle: title, action: NSSelectorFromString(action), keyEquivalent: key)
            }
            item.submenu = sub
        }
        NSApp.mainMenu = menu
        let frame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
        let w = min(1440, frame.width * 0.92, (frame.height - 64) * 16 / 9)
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: w, height: w * 9 / 16),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = appName
        window.isReleasedWhenClosed = false
        window.backgroundColor = NSColor(calibratedRed: 0.03, green: 0.05, blue: 0.07, alpha: 1)
        window.contentMinSize = NSSize(width: 800, height: 500)
        window.center()
        window.collectionBehavior = .fullScreenPrimary
        let config = WKWebViewConfiguration()
        config.mediaTypesRequiringUserActionForPlayback = []
        config.userContentController.add(self, name: "television")
        screen = WKWebView(frame: window.contentView!.bounds, configuration: config)
        screen.navigationDelegate = self
        screen.underPageBackgroundColor = window.backgroundColor
        screen.autoresizingMask = [.width, .height]
        screen.isHidden = true
        window.contentView!.addSubview(screen)
        label.alignment = .center
        label.textColor = .white
        label.font = NSFont.systemFont(ofSize: 17, weight: .medium)
        label.translatesAutoresizingMaskIntoConstraints = false
        window.contentView!.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: window.contentView!.centerXAnchor),
            label.centerYAnchor.constraint(equalTo: window.contentView!.centerYAnchor)
        ])
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        speech.report = { [weak self] status, text in
            self?.screen.callAsyncJavaScript("window.tvSpeech(status, text)",
                arguments: ["status": status, "text": text], in: nil, in: .page, completionHandler: nil)
        }
        connect(0)
    }

    private func startService() throws {
        let job = Process()
        let root = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent()
        job.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        job.currentDirectoryURL = root
        job.arguments = ["-B", "-m", "tv_demo", "tv"]
        job.standardInput = FileHandle.nullDevice
        job.standardOutput = FileHandle.nullDevice
        job.standardError = FileHandle.standardError
        try job.run()
        process = job
    }

    private func connect(_ attempt: Int) {
        let endpoint = URL(string: "api/library?ping=1", relativeTo: home)!.absoluteURL
        let request = URLRequest(url: endpoint, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 1.5)
        URLSession.shared.dataTask(with: request) { [weak self] data, _, _ in
            let info = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            let ready = info?["app"] as? String == "tv-local"
            DispatchQueue.main.async {
                guard let self = self else { return }
                if ready {
                    self.screen.load(URLRequest(url: self.home))
                    return
                }
                if data != nil {
                    self.label.stringValue = "本机端口 8767 已被占用，请关闭占用程序再重试。"
                    return
                }
                if !self.launching {
                    self.launching = true
                    do { try self.startService() }
                    catch { self.label.stringValue = "无法启动本机电视，请在项目中重新构建应用。"; return }
                }
                if attempt > 50 || self.process?.isRunning == false {
                    self.label.stringValue = "电视启动失败，请将应用保留在项目下的 outputs/television 中。"
                    return
                }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { self.connect(attempt + 1) }
            }
        }.resume()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        closeProvider()
        label.isHidden = true
        screen.isHidden = false
        window.makeFirstResponder(screen)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(navigationAction.request.url == home ? .allow : .cancel)
    }

    private func closeProvider() {
        guard let provider = provider else { return }
        provider.stop()
        self.provider = nil
        window.makeFirstResponder(screen)
    }

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.request.url == home else { return }
        // Web-only channels have an explicit link, separate from tuning. The
        // local page sends just the public channel ID, never an arbitrary URL.
        if let payload = message.body as? [String: String], let pid = payload["yangshipin"],
           pid.utf8.count == 9, pid.utf8.allSatisfy({ (48...57).contains($0) }),
           let url = URL(string: "https://www.yangshipin.cn/tv/home?pid=" + pid) {
            speech.cancel()
            closeProvider()
            let site = ProviderView(frame: screen.frame, url: url) { [weak self] destination in
                self?.closeProvider()
                self?.screen.callAsyncJavaScript("window.tvProviderClosed?.(destination)",
                    arguments: ["destination": destination], in: nil, in: .page, completionHandler: nil)
            }
            provider = site
            window.contentView?.addSubview(site)
            site.start()
            return
        }
        switch message.body as? String {
        case "closeProvider": closeProvider()
        case "fullscreen": window.toggleFullScreen(nil)
        case "folder":
            // The running TV owns the effective directory, including --media.
            var request = URLRequest(url: home.appendingPathComponent("api/folder"))
            request.httpMethod = "POST"
            request.httpBody = Data("{}".utf8)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            URLSession.shared.dataTask(with: request).resume()
        case "voice": speech.start()
        case "stopVoice": speech.stop()
        default: break
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) {
        closeProvider()
        speech.cancel()
        if let job = process, job.isRunning {
            job.terminate()
            job.waitUntilExit()
        }
    }
}

let app = NSApplication.shared
let television = Television()
app.setActivationPolicy(.regular)
app.delegate = television
app.run()
