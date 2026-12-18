import AppKit
import WebKit

@MainActor
final class SpaceLive: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    private let page = "http://127.0.0.1:8116/live"
    private var window: NSWindow!
    private var web: WKWebView!
    private let status = NSTextField(labelWithString: "Starting Space Live…")
    private let server = Process()
    private let output = Pipe()
    private var pending = Data()
    private var initialURL: URL?
    private var started = false
    private var failed = false
    private var quitting = false
    private var stopping = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        let bar = NSMenu()
        let menu = NSMenu(title: "RUA Space Live")
        bar.addItem(NSMenuItem())
        bar.items[0].submenu = menu
        menu.addItem(withTitle: "Hide RUA Space Live", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        menu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        menu.addItem(withTitle: "Quit RUA Space Live", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        NSApp.mainMenu = bar

        let area = NSScreen.main?.visibleFrame.size ?? NSSize(width: 1516, height: 958)
        let rect = NSRect(x: 0, y: 0, width: min(area.width - 36, 1480), height: min(area.height - 58, 900))
        window = NSWindow(contentRect: rect, styleMask: [.titled, .closable, .resizable, .miniaturizable],
                          backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        window.title = "RUA Space Live · SO-101"
        window.appearance = NSAppearance(named: .darkAqua)
        window.contentMinSize = NSSize(width: 940, height: 660)
        let content = window.contentView!
        status.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(status)
        status.centerXAnchor.constraint(equalTo: content.centerXAnchor).isActive = true
        status.centerYAnchor.constraint(equalTo: content.centerYAnchor).isActive = true
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        web = WKWebView(frame: content.bounds, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.autoresizingMask = [.width, .height]
        web.isHidden = true
        content.addSubview(web)
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        startServer()
    }

    private func startServer() {
        let root = Bundle.main.bundleURL.deletingLastPathComponent()
        let command = root.appendingPathComponent("run.command")
        // Trigger the responsible app's Documents prompt before launching the child.
        guard let script = try? String(contentsOf: command, encoding: .utf8),
              script.contains("live-space"), FileManager.default.isExecutableFile(atPath: command.path) else {
            return fail("Keep this app next to run.command and allow access to the project folder in System Settings > Privacy & Security.")
        }
        guard !quitting, !failed else { return }
        status.stringValue = "Connecting to the SO-101 and wrist camera. Check for permission prompts…"
        server.executableURL = command
        server.currentDirectoryURL = root
        server.arguments = ["live-space", "--manual"]
        server.environment = ProcessInfo.processInfo.environment.merging(["PYTHONUNBUFFERED": "1"]) { _, new in new }
        server.standardInput = FileHandle.nullDevice
        server.standardError = FileHandle.nullDevice
        server.standardOutput = output
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let bytes = handle.availableData
            if bytes.isEmpty { handle.readabilityHandler = nil; return }
            DispatchQueue.main.async { [weak self] in self?.consume(bytes) }
        }
        server.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.fail(self.started
                    ? "The local session ended. Check the connection before reopening this app."
                    : "Startup failed. Check .env, the USB connection, camera UID, Python environment and port 8116. Run ./run.command live-space --manual in Terminal for details.")
            }
        }
        do { try server.run() }
        catch { return fail("Cannot launch run.command. Check folder access and executable permissions.") }
        DispatchQueue.main.asyncAfter(deadline: .now() + 120) { [weak self] in
            guard let self, !self.started else { return }
            self.fail("Connection timed out. Check USB and camera access before reopening the app.")
        }
    }

    // Only our child's stdout can supply a URL. A line may span multiple pipe reads.
    private func consume(_ bytes: Data) {
        guard !quitting, !failed, server.isRunning else { return }
        pending.append(bytes)
        let marker = "LIVE_URL ".utf8
        let prefix = (page + "#").utf8
        while let end = pending.firstIndex(of: 10) {
            var line = pending[..<end]
            pending.removeFirst(line.count + 1)
            if line.last == 13 { line = line.dropLast() }
            guard line.starts(with: marker) else { continue }
            let raw = line.dropFirst(marker.count)
            guard !started, raw.count == prefix.count + 32, raw.starts(with: prefix),
                  raw.suffix(32).allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
                  let address = URL(string: String(decoding: raw, as: UTF8.self)) else {
                return fail("The server returned a duplicate or invalid session address.")
            }
            started = true
            initialURL = address
            status.stringValue = "Opening controls…"
            web.load(URLRequest(url: address, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10))
        }
        if pending.count > 65536 { fail("Unexpected server output. Connection canceled.") }
    }

    // Consume a single top-level GET. No subsequent navigation, frames or new windows.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard server.isRunning, !quitting, !failed, let address = initialURL, action.targetFrame?.isMainFrame == true,
              action.request.httpMethod == "GET", action.request.url?.absoluteString == address.absoluteString
        else { return decisionHandler(.cancel) }
        initialURL = nil
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didReceiveServerRedirectForProvisionalNavigation navigation: WKNavigation!) {
        webView.stopLoading()
        fail("Blocked a redirect from the local server.")
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        guard server.isRunning, !quitting, !failed, response.isForMainFrame, let http = response.response as? HTTPURLResponse,
              http.statusCode == 200, http.mimeType == "text/html",
              http.url?.absoluteString.components(separatedBy: "#").first == page
        else {
            decisionHandler(.cancel)
            fail("The local server returned an unexpected page.")
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(.deny)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard !quitting, !failed, server.isRunning else { return }
        status.isHidden = true
        webView.isHidden = false
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(webView)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        fail("Cannot reach the local server. Check the service and reopen the app.")
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        fail("The controls failed to load. Reopen the app.")
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        fail("The control page stopped. Reopen the app.")
    }

    // WebKit errors may contain the session URL. Never print or display them.
    private func fail(_ message: String) {
        guard !failed, !quitting else { return }
        failed = true
        stopServer()
        let alert = NSAlert()
        alert.messageText = "RUA Space Live"
        alert.informativeText = message
        alert.addButton(withTitle: "Quit")
        alert.runModal()
        NSApp.terminate(nil)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    private func stopServer() {
        guard !stopping, server.isRunning else { return }
        stopping = true
        server.terminationHandler = nil
        server.terminate()
        DispatchQueue.global().asyncAfter(deadline: .now() + 8) { [server] in
            if server.isRunning { kill(server.processIdentifier, SIGKILL) }
        }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        quitting = true
        stopServer()
        guard server.isRunning else { return .terminateNow }
        DispatchQueue.global().async { [server] in
            server.waitUntilExit()
            DispatchQueue.main.async { NSApp.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }
}

@main
struct RUASpaceLive {
    @MainActor static func main() {
        let app = NSApplication.shared
        let launcher = SpaceLive()
        app.setActivationPolicy(.regular)
        app.delegate = launcher
        withExtendedLifetime(launcher) { app.run() }
    }
}
