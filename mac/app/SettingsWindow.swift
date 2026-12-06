import ApplicationServices
import ServiceManagement
import SwiftUI

final class SettingsWindow: NSWindow {
    static let height: CGFloat = 384
    let addresses = MacAddresses()

    init(refresh: @escaping () -> Void) {
        super.init(contentRect: NSRect(x: 0, y: 0, width: 460, height: SettingsWindow.height),
                   styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        title = "Settings"
        isReleasedWhenClosed = false
        contentViewController = NSHostingController(rootView: PermissionSettings(addresses: addresses, refresh: refresh))
        center()
        setFrameAutosaveName("BunnyHopSettings")
        // A saved frame keeps its position. The content decides the size.
        setContentSize(NSSize(width: 460, height: SettingsWindow.height))
        let close = standardWindowButton(.closeButton)
        close?.keyEquivalent = "w"
        close?.keyEquivalentModifierMask = .command
    }

    func present() {
        NSApp.activate(ignoringOtherApps: true)
        if isMiniaturized { deminiaturize(nil) }
        makeKeyAndOrderFront(nil)
    }
}

final class MacAddresses: ObservableObject {
    @Published var values: [String]?
}

private struct PermissionSettings: View {
    @ObservedObject var addresses: MacAddresses
    let refresh: () -> Void
    @State private var accessibilityAllowed = AXIsProcessTrusted()
    @State private var login = SMAppService.mainApp.status
    @State private var loginError: String?

    var body: some View {
        Form {
            Section("General") {
                Toggle(isOn: Binding(get: { login == .enabled || login == .requiresApproval }, set: openAtLogin)) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Open at login")
                        Text(loginNote)
                            .font(.callout)
                            .foregroundStyle(loginError == nil ? .secondary : Color.red)
                    }
                }
            }
            Section("Connection") {
                LabeledContent("Mac address") {
                    Text(addresses.values.map { $0.isEmpty ? "Unavailable" : $0.joined(separator: ", ") } ?? "Looking up…")
                        .monospacedDigit()
                        .textSelection(.enabled)
                }
            }
            Section("Permissions") {
                LabeledContent {
                    Button("Open Settings…") {
                        if !AXIsProcessTrusted() {
                            _ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
                        }
                        openPrivacy("Accessibility")
                    }
                    .accessibilityLabel("Open Accessibility in System Settings")
                } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 8) {
                            Text("Accessibility")
                            Text(accessibilityAllowed ? "Allowed" : "Off")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Text("Focus individual app windows.")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                }
                LabeledContent {
                    Button("Open Settings…") { openPrivacy("Automation") }
                        .accessibilityLabel("Open Automation in System Settings")
                } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Automation")
                        Text("Switch iTerm tabs and browser windows.")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
        .formStyle(.grouped)
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didBecomeKeyNotification)) { _ in
            accessibilityAllowed = AXIsProcessTrusted()
            login = SMAppService.mainApp.status
            refresh()
        }
        .onAppear(perform: refresh)
    }

    private var loginNote: String {
        if let loginError { return loginError }
        if login == .requiresApproval { return "Allow bunnyhop in Login Items in System Settings." }
        return "Start the companion when you log in to this Mac."
    }

    private func openAtLogin(_ on: Bool) {
        loginError = nil
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
        } catch {
            loginError = "Couldn’t change Open at login: " + error.localizedDescription
        }
        login = SMAppService.mainApp.status
        if login == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
    }

    private func openPrivacy(_ pane: String) {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_" + pane) {
            NSWorkspace.shared.open(url)
        }
    }
}
