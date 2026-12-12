import Cocoa
import WebKit

final class OttoApp: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var engineStarted = false
    var attempts = 0
    let homeURL = URL(string: "http://localhost:8765/")!

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        makeMenu()
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.userContentController.addUserScript(WKUserScript(source: "document.documentElement.classList.add('native-mac');", injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = false
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1220, height: 820), styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
        window.title = "Otto"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.backgroundColor = NSColor.windowBackgroundColor
        window.minSize = NSSize(width: 880, height: 600)
        window.isReleasedWhenClosed = false
        window.contentView = web
        window.center()
        window.setFrameAutosaveName("OttoDesktopWindow")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        web.loadHTMLString("""
        <html><head><meta name="color-scheme" content="light dark"><style>body{font:15px -apple-system,sans-serif;display:grid;place-content:center;text-align:center;height:100vh;margin:0;background:light-dark(#faf9f7,#1c1d1f);color:light-dark(#262725,#eee)}.o{width:42px;height:42px;border:5px solid currentColor;border-right-color:transparent;border-radius:50%;margin:0 auto 24px}p{opacity:.55;font-size:13px}</style></head><body><div class="o"></div><h2>Opening Otto</h2><p>Connecting to your Mac…</p></body></html>
        """, baseURL: nil)
        applyEngineUpdate()
        connectEngine()
    }

    func item(_ title: String, _ action: Selector?, _ key: String = "") -> NSMenuItem {
        let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
        i.target = self
        return i
    }
    func makeMenu() {
        let bar = NSMenu()
        let appItem = NSMenuItem(); bar.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(item("About Otto", #selector(about)))
        appMenu.addItem(.separator())
        appMenu.addItem(item("Settings…", #selector(settings), ","))
        appMenu.addItem(.separator())
        let hide = NSMenuItem(title: "Hide Otto", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"); appMenu.addItem(hide)
        appMenu.addItem(.separator())
        appMenu.addItem(NSMenuItem(title: "Quit Otto", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        let fileItem = NSMenuItem(); bar.addItem(fileItem)
        let file = NSMenu(title: "File"); fileItem.submenu = file
        file.addItem(item("New Chat", #selector(newChat), "n"))
        file.addItem(NSMenuItem(title: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))
        let editItem = NSMenuItem(); bar.addItem(editItem)
        let edit = NSMenu(title: "Edit"); editItem.submenu = edit
        for (title, sel, key) in [("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
            edit.addItem(NSMenuItem(title: title, action: Selector(sel), keyEquivalent: key))
        }
        let viewItem = NSMenuItem(); bar.addItem(viewItem)
        let view = NSMenu(title: "View"); viewItem.submenu = view
        view.addItem(item("Search Chats", #selector(search), "f"))
        view.addItem(item("Toggle Sidebar", #selector(sidebar), "b"))
        view.addItem(item("Reload Otto", #selector(reload), "r"))
        view.addItem(.separator())
        view.addItem(NSMenuItem(title: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: ""))
        let helpItem = NSMenuItem(); bar.addItem(helpItem)
        let help = NSMenu(title: "Help"); helpItem.submenu = help
        help.addItem(item("914 Labs", #selector(openLabs)))
        NSApp.mainMenu = bar
    }
    @objc func about() {
        let text = NSMutableAttributedString(string: "Developed by 914 Labs\n914labs.dev", attributes: [.font: NSFont.systemFont(ofSize: 13)])
        text.addAttribute(.link, value: "https://914labs.dev/", range: NSRange(location: 0, length: text.length))
        NSApp.orderFrontStandardAboutPanel(options: [.applicationName: "Otto", .applicationVersion: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "", .version: Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "", .credits: text])
    }
    @objc func openLabs() { NSWorkspace.shared.open(URL(string: "https://914labs.dev/")!) }
    func js(_ script: String) { web.evaluateJavaScript(script, completionHandler: nil) }
    @objc func newChat() { showWindow(); js("document.getElementById('newTask')?.click()") }
    @objc func settings() { showWindow(); js("window.ottoDesktopSettings?.()") }
    @objc func search() { js("if(document.getElementById('searchRow')?.hidden)document.getElementById('searchToggle')?.click();document.getElementById('histSearch')?.focus()") }
    @objc func sidebar() { js("document.getElementById('sideToggle')?.click()") }
    @objc func reload() { web.load(URLRequest(url: homeURL)) }
    func showWindow() { window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true) }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool { showWindow(); return true }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applyEngineUpdate() {
        let python = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Otto/venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath: python.path),
              let updater = Bundle.main.url(forResource: "update_engine", withExtension: "py", subdirectory: "Otto-Mac") else { return }
        let p = Process(); p.executableURL = python; p.arguments = [updater.path]
        let errors = Pipe(); let output = Pipe(); p.standardError = errors; p.standardOutput = output
        do {
            try p.run()
            let result = output.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            if p.terminationStatus == 0,
               let info = try? JSONSerialization.jsonObject(with: result) as? [String: Any],
               info["restart_required"] as? Bool == true {
                let restart = Process(); restart.executableURL = URL(fileURLWithPath: "/bin/launchctl")
                restart.arguments = ["kickstart", "-k", "gui/\(getuid())/com.matthew.otto"]
                restart.standardOutput = FileHandle.nullDevice; restart.standardError = FileHandle.nullDevice
                try restart.run(); restart.waitUntilExit()
            }
            if p.terminationStatus != 0 {
                let alert = NSAlert(); alert.messageText = "Otto kept your existing engine"
                alert.informativeText = "The bundled code update could not be applied safely. Your account, settings and chats have been preserved. See the update instructions before trying again."
                alert.addButton(withTitle: "Continue"); alert.runModal()
            }
        } catch { }
    }
    func startEngine() {
        let p = Process()
        let installed = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Otto/server.py")
        if !FileManager.default.fileExists(atPath: installed.path), let installer = Bundle.main.url(forResource: "install", withExtension: "sh", subdirectory: "Otto-Mac") {
            p.executableURL = URL(fileURLWithPath: "/bin/bash")
            p.arguments = [installer.path]
            var environment = ProcessInfo.processInfo.environment
            environment["PATH"] = "/opt/homebrew/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            p.environment = environment
        } else {
            p.executableURL = URL(fileURLWithPath: "/bin/launchctl")
            p.arguments = ["kickstart", "gui/\(getuid())/com.matthew.otto"]
        }
        p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
        try? p.run()
    }
    func connectEngine() {
        var request = URLRequest(url: homeURL); request.timeoutInterval = 2
        URLSession.shared.dataTask(with: request) { [weak self] _, response, _ in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if let status = (response as? HTTPURLResponse)?.statusCode, status < 500 {
                    self.web.load(URLRequest(url: self.homeURL)); return
                }
                if !self.engineStarted { self.engineStarted = true; self.startEngine() }
                self.attempts += 1
                if self.attempts < 30 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { self.connectEngine() }
                } else {
                    let a = NSAlert(); a.messageText = "Otto couldn’t start its engine"
                    a.informativeText = "Your account and chats are still in your Otto folder. Try connecting again."
                    a.addButton(withTitle: "Try Again"); a.addButton(withTitle: "Close")
                    if a.runModal() == .alertFirstButtonReturn { self.attempts = 0; self.engineStarted = false; self.connectEngine() }
                }
            }
        }.resume()
    }
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if url.scheme == "about" || (["localhost", "127.0.0.1"].contains(url.host ?? "") && url.port == 8765 && url.scheme == "http") {
            decisionHandler(.allow)
        } else {
            if ["https", "http"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
            decisionHandler(.cancel)
        }
    }
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = "Otto"; a.informativeText = message; a.addButton(withTitle: "OK")
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = "Otto"; a.informativeText = message
        a.addButton(withTitle: "Continue"); a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window) { response in completionHandler(response == .alertFirstButtonReturn) }
    }
    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert(); a.messageText = prompt; a.addButton(withTitle: "Save"); a.addButton(withTitle: "Cancel")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24)); field.stringValue = defaultText ?? ""
        a.accessoryView = field; a.window.initialFirstResponder = field
        a.beginSheetModal(for: window) { response in completionHandler(response == .alertFirstButtonReturn ? field.stringValue : nil) }
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel(); panel.allowsMultipleSelection = parameters.allowsMultipleSelection; panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { response in completionHandler(response == .OK ? panel.urls : nil) }
    }
}

let app = NSApplication.shared
let delegate = OttoApp()
app.delegate = delegate
app.run()
