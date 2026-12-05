import SwiftUI

struct FirstHopIntro: View {
    @ObservedObject var store: DeckStore
    let scan: () -> Void
    let paste: () -> Void

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if store.paired {
                    FirstButtonForm(store: store)
                } else {
                    Text("Pair your Mac").font(HopFont.text(.title2, .bold)).accessibilityAddTraits(.isHeader)
                    Text("Tap a button to bring an app or window forward on your Mac.")
                        .foregroundColor(HopColor.muted)
                    Label("Open bunnyhop on your Mac. Click the bunny in the menu bar and choose Pair phone…", systemImage: "desktopcomputer")
                        .padding(14).frame(maxWidth: .infinity, alignment: .leading)
                        .background(HopColor.card, in: RoundedRectangle(cornerRadius: 12))
                    Text("Keep both devices on the same local network.").font(HopFont.text(.subheadline)).foregroundColor(HopColor.muted)
                    Button(action: scan) { Label("Scan Mac QR code", systemImage: "qrcode.viewfinder") }
                        .buttonStyle(FirstHopButton())
                    Button("Paste pairing link", action: paste).frame(minHeight: 44)
                    DisclosureGroup("I need the Mac app") {
                        Text("Open bunnyhop from Applications on your Mac. If you need a copy, ask the person who invited you to test for the Mac app.")
                            .font(HopFont.text(.subheadline)).foregroundColor(HopColor.muted).padding(.vertical, 6)
                    }
                }
                Button("Set up later") { store.editFirstHop { $0.paused = true } }.frame(minHeight: 44)
            }
            .padding(.top, 12).frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

private struct FirstHopButton: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(HopFont.text(.headline, .semibold)).frame(maxWidth: .infinity, minHeight: 48)
            .foregroundColor(HopColor.cream).background(HopColor.wine, in: RoundedRectangle(cornerRadius: 12))
            .opacity(enabled ? (configuration.isPressed ? 0.8 : 1) : 0.45)
    }
}

private struct FirstButtonForm: View {
    @ObservedObject var store: DeckStore
    @State private var apps: [MacEntry] = []
    @State private var loading = false
    @State private var problem = ""
    @State private var refresh = 0
    @FocusState private var typing: Bool
    private var selected: MacEntry? { apps.first { $0.id == store.layout.firstHop?.appID } }
    private var shortlist: [MacEntry] {
        var choices = Array(apps.prefix(3))
        if let selected, !choices.contains(selected), !choices.isEmpty { choices[choices.count - 1] = selected }
        return choices
    }
    private var pageName: Binding<String> {
        Binding(get: { store.layout.firstHop?.pageName ?? "" }, set: { name in store.editFirstHop { $0.pageName = name } })
    }
    private func pick(_ app: MacEntry) { store.editFirstHop { $0.appID = app.id } }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Make your first button").font(HopFont.text(.title2, .bold)).accessibilityAddTraits(.isHeader)
            Text("Choose an app that’s open on your Mac.").foregroundColor(HopColor.muted)
            if !store.connected { Text("Waiting for your Mac…").foregroundColor(HopColor.muted) }
            else if loading { ProgressView("Loading open apps…") }
            else if !problem.isEmpty { Text(problem).foregroundColor(.orange) }
            else if apps.isEmpty { Text("Open an app on your Mac, then refresh.").foregroundColor(HopColor.muted) }
            ForEach(shortlist) { app in
                Button { pick(app) } label: {
                    HStack {
                        MacAppIcon(store: store, app: app.id)
                        Text(app.name).foregroundColor(.primary)
                        Spacer()
                        if selected?.id == app.id { Image(systemName: "checkmark").foregroundColor(HopColor.cream) }
                    }.padding(.horizontal, 12).frame(minHeight: 48)
                    .background(selected?.id == app.id ? HopColor.wine : HopColor.card, in: RoundedRectangle(cornerRadius: 10))
                }
                .buttonStyle(.plain).accessibilityLabel(app.name)
                .accessibilityAddTraits(selected?.id == app.id ? .isSelected : [])
            }
            HStack {
                if apps.count > 3 {
                    Menu("More apps…") { ForEach(apps) { app in Button(app.name) { pick(app) } } }
                    Spacer()
                }
                Button { refresh += 1 } label: { Label("Refresh open apps", systemImage: "arrow.clockwise") }
                    .disabled(!store.connected || loading)
            }.frame(minHeight: 44)
            Text("Page name").font(HopFont.text(.subheadline, .bold))
            TextField("Page name", text: pageName).textFieldStyle(.roundedBorder)
                .focused($typing).submitLabel(.done).onSubmit { typing = false }
            Text("Pages group your buttons. Swipe between them.").font(HopFont.text(.footnote)).foregroundColor(HopColor.muted)
            Button("Create page and button") {
                if let selected { typing = false; store.createFirstButton(selected) }
            }
            .buttonStyle(FirstHopButton())
            .disabled(!store.connected || loading || selected == nil || pageName.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        .task(id: "\(store.connectionID)-\(store.connected)-\(refresh)") {
            apps = []; problem = ""; loading = store.connected
            guard store.connected else { return }
            do {
                let result = try await store.openApps()
                guard !Task.isCancelled else { return }
                apps = result
                if selected == nil { store.editFirstHop { $0.appID = nil } }
            } catch {
                guard !Task.isCancelled else { return }
                problem = error.localizedDescription
            }
            loading = false
        }
    }
}
