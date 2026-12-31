import AppKit
import WebKit

/// A user-opened first-party page. It has its own WebKit session, no access
/// to the TV bridge or speech input, and no injected code or media extraction.
final class ProviderView: NSView, WKNavigationDelegate, WKUIDelegate {
    private let site: WKWebView
    private let address: URL
    private let leave: (String) -> Void
    private let caption = NSTextField(labelWithString: "正在打开央视频…")
    private let browser = NSButton(title: "在浏览器打开 ↗", target: nil, action: nil)
    private let back = NSButton(title: "‹  返回电视", target: nil, action: nil)
    private let channels = NSButton(title: "选台", target: nil, action: nil)
    private let assistant = NSButton(title: "电视助手", target: nil, action: nil)

    init(frame: NSRect, url: URL, leave: @escaping (String) -> Void) {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        site = WKWebView(frame: .zero, configuration: config)
        address = url
        self.leave = leave
        super.init(frame: frame)
        autoresizingMask = [.width, .height]
        wantsLayer = true
        let background = NSColor(calibratedRed: 0.039, green: 0.062, blue: 0.088, alpha: 1)
        layer?.backgroundColor = background.cgColor
        site.underPageBackgroundColor = background
        site.navigationDelegate = self
        site.uiDelegate = self
        addSubview(site)
        caption.alignment = .center
        caption.textColor = NSColor.secondaryLabelColor
        caption.font = .systemFont(ofSize: 13, weight: .medium)
        addSubview(caption)
        for button in [back, channels, assistant, browser] {
            button.bezelStyle = .rounded
            button.controlSize = .large
            button.target = self
            addSubview(button)
        }
        back.action = #selector(goBack)
        back.keyEquivalent = "\u{1b}"
        channels.action = #selector(chooseChannel)
        assistant.action = #selector(askTV)
        channels.toolTip = "关闭官网，返回选台列表"
        assistant.toolTip = "关闭官网，在本机电视上输入指令"
        browser.action = #selector(openInBrowser)
    }

    required init?(coder: NSCoder) { fatalError("ProviderView is created in code") }

    override func layout() {
        super.layout()
        let w = bounds.width, h = bounds.height
        back.frame = NSRect(x: 14, y: h-44, width: 115, height: 35)
        browser.frame = NSRect(x: w-171, y: h-44, width: 155, height: 35)
        channels.frame = NSRect(x: 132, y: h-44, width: 80, height: 35)
        assistant.frame = NSRect(x: 215, y: h-44, width: 100, height: 35)
        let offset = max(322, (w-318)/2)
        caption.frame = NSRect(x: offset, y: h-35, width: min(318, w-offset-176), height: 19)
        site.frame = NSRect(x: 0, y: 0, width: w, height: max(0,h-52))
        let zoom = min(1.15, max(0.6, w/1380), max(0.6, (h-52)/775))
        if abs(site.pageZoom-zoom) > 0.01 { site.pageZoom = zoom }
    }

    func start() {
        window?.makeFirstResponder(site)
        site.load(URLRequest(url: address))
    }

    func stop() {
        site.stopLoading()
        site.pauseAllMediaPlayback(completionHandler: nil)
        site.navigationDelegate = nil
        site.uiDelegate = nil
        removeFromSuperview()
    }

    @objc private func goBack() { leave("back") }
    @objc private func chooseChannel() { leave("channels") }
    @objc private func askTV() { leave("assistant") }

    @objc private func openInBrowser() {
        if NSWorkspace.shared.open(address) { leave("back") }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.targetFrame?.isMainFrame == false {
            decisionHandler(.allow)
            return
        }
        let url = action.request.url
        let allowed = url?.scheme == "https" && url?.host == address.host
        if !allowed { caption.stringValue = "如需访问其他网站，请在浏览器中打开" }
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        caption.stringValue = "央视频官网　·　www.yangshipin.cn"
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled {
            caption.stringValue = "官网加载失败，请稍后重试或在浏览器打开"
        }
    }

    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(.deny)
    }
}
