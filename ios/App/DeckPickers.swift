import SwiftUI

// Keep path components from the Mac inside their original route segment.
func safeID(_ id: String) -> Bool {
    !id.isEmpty && id != "." && id != ".." && id.utf8.count <= 255 &&
        id.utf8.allSatisfy { (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || [45,46,95].contains($0) }
}

extension DeckStore {
    func openApps() async throws -> [MacEntry] {
        var seen = Set<String>()
        return try await entries("/apps")
            .filter { $0.running != false && safeID($0.id) && !$0.name.isEmpty && seen.insert($0.id).inserted }
            .sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
    }
}

private struct RowGroup<Row: Identifiable>: Identifiable {
    let id: String
    var rows: [Row]
}

private struct RemoteList<Row: Identifiable, Content: View, Extra: View>: View {
    let title: String
    let empty: String
    var filter: ([Row]) -> [Row] = { $0 }
    /// A heading for each row. Rows with the same heading are listed under it, in the order they arrive.
    var section: ((Row) -> String?)? = nil
    let load: () async throws -> [Row]
    @ViewBuilder let item: (Row) -> Content
    @ViewBuilder let extra: () -> Extra
    @State private var rows: [Row] = []
    @State private var problem = ""
    @State private var loading = true
    @State private var refreshID = 0
    @State private var generation = 0
    var body: some View {
        List {
            if loading && rows.isEmpty { ProgressView("Loading…") }
            if !problem.isEmpty { Text(problem).foregroundColor(.orange) }
            if !loading && filter(rows).isEmpty && problem.isEmpty { Text(empty).foregroundColor(.secondary) }
            if let groups = groups(filter(rows)) {
                ForEach(groups) { group in
                    Section(header: Text(group.id)) { ForEach(group.rows) { row in item(row) } }
                }
            } else {
                ForEach(filter(rows)) { row in item(row) }
            }
            extra()
        }
        .navigationTitle(title).navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .primaryAction) {
            Button { refreshID += 1 } label: { Image(systemName: "arrow.clockwise") }.accessibilityLabel("Refresh")
        } }
        .task(id: refreshID) { await reload() }
        .refreshable { await reload() }
    }
    private func groups(_ rows: [Row]) -> [RowGroup<Row>]? {
        guard let section, rows.contains(where: { section($0) != nil }) else { return nil }
        var groups: [RowGroup<Row>] = []
        for row in rows {
            let heading = section(row) ?? ""
            if let index = groups.firstIndex(where: { $0.id == heading }) { groups[index].rows.append(row) }
            else { groups.append(RowGroup(id: heading, rows: [row])) }
        }
        return groups
    }
    @MainActor private func reload() async {
        generation += 1; let id = generation
        loading = true; problem = ""
        do {
            let result = try await load()
            guard !Task.isCancelled, generation == id else { return }
            rows = result
        } catch {
            guard !Task.isCancelled, generation == id else { return }
            rows = []; problem = error.localizedDescription
        }
        loading = false
    }
}

struct SourcePicker: View {
    @ObservedObject var store: DeckStore
    let current: TmuxSource
    var acceptSole = false
    let choose: (TmuxSource) -> Void
    @State private var marked: String?
    var body: some View {
        RemoteList(title: "Choose tmux session", empty: "Attach a tmux session in iTerm, then refresh.", load: {
            let tabs = try await store.entries("/tabs", key: "tabs").filter { $0.tmux == true && UUID(uuidString: $0.id) != nil }
            let same = tabs.filter { current.session != nil && $0.sessionKey == current.session }
            let exact = tabs.first { $0.id == current.tab && (current.session == nil || $0.sessionKey == nil || $0.sessionKey == current.session) }
            marked = exact?.id ?? (same.count == 1 ? same[0].id : nil)
            if acceptSole, tabs.count == 1 { choose(tabs[0].source) }
            return tabs
        }, item: { tab in
            Button { choose(tab.source) } label: {
                HStack {
                    VStack(alignment: .leading) {
                        Text(tab.sessionName ?? tab.name).foregroundColor(.primary)
                        if let location = tab.location { Text(location).font(HopFont.text(.footnote)).foregroundColor(.secondary) }
                    }
                    Spacer()
                    if tab.id == marked {
                        Image(systemName: "checkmark").accessibilityLabel("Selected")
                    }
                }
            }
        }, extra: { EmptyView() })
    }
}

struct AddPinView: View {
    @ObservedObject var store: DeckStore
    let pageID: UUID
    /// A button whose target is picked again. The choice replaces its target and keeps its place.
    var replacing: DeckPin? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var draft: DraftPin?
    @State private var addedDraft = false
    private var page: DeckPage? { store.layout.pages.first { $0.id == pageID } }
    private func add(_ pin: DeckPin) {
        if let replacing {
            if !store.replacePin(replacing.id, on: pageID, with: pin) {
                store.actionNotice = "Another button on this page already opens that."
            }
        } else {
            store.addPin(pin, to: pageID)
        }
        dismiss()
    }
    /// Ask for a new button's name. A button picked again keeps its own name.
    private func edit(_ item: DraftPin) {
        if let replacing { add(DeckPin(name: replacing.name, kind: item.kind, route: item.route)) } else { draft = item }
    }
    /// The app a picked-again window or browser tab button belongs to, so its list opens in one tap.
    private var replacingApp: MacEntry? {
        guard let replacing else { return nil }
        let parts = replacing.route.split(separator: "/", omittingEmptySubsequences: false)
        guard parts.count == 4, parts[1] == "apps", safeID(String(parts[2])) else { return nil }
        let tab = parts[3].hasPrefix("tab_")
        let name = replacing.kind.hasSuffix(tab ? " tab" : " window") ? String(replacing.kind.dropLast(tab ? 4 : 7)) : replacing.kind
        return MacEntry(id: String(parts[2]), name: name, browserTabs: tab ? true : nil, running: true,
                        location: nil, tmux: nil, sessionName: nil, sessionKey: nil)
    }
    var body: some View {
        NavigationView {
            List {
                if let app = replacingApp {
                    NavigationLink { MacAppTargets(store: store, app: app, add: add, edit: edit) } label: {
                        Label(app.name, systemImage: "arrow.uturn.forward")
                    }
                }
                NavigationLink { MacAppsPicker(store: store, add: add, edit: edit) } label: { Label("Mac app or window", systemImage: "macwindow") }
                NavigationLink {
                    RemoteList(title: "Choose iTerm tab", empty: "No iTerm tabs are available.", load: {
                        try await store.entries("/tabs", key: "tabs").filter { UUID(uuidString: $0.id) != nil }
                    }, item: { tab in
                        Button { add(DeckPin(name: tab.name, kind: "iTerm tab", route: "/tab/" + tab.id)) } label: {
                            VStack(alignment: .leading) { Text(tab.name); if let location = tab.location { Text(location).font(HopFont.text(.footnote)).foregroundColor(.secondary) } }
                        }
                    }, extra: { EmptyView() })
                } label: { Label("iTerm tab", systemImage: "terminal") }
                NavigationLink { TmuxPinSource(store: store, initial: replacing?.source ?? page?.source ?? TmuxSource(), add: add) } label: {
                    Label("tmux window", systemImage: "rectangle.split.2x1")
                }
            }
            .navigationTitle(replacing.map { "Pick again for " + $0.name } ?? "Add to " + (page?.name ?? "page"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }.navigationViewStyle(.stack)
        .sheet(item: $draft, onDismiss: { if addedDraft { dismiss() } }) { item in
            NameEditor(title: "Name this button", initial: item.initial) { name in
                store.addPin(DeckPin(name: name, kind: item.kind, route: item.route), to: pageID)
                addedDraft = true; draft = nil
            }
        }
        .onChange(of: store.connectionID) { _ in dismiss() }
    }
}

private struct MacAppsPicker: View {
    @ObservedObject var store: DeckStore
    let add: (DeckPin) -> Void
    let edit: (DraftPin) -> Void
    var body: some View {
        RemoteList(title: "Open Mac apps", empty: "No open Mac apps were found.", load: {
            try await store.openApps()
        }, item: { app in
            NavigationLink { MacAppTargets(store: store, app: app, add: add, edit: edit) } label: {
                HStack { MacAppIcon(store: store, app: app.id); Text(app.name) }
            }
        }, extra: { EmptyView() })
    }
}

private struct DraftPin: Identifiable { let id = UUID(); let initial: String; let kind: String; let route: String }
private struct WindowChoice: Identifiable {
    let entry: MacEntry
    let duplicateNumber: Int?
    var id: String { entry.id }
}

private struct MacAppTargets: View {
    @ObservedObject var store: DeckStore
    let app: MacEntry
    let add: (DeckPin) -> Void
    let edit: (DraftPin) -> Void
    @State private var problem = ""
    @State private var readingLink = false
    @State private var chatSearch = ""
    @State private var sessionSearch = ""
    @State private var tabSearch = ""
    private var route: String { "/apps/" + app.id }
    private var chatKind: String? {
        if app.id == "com.openai.codex" { return "codex" }
        if app.id == "com.anthropic.claudefordesktop" { return "claude" }
        return nil
    }
    var body: some View {
        List {
            Button("Pin whole app") { add(DeckPin(name: app.name, kind: "Mac app", route: route)) }
            NavigationLink {
                RemoteList(title: "Windows in " + app.name, empty: "This app has no available windows.", load: {
                    let windows = try await store.entries(route).filter { safeID($0.id) }
                    let counts = Dictionary(grouping: windows, by: \.name)
                    return windows.enumerated().map { index, window in
                        WindowChoice(entry: window, duplicateNumber: (counts[window.name]?.count ?? 0) > 1 ? index + 1 : nil)
                    }
                }, item: { window in
                    Button { edit(DraftPin(initial: window.entry.name, kind: app.name + " window", route: route + "/" + window.id)) } label: {
                        VStack(alignment: .leading) {
                            Text(window.entry.name)
                            // A browser window's tab count and given name help tell windows apart.
                            if let detail = window.entry.detail, !detail.isEmpty {
                                Text(detail).font(HopFont.text(.footnote)).foregroundColor(.secondary)
                            }
                            if let number = window.duplicateNumber { Text("Window " + String(number)).font(HopFont.text(.footnote)).foregroundColor(.secondary) }
                        }
                    }
                }, extra: { EmptyView() })
            } label: { Text("Choose a window") }
            if app.browserTabs == true {
                NavigationLink {
                    RemoteList(title: "Tabs in " + app.name, empty: "No matching tabs.", filter: { (tabs: [MacEntry]) in
                        tabs.filter { tabSearch.isEmpty || $0.name.localizedCaseInsensitiveContains(tabSearch)
                            || ($0.location ?? "").localizedCaseInsensitiveContains(tabSearch)
                            || ($0.window ?? "").localizedCaseInsensitiveContains(tabSearch) }
                    }, section: { $0.window }, load: { try await store.entries(route + "/tabs").filter { safeID($0.id) } }, item: { tab in
                        Button { edit(DraftPin(initial: tab.name, kind: app.name + " tab", route: route + "/" + tab.id)) } label: {
                            VStack(alignment: .leading) {
                                Text(tab.name)
                                if let location = tab.location { Text(location).font(HopFont.text(.footnote)).foregroundColor(.secondary) }
                            }
                        }
                    }, extra: { EmptyView() })
                    .searchable(text: $tabSearch, prompt: "Tab or window")
                } label: { Text("Choose a tab") }
            }
            if app.id == "com.tinyspeck.slackmacgap" {
                Button("Pin To-dos") { add(DeckPin(name: "To-dos", kind: "Slack", route: "/slack/todos")) }
                if app.slackActivity == true {
                    Button("Pin unread activity") { add(DeckPin(name: "Unread activity", kind: "Slack", route: "/slack/unread-activity")) }
                    Button("Pin unread threads") { add(DeckPin(name: "Unread threads", kind: "Slack", route: "/slack/unread-threads")) }
                }
                Button("Pin current channel") { slackChannel("/slack/current") }
                Button("Use a copied channel link") { slackChannel("/slack/clipboard") }
                if !problem.isEmpty { Text(problem).foregroundColor(.orange) }
            }
            if app.id == "ai.opencode.desktop" {
                NavigationLink {
                    RemoteList(title: "OpenCode sessions",
                               empty: sessionSearch.isEmpty ? "No OpenCode sessions found." : "No matching sessions.",
                               filter: { (rows: [MacEntry]) in rows.filter { session in
                                   sessionSearch.isEmpty || session.name.localizedCaseInsensitiveContains(sessionSearch)
                                       || (session.project ?? "").localizedCaseInsensitiveContains(sessionSearch)
                               } }, load: {
                        try await store.entries("/chats/opencode").filter { DeckPin.isOpenCodeSession($0.id) }
                    }, item: { session in
                        Button {
                            add(DeckPin(name: session.name, kind: "OpenCode session", route: "/chat/opencode/" + session.id))
                        } label: {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(session.name).foregroundColor(.primary)
                                if let project = session.project, !project.isEmpty {
                                    Text(project).font(HopFont.text(.footnote)).foregroundColor(.secondary)
                                }
                            }
                        }
                    }, extra: { EmptyView() })
                    .searchable(text: $sessionSearch, prompt: "Session or folder")
                } label: { Text("Choose an OpenCode session") }
            }
            if let kind = chatKind {
                if kind == "codex" {
                    NavigationLink {
                        RemoteList(title: "Codex chats", empty: chatSearch.isEmpty ? "No Codex chats found." : "No matching chats.",
                                   filter: { (rows: [MacEntry]) in rows.filter { chat in
                                       chatSearch.isEmpty || chat.name.localizedCaseInsensitiveContains(chatSearch)
                                           || (chat.project ?? "").localizedCaseInsensitiveContains(chatSearch)
                                   } }, load: {
                            try await store.entries("/chats/codex").filter { UUID(uuidString: $0.id) != nil }
                        }, item: { chat in
                            Button { add(DeckPin(name: chat.name, kind: "Codex chat", route: "/chat/codex/" + chat.id)) } label: {
                                VStack(alignment: .leading, spacing: 3) {
                                    if chat.pinnedProjectID != nil, let project = chat.project {
                                        Label(project, systemImage: "folder").font(HopFont.text(.caption)).foregroundColor(.secondary)
                                    }
                                    HStack {
                                        if chat.pinned == true { Image(systemName: "pin.fill").accessibilityLabel("Pinned") }
                                        Text(chat.name).foregroundColor(.primary)
                                    }
                                    if chat.pinnedProjectID == nil, let project = chat.project, !project.isEmpty {
                                        Text(project).font(HopFont.text(.footnote)).foregroundColor(.secondary)
                                    }
                                }
                            }
                        }, extra: { EmptyView() })
                        .searchable(text: $chatSearch, prompt: "Chat or project")
                    } label: { Text("Choose a Codex chat") }
                } else {
                    NavigationLink {
                        RemoteList(title: "Claude Code sessions",
                                   empty: sessionSearch.isEmpty ? "No Claude Code sessions found." : "No matching sessions.",
                                   filter: { (rows: [MacEntry]) in rows.filter { session in
                                       sessionSearch.isEmpty || session.name.localizedCaseInsensitiveContains(sessionSearch)
                                           || (session.project ?? "").localizedCaseInsensitiveContains(sessionSearch)
                                   } }, load: {
                            try await store.entries("/chats/claude-code").filter { UUID(uuidString: $0.id) != nil }
                        }, item: { session in
                            Button {
                                add(DeckPin(name: session.name, kind: "Claude Code session", route: "/chat/claude-code/" + session.id))
                            } label: {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(session.name).foregroundColor(.primary)
                                    if let project = session.project, !project.isEmpty {
                                        Text(project).font(HopFont.text(.footnote)).foregroundColor(.secondary)
                                    }
                                }
                            }
                        }, extra: { EmptyView() })
                        .searchable(text: $sessionSearch, prompt: "Session or folder")
                    } label: { Text("Choose a Claude Code session") }
                    clipboard(kind)
                }
            }
        }
        .navigationTitle(app.name).navigationBarTitleDisplayMode(.inline)
    }
    private func slackChannel(_ path: String) {
        guard !readingLink else { return }; readingLink = true; problem = ""
        Task {
            defer { readingLink = false }
            do {
                let result = try await store.request(path)
                guard let route = result["route"] as? String,
                      route.range(of: #"^/slack/channel/T[A-Z0-9]{2,31}/[CG][A-Z0-9]{2,31}$"#, options: .regularExpression) != nil
                else { throw DeckFailure("Open a channel in Slack and try again.") }
                edit(DraftPin(initial: result["name"] as? String ?? "Slack channel", kind: "Slack channel", route: route))
            } catch { problem = error.localizedDescription }
        }
    }
    private func clipboard(_ kind: String) -> some View {
        Section {
            Button(readingLink ? "Reading…" : "Use link from Mac clipboard") {
                guard !readingLink else { return }; readingLink = true; problem = ""
                Task {
                    defer { readingLink = false }
                    do {
                        let reply = try await store.request("/chats/clipboard")
                        guard reply["app"] as? String == kind, let id = reply["id"] as? String, UUID(uuidString: id) != nil else {
                            throw DeckFailure("Copy a link to this app’s chat on your Mac first.")
                        }
                        edit(DraftPin(initial: app.name + " chat", kind: app.name + " chat", route: "/chat/" + kind + "/" + id))
                    } catch { problem = error.localizedDescription }
                }
            }.disabled(readingLink)
            if !problem.isEmpty { Text(problem).foregroundColor(.orange) }
        } footer: { Text("Copy a conversation link in " + app.name + " on your Mac first.") }
    }
}

private struct TmuxPinSource: View {
    @ObservedObject var store: DeckStore
    let initial: TmuxSource
    let add: (DeckPin) -> Void
    @State private var selected: TmuxSource?
    var body: some View {
        if let selected { TmuxPinPicker(store: store, initial: selected, add: add) }
        else { SourcePicker(store: store, current: initial, acceptSole: true) { selected = $0 } }
    }
}

private struct TmuxPinPicker: View {
    @ObservedObject var store: DeckStore
    @State private var source: TmuxSource
    @State private var choosing = false
    let add: (DeckPin) -> Void
    init(store: DeckStore, initial: TmuxSource, add: @escaping (DeckPin) -> Void) {
        self.store = store; self.add = add; _source = State(initialValue: initial)
    }
    var body: some View {
        RemoteList(title: "Choose tmux window", empty: "No windows are available in this session.", load: {
            let state = try await store.loadWindows(source)
            if state.windows.isEmpty, let notice = state.notice, !notice.isEmpty { throw DeckFailure(notice) }
            guard let wanted = source.session else { return state.windows }
            return state.windows.filter { $0.pinRoute == nil || TmuxSource.sessionKey(from: $0.pinRoute) == wanted }
        }, item: { window in
            Button {
                guard let route = window.pinRoute, let session = TmuxSource.sessionKey(from: route) else { return }
                add(DeckPin(name: window.name, kind: "tmux window", route: route, source: TmuxSource(tab: source.tab, session: session)))
            } label: {
                VStack(alignment: .leading) {
                    Text(window.name)
                    Text(window.pinRoute == nil ? "Update bunnyhop on your Mac to pin this window." : window.detail).font(HopFont.text(.footnote)).foregroundColor(.secondary)
                }
            }.disabled(TmuxSource.sessionKey(from: window.pinRoute) == nil)
        }, extra: { Button("Choose another tmux session") { choosing = true } })
        .id(source)
        .sheet(isPresented: $choosing) {
            NavigationView { SourcePicker(store: store, current: source) { source = $0; choosing = false }
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { choosing = false } } }
            }.navigationViewStyle(.stack)
        }
    }
}
