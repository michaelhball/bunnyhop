import SwiftUI

struct ConnectionSettings: View {
    @ObservedObject var store: DeckStore
    let initialLink: String?
    var focusLink = false
    @FocusState private var pasting: Bool
    @Environment(\.dismiss) private var dismiss
    @State private var scanner = false
    @State private var raw = ""
    @State private var invite: PairingInvite?
    @State private var problem = ""
    @State private var pairing = false
    @State private var showPair = false
    @State private var confirmForget = false
    @State private var editingAddress = false
    @State private var opened = false

    var body: some View {
        NavigationView {
            Form {
                if let host = store.host {
                    Section("Connection") {
                        HStack {
                            Circle().fill(store.connected ? HopColor.green : .secondary).frame(width: 9, height: 9)
                            Text(store.connected ? "Connected" : "Mac unavailable")
                            Spacer(); Text(host).foregroundColor(.secondary)
                        }
                        if !store.connectionNotice.isEmpty { Text(store.connectionNotice).font(HopFont.text(.footnote)) }
                        HStack { Text("Security"); Spacer(); Text("Pinned TLS").foregroundColor(.secondary) }
                        Button("Reconnect") { store.retry() }
                        Button("Change Mac address") { editingAddress = true }
                        Button("Pair again") { showPair = true }
                        Button("Disconnect", role: .destructive) { confirmForget = true }
                    }
                }
                if !store.paired || showPair {
                    if let invite {
                        Section("Confirm Mac") {
                            Label(invite.host, systemImage: "desktopcomputer").font(HopFont.text(.headline, .semibold))
                            Text("Check that the code came from the bunny in your Mac’s menu bar.")
                            Button(pairing ? "Pairing…" : "Pair with this Mac") { establish(invite) }.disabled(pairing)
                            Button("Use a different code") { self.invite = nil; problem = "" }.disabled(pairing)
                        }
                    } else {
                        Section {
                            Button { scanner = true } label: { Label("Scan QR code", systemImage: "qrcode.viewfinder") }
                            SecureField("Paste pairing link", text: $raw).textInputAutocapitalization(.never)
                                .disableAutocorrection(true).focused($pasting).onSubmit { preview(raw) }
                            if !raw.isEmpty { Button("Review pairing link") { preview(raw) } }
                        } header: { Text("Pair Mac") } footer: {
                            Text("Open bunnyhop in the Mac menu bar and choose Pair phone… Keep both devices on the same local network.")
                        }
                    }
                }
                if !problem.isEmpty { Section { Text(problem).foregroundColor(.orange) } }
                Section {
                    Picker("Dictate button", selection: $store.holdToDictate) {
                        Text("Tap to start and finish").tag(false)
                        Text("Hold to dictate").tag(true)
                    }.accessibilityIdentifier("dictation-mode")
                    Toggle("Press Return after dictation", isOn: $store.sendDictation)
                        .accessibilityIdentifier("dictation-return")
                } header: { Text("Dictation") } footer: {
                    Text("Uses Superwhisper’s Send shortcut on your Mac.")
                }
                Section("About") {
                    HStack { Text("Version"); Spacer(); Text(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "").foregroundColor(.secondary) }
                }
            }
            .navigationTitle(store.paired ? "Settings" : "Pair Mac")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() }.disabled(pairing) } }
            .sheet(isPresented: $scanner) {
                PairQRScanner(onCode: { text in scanner = false; preview(text) }, onCancel: { scanner = false })
            }
            .sheet(isPresented: $editingAddress) {
                NameEditor(title: "Mac address", initial: store.host ?? "", prompt: "Address from bunnyhop on your Mac", keyboard: .URL) { address in
                    try await store.changeAddress(address)
                    editingAddress = false
                }
            }
            .alert("Disconnect this device?", isPresented: $confirmForget) {
                Button("Cancel", role: .cancel) {}
                Button("Disconnect", role: .destructive) {
                    do { try store.forget(); showPair = true }
                    catch { problem = error.localizedDescription }
                }
            } message: { Text("Your pages and buttons stay on this device for this Mac. To pair again, disconnect in the Mac menu bar and show a new pairing code.") }
            .onAppear {
                guard !opened else { return }
                opened = true
                if let initialLink, invite == nil { showPair = true; preview(initialLink) }
                else if focusLink { pasting = true }
            }
        }.navigationViewStyle(.stack).interactiveDismissDisabled(pairing)
    }
    private func preview(_ text: String) {
        pasting = false; raw = ""; problem = ""; invite = nil
        do { invite = try PairingInvite.parse(text.trimmingCharacters(in: .whitespacesAndNewlines)) }
        catch { problem = error.localizedDescription }
    }
    private func establish(_ invite: PairingInvite) {
        guard !pairing else { return }
        pairing = true; problem = ""
        Task {
            do { try await store.pair(invite); self.invite = nil; dismiss() }
            catch { problem = error.localizedDescription }
            pairing = false
        }
    }
}
