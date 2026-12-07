import AppKit
import CoreImage

private struct PairedDevice: Equatable {
    let id: String
    let name: String
    let connected: Bool
}

final class Companion: NSObject, NSApplicationDelegate, NSWindowDelegate, NSMenuDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let menu = NSMenu()
    private let state = NSMenuItem(title: "Starting…", action: nil, keyEquivalent: "")
    private let pairItem = NSMenuItem(title: "Pair a device…", action: #selector(Companion.pair), keyEquivalent: "")
    private let disconnectItem = NSMenuItem(title: "Disconnect", action: nil, keyEquivalent: "")
    private var deviceItems = [NSMenuItem]()
    private var devices = [PairedDevice]()
    private let logItem = NSMenuItem(title: "Open Log…", action: #selector(Companion.openLog), keyEquivalent: "")
    private let log = CompanionLog()
    private var input = Pipe()
    private var output = Pipe()
    private var errors = Pipe()
    private var bridge: Process?
    private var bridgeStarted = Date.distantPast
    private var restartDelay: TimeInterval = 1
    private var restartTimer: Timer?
    private var terminating = false
    private var buffer = Data()
    private var panel: NSWindow?
    private var settingsWindow: SettingsWindow?
    private var service: NetService?
    private var expiry: Timer?
    private var menuStatusTimer: Timer?
    private var displayedLink: String?
    private var networkLinks = [String]()
    private weak var pairingImage: NSImageView?
    private var needsInitialPairingCheck = true
    private var pairingRequested = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        let mark = NSImage(named: "BunnyHopMenuTemplate")
        mark?.isTemplate = true
        mark?.size = NSSize(width: 18, height: 18)
        item.button?.image = mark
        item.button?.setAccessibilityLabel("bunnyhop")
        item.button?.toolTip = "bunnyhop"
        menu.delegate = self
        menu.addItem(state)
        menu.addItem(.separator())
        pairItem.target = self
        menu.addItem(pairItem)
        menu.addItem(disconnectItem)
        updateConnection()
        entry("Settings…", #selector(settings), key: ",")
        // The log is offered once the bridge has stopped, when there is something to read in it.
        logItem.target = self
        logItem.isHidden = true
        menu.addItem(logItem)
        menu.addItem(.separator())
        menu.addItem(withTitle: "Version " + version, action: nil, keyEquivalent: "")
        entry("Quit bunnyhop", #selector(quit))
        item.menu = menu
        startBridge()
        // The bridge reads what is in front at once when another app comes to the front, instead of at its next check.
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(appSwitched),
                                                          name: NSWorkspace.didActivateApplicationNotification, object: nil)
    }

    @objc private func appSwitched(_ notification: Notification) { send("switched") }

    private var version: String { Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "" }

    /// Start the Python bridge, which serves the phones. Its error output goes to the log.
    private func startBridge() {
        let resources = Bundle.main.resourceURL!
        let process = Process()
        input = Pipe(); output = Pipe(); errors = Pipe(); buffer = Data()
        process.executableURL = resources.appendingPathComponent("runtime/bin/python3")
        process.arguments = ["-E", "-s", "-B", "-u", resources.appendingPathComponent("bridge/companion.py").path]
        process.environment = ["HOME": NSHomeDirectory(), "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                               "LANG": "en_US.UTF-8"]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = errors
        output.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let bytes = handle.availableData
            if bytes.isEmpty { handle.readabilityHandler = nil; return }
            DispatchQueue.main.async { self?.receive(bytes) }
        }
        let log = self.log
        errors.fileHandleForReading.readabilityHandler = { handle in
            let bytes = handle.availableData
            if bytes.isEmpty { handle.readabilityHandler = nil; return }
            log.write(bytes)
        }
        process.terminationHandler = { [weak self] stopped in
            DispatchQueue.main.async { self?.bridgeStopped(stopped) }
        }
        do {
            try process.run()
            bridge = process
            bridgeStarted = Date()
            log.note("Bridge started in companion " + version)
        } catch {
            log.note("Bridge could not start: " + error.localizedDescription)
            state.title = "Bridge could not start · restarting…"
            state.isHidden = false
            logItem.isHidden = false
            scheduleRestart()
        }
    }

    private func bridgeStopped(_ process: Process) {
        guard process === bridge, !terminating else { return }
        let how = process.terminationReason == .uncaughtSignal ? "signal" : "exit status"
        log.note("Bridge stopped with \(how) \(process.terminationStatus)")
        service?.stop()
        service = nil
        panel?.close()
        pairingRequested = false
        showDevices([])
        pairItem.action = nil
        logItem.isHidden = false
        state.title = "Bridge stopped · restarting…"
        // A bridge that ran for a minute restarts at once. One that keeps stopping waits longer each time, up to a minute.
        if Date().timeIntervalSince(bridgeStarted) > 60 { restartDelay = 1 }
        scheduleRestart()
    }

    private func scheduleRestart() {
        let delay = restartDelay
        restartDelay = min(restartDelay * 2, 60)
        restartTimer?.invalidate()
        restartTimer = Timer.scheduledTimer(withTimeInterval: delay, repeats: false) { [weak self] _ in
            guard let self, !self.terminating else { return }
            self.pairItem.action = #selector(Companion.pair)
            self.startBridge()
        }
    }

    @objc func openLog() { NSWorkspace.shared.open(log.url) }

    private func entry(_ title: String, _ action: Selector, key: String = "") {
        let entry = menu.addItem(withTitle: title, action: action, keyEquivalent: key)
        entry.target = self
    }
    func menuWillOpen(_ menu: NSMenu) {
        send("status")
        menuStatusTimer?.invalidate()
        let timer = Timer(timeInterval: 2, repeats: true) { [weak self] _ in self?.send("status") }
        RunLoop.main.add(timer, forMode: .common)
        menuStatusTimer = timer
    }
    func menuDidClose(_ menu: NSMenu) { menuStatusTimer?.invalidate(); menuStatusTimer = nil }
    private func send(_ line: String) {
        guard let bridge, bridge.isRunning else { return }
        try? input.fileHandleForWriting.write(contentsOf: Data((line + "\n").utf8))
    }
    private func receive(_ data: Data) {
        buffer.append(data)
        while let end = buffer.firstIndex(of: 10) {
            let line = Data(buffer[..<end])
            buffer.removeSubrange(...end)
            guard let json = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else { continue }
            if let name = json["service"] as? String, let port = json["port"] as? Int32 {
                service = NetService(domain: "local.", type: "_bunny-hop._tcp.", name: name, port: port)
            }
            if let addresses = json["addresses"] as? [String] {
                settingsWindow?.addresses.values = addresses
            }
            if let list = json["devices"] as? [[String: Any]] {
                let paired = list.compactMap { entry -> PairedDevice? in
                    guard let id = entry["id"] as? String, let name = entry["name"] as? String else { return nil }
                    return PairedDevice(id: id, name: name, connected: entry["connected"] as? Bool == true)
                }
                if devices.isEmpty && !paired.isEmpty { service?.publish() }
                if !devices.isEmpty && paired.isEmpty { service?.stop() }
                showDevices(paired)
                if needsInitialPairingCheck {
                    needsInitialPairingCheck = false
                    if paired.isEmpty { pair() }
                }
            }
            if json["paired"] as? Bool == true { panel?.close() }
            if let error = json["error"] as? String {
                let wasPairing = pairingRequested
                pairingRequested = false
                state.title = error
                state.image = nil
                state.isHidden = false
                if wasPairing {
                    let alert = NSAlert()
                    alert.messageText = "Pair a device"
                    alert.informativeText = error
                    NSApp.activate(ignoringOtherApps: true)
                    alert.runModal()
                }
            }
            if let networks = json["networks"] as? [[String: String]] {
                pairingRequested = false
                showPairing(networks)
            }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        guard !needsInitialPairingCheck else { return true }
        if let settingsWindow, settingsWindow.isVisible || settingsWindow.isMiniaturized {
            settingsWindow.present()
            return true
        }
        if devices.isEmpty { pair() } else { item.button?.performClick(nil) }
        return true
    }

    private func showDevices(_ paired: [PairedDevice]) {
        state.title = "Ready to pair"
        state.image = nil
        state.isHidden = !paired.isEmpty
        guard paired != devices else { return }
        devices = paired
        deviceItems.forEach(menu.removeItem)
        deviceItems = paired.map { device in
            let row = NSMenuItem(title: device.name + (device.connected ? " · Connected" : " · Offline"), action: nil, keyEquivalent: "")
            row.image = NSImage(named: device.connected ? NSImage.statusAvailableName : NSImage.statusNoneName)
            return row
        }
        for (offset, row) in deviceItems.enumerated() { menu.insertItem(row, at: menu.index(of: state) + 1 + offset) }
        updateConnection()
    }

    private func updateConnection() {
        let choices = NSMenu()
        for device in devices {
            let choice = NSMenuItem(title: device.name + "…", action: #selector(disconnect(_:)), keyEquivalent: "")
            choice.target = self
            choice.representedObject = device.id
            choices.addItem(choice)
        }
        disconnectItem.submenu = choices
        disconnectItem.isHidden = devices.isEmpty
    }

    @objc func pair() {
        if let panel {
            NSApp.activate(ignoringOtherApps: true)
            panel.makeKeyAndOrderFront(nil)
            return
        }
        guard bridge?.isRunning == true, !pairingRequested else { return }
        pairingRequested = true
        send("pair")
    }
    private func showPairing(_ networks: [[String: String]]) {
        let image = NSImageView()
        pairingImage = image
        image.imageScaling = .scaleProportionallyUpOrDown
        image.wantsLayer = true
        image.layer?.backgroundColor = NSColor.white.cgColor
        let title = NSTextField(labelWithString: "Pair a device")
        title.font = .systemFont(ofSize: 24, weight: .semibold)
        let hint = NSTextField(wrappingLabelWithString: "Connect your phone or iPad to the same local network and tap Scan Mac QR code in bunnyhop. This code works once and expires in 3 minutes.")
        hint.preferredMaxLayoutWidth = 300
        let copy = NSButton(title: "Copy pairing link", target: self, action: #selector(copyLink))
        networkLinks = networks.compactMap { $0["link"] }
        guard networkLinks.count == networks.count, let first = networkLinks.first, displayQR(first) else {
            state.title = "Could not render QR code. Try pairing again."
            return
        }
        var views: [NSView] = [title]
        if networks.count > 1 {
            let picker = NSPopUpButton()
            picker.setAccessibilityLabel("Local network")
            for entry in networks {
                picker.addItem(withTitle: "\(entry["interface"] ?? "") · \(entry["host"] ?? "")")
            }
            picker.target = self
            picker.action = #selector(changeNetwork(_:))
            views.append(picker)
        }
        views.append(contentsOf: [image, hint, copy])
        let stack = NSStackView(views: views)
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 16
        stack.edgeInsets = NSEdgeInsets(top: 22, left: 22, bottom: 22, right: 22)
        image.widthAnchor.constraint(equalToConstant: 272).isActive = true
        image.heightAnchor.constraint(equalToConstant: 272).isActive = true
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 364, height: networks.count > 1 ? 535 : 490),
                              styleMask: [.titled, .closable], backing: .buffered, defer: false)
        window.title = "bunnyhop"
        window.contentView = stack
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.center()
        panel = window
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        expiry?.invalidate()
        expiry = Timer.scheduledTimer(withTimeInterval: 180, repeats: false) { [weak window] _ in window?.close() }
    }
    private func displayQR(_ link: String) -> Bool {
        guard let bitmap = PairingQR.image(for: link), let pairingImage else { return false }
        pairingImage.image = NSImage(cgImage: bitmap, size: NSSize(width: bitmap.width, height: bitmap.height))
        displayedLink = link
        return true
    }
    @objc func changeNetwork(_ sender: NSPopUpButton) {
        let index = sender.indexOfSelectedItem
        guard networkLinks.indices.contains(index) else { return }
        if !displayQR(networkLinks[index]) { panel?.close(); state.title = "Try pairing again." }
    }
    @objc func copyLink() {
        guard let link = displayedLink else { return }
        let board = NSPasteboard.general
        board.clearContents()
        board.setString(link, forType: .string)
        board.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
    }
    func windowWillClose(_ notification: Notification) {
        expiry?.invalidate()
        displayedLink = nil
        networkLinks.removeAll()
        panel = nil
        send("cancel")
    }
    @objc func settings() {
        let window = settingsWindow ?? SettingsWindow { [weak self] in self?.send("addresses") }
        settingsWindow = window
        window.present()
    }
    @objc func disconnect(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String, let device = devices.first(where: { $0.id == id }) else { return }
        let alert = NSAlert()
        alert.messageText = "Disconnect " + device.name + "?"
        alert.informativeText = "Scan a new QR code on that device to reconnect. Its buttons stay on the device. Other paired devices stay connected."
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Disconnect")
        if alert.runModal() == .alertSecondButtonReturn { send("revoke " + id) }
    }
    @objc func quit() { NSApp.terminate(nil) }
    func applicationWillTerminate(_ notification: Notification) {
        terminating = true
        restartTimer?.invalidate()
        log.note("Companion quit")
        service?.stop()
        output.fileHandleForReading.readabilityHandler = nil
        try? input.fileHandleForWriting.close()
    }
}
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let companion = Companion()
app.delegate = companion
app.run()
