import SwiftUI

enum HopColor {
    static let paper = Color(red: 25/255, green: 22/255, blue: 30/255)
    static let card = Color(red: 54/255, green: 46/255, blue: 60/255)
    // Solid fill from the dark end of the Lift-off icon (#76163E).
    static let wine = Color(red: 118/255, green: 22/255, blue: 62/255)
    static let focusRing = Color(red: 201/255, green: 72/255, blue: 115/255)
    static let cream = Color(red: 1, green: 243/255, blue: 225/255)
    static let muted = Color(red: 207/255, green: 193/255, blue: 208/255)
    static let green = Color(red: 106/255, green: 216/255, blue: 152/255)
}

private enum SheetContent {
    case setup(String?, paste: Bool = false), scanner, newPage, add(UUID), source(UUID), pageName(DeckPage), pinName(UUID, DeckPin)
    case pickAgain(UUID, DeckPin)
    case windowName(String, String, TmuxSource, Int)
}
private struct DeckSheet: Identifiable { let id = UUID(); let content: SheetContent }
private struct Deletion: Identifiable { let id = UUID(); let title: String; let message: String; let remove: () -> Void }

private enum DeckDrag: Equatable {
    case page(UUID)
    case button(UUID, String)

    func canMove(to target: Self) -> Bool {
        switch (self, target) {
        case (.page, .page): return self != target
        case let (.button(a, _), .button(b, _)): return a == b && self != target
        default: return false
        }
    }
}

private struct DeckTouchTarget: UIViewRepresentable {
    let item: DeckDrag
    let tap: () -> Void
    let edit: () -> Void
    let receive: (DeckDrag) -> Void

    final class Control: UIControl {
        var target: DeckTouchTarget?
        private var start = CGPoint.zero
        private var moved = false
        private var preview: UIView?
        private weak var hovered: Control?

        override init(frame: CGRect) {
            super.init(frame: frame)
            isAccessibilityElement = false
            layer.cornerRadius = 10
            addTarget(self, action: #selector(tapped), for: .touchUpInside)
            let hold = UILongPressGestureRecognizer(target: self, action: #selector(held(_:)))
            hold.minimumPressDuration = 0.45
            addGestureRecognizer(hold)
        }
        required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }
        @objc private func tapped() { target?.tap() }
        override var isHighlighted: Bool {
            didSet { backgroundColor = isHighlighted ? UIColor.white.withAlphaComponent(0.08) : .clear }
        }
        private func dropTarget(at point: CGPoint, in window: UIWindow) -> Control? {
            var hit = window.hitTest(point, with: nil)
            while let view = hit {
                if let control = view as? Control, let source = target, let destination = control.target,
                   source.item.canMove(to: destination.item) { return control }
                hit = view.superview
            }
            return nil
        }
        private func reset() {
            preview?.removeFromSuperview(); preview = nil
            hovered?.layer.borderWidth = 0; hovered = nil
            moved = false
        }
        override func didMoveToWindow() {
            super.didMoveToWindow()
            if window == nil { reset() }
        }
        @objc private func held(_ gesture: UILongPressGestureRecognizer) {
            guard let window else { reset(); return }
            let point = gesture.location(in: window)
            switch gesture.state {
            case .began:
                reset()
                start = point
                UIImpactFeedbackGenerator(style: .light).impactOccurred()
            case .changed, .ended:
                let dx = point.x - start.x, dy = point.y - start.y
                moved = moved || hypot(dx, dy) > 8
                if gesture.state == .ended {
                    let drop = moved ? dropTarget(at: point, in: window)?.target : nil
                    let edit = !moved
                    reset()
                    if let drop, let source = target { drop.receive(source.item) }
                    else if edit { target?.edit() }
                } else if moved {
                    let rect = convert(bounds, to: window)
                    if preview == nil, let image = window.resizableSnapshotView(from: rect, afterScreenUpdates: false, withCapInsets: .zero) {
                        image.isUserInteractionEnabled = false; image.accessibilityElementsHidden = true
                        image.alpha = 0.85; window.addSubview(image); preview = image
                    }
                    preview?.frame = rect.offsetBy(dx: dx, dy: dy)
                    let next = dropTarget(at: point, in: window)
                    if next !== hovered {
                        hovered?.layer.borderWidth = 0; hovered = next
                        next?.layer.borderColor = UIColor(HopColor.cream).cgColor
                        next?.layer.borderWidth = 2
                    }
                }
            default: reset()
            }
        }
    }

    func makeUIView(context: Context) -> Control { Control(frame: .zero) }
    func updateUIView(_ control: Control, context: Context) { control.target = self }
}

private struct ReorderTarget<Actions: View>: ViewModifier {
    let item: DeckDrag
    let tap: () -> Void
    let move: (DeckDrag) -> Void
    let adjacent: (Int) -> Void
    @ViewBuilder let actions: () -> Actions
    @State private var editing = false

    func body(content: Content) -> some View {
        content
            .overlay(DeckTouchTarget(item: item, tap: tap, edit: { editing = true }, receive: move)
                .accessibilityHidden(true))
            .accessibilityAction(named: Text("Edit")) { editing = true }
            .accessibilityAction(named: Text("Move earlier")) { adjacent(-1) }
            .accessibilityAction(named: Text("Move later")) { adjacent(1) }
            .confirmationDialog("Actions", isPresented: $editing, titleVisibility: .hidden, actions: actions)
    }
}


/// Layout is based on the safe area of this window, including when iPad multitasking resizes it.
struct DeckPresentation {
    let usesSidebar: Bool
    let inset: CGFloat
    let gap: CGFloat
    let columns: Int
    let tileHeight: CGFloat
    static let sidebarWidth: CGFloat = 216

    init(size: CGSize, tablet: Bool, accessibleText: Bool, preferredTileWidth: CGFloat) {
        let roomy = tablet && size.width >= 580
        usesSidebar = roomy && size.width >= 940 && size.height >= 440 && !accessibleText
        inset = roomy ? 24 : 16
        gap = roomy ? 12 : 7
        tileHeight = roomy ? 88 : 78
        let available = size.width - 2 * inset - (usesSidebar ? Self.sidebarWidth + 1 : 0)
        if accessibleText {
            columns = 1
        } else if roomy {
            columns = max(1, min(6, Int((available + gap) / (preferredTileWidth + gap))))
        } else {
            columns = available >= 280 ? 2 : 1
        }
    }
}

struct DeckView: View {
    @ObservedObject var store: DeckStore
    @State private var sheet: DeckSheet?
    @State private var deletion: Deletion?
    @State private var scannedLink: String?
    @Environment(\.dynamicTypeSize) private var typeSize
    @ScaledMetric(relativeTo: .headline) private var preferredTileWidth: CGFloat = 178
    // Scales the name with Dynamic Type from the large title's default 34 pt.
    @ScaledMetric(relativeTo: .largeTitle) private var nameSize: CGFloat = 34
    private func show(_ content: SheetContent) { sheet = DeckSheet(content: content) }
    private var connectionLabel: String { store.connected ? "Connected to Mac" : store.paired ? "Mac disconnected" : "Mac unpaired" }
    private var intro: Bool {
        store.layout.firstHop?.paused == false && (!store.paired || store.layout.pages.isEmpty)
    }
    private static let appIcon: UIImage? = {
        let icons = Bundle.main.object(forInfoDictionaryKey: "CFBundleIcons") as? [String: Any]
        let primary = icons?["CFBundlePrimaryIcon"] as? [String: Any]
        return (primary?["CFBundleIconFiles"] as? [String])?.last.flatMap { UIImage(named: $0) }
    }()
    var body: some View {
        GeometryReader { space in
            let layout = DeckPresentation(size: space.size, tablet: UIDevice.current.userInterfaceIdiom == .pad,
                                          accessibleText: typeSize.isAccessibilitySize, preferredTileWidth: preferredTileWidth)
            if intro {
                VStack(alignment: .leading, spacing: 10) {
                    brand
                    notice
                    FirstHopIntro(store: store, scan: { show(.scanner) }, paste: { show(.setup(nil, paste: true)) })
                }
                .padding(layout.inset).frame(maxWidth: 560).frame(maxWidth: .infinity)
            } else if layout.usesSidebar && !store.layout.pages.isEmpty {
                HStack(spacing: 0) {
                    VStack(alignment: .leading, spacing: 14) {
                        brand
                        pageBar(sidebar: true)
                        Spacer(minLength: 0)
                        settings
                        DictateControl(store: store).frame(height: 52)
                    }
                    .padding(16).frame(width: DeckPresentation.sidebarWidth)
                    .background(HopColor.card.opacity(0.32))
                    Divider()
                    VStack(alignment: .leading, spacing: 14) {
                        notice
                        continueSetup
                        pages(layout)
                    }
                    .padding(layout.inset).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    HStack { brand; Spacer(); settings }
                    notice
                    continueSetup
                    pageBar(sidebar: false)
                    pages(layout)
                    DictateControl(store: store)
                        .frame(maxWidth: layout.columns > 2 ? 300 : .infinity)
                        .frame(height: 55).frame(maxWidth: .infinity, alignment: .trailing)
                }
                .padding(.horizontal, layout.inset).padding(.vertical, 8)
            }
        }
        .background(HopColor.paper.ignoresSafeArea())
        .sheet(item: $sheet, onDismiss: {
            if let link = scannedLink { scannedLink = nil; show(.setup(link)) }
        }) { item in sheetBody(item.content) }
        .alert(deletion?.title ?? "", isPresented: Binding(get: { deletion != nil }, set: {
            if !$0 { deletion = nil }
        }), presenting: deletion) { value in
            Button("Delete", role: .destructive, action: value.remove).accessibilityIdentifier("confirm-delete")
            Button("Cancel", role: .cancel) {}
        } message: { value in
            Text(value.message)
        }
        .alert(store.missingTarget?.pin.name ?? "", isPresented: Binding(get: { store.missingTarget != nil }, set: {
            if !$0 { store.missingTarget = nil }
        }), presenting: store.missingTarget) { missing in
            Button("Pick again") { DispatchQueue.main.async { show(.pickAgain(missing.page, missing.pin)) } }
                .accessibilityIdentifier("pick-again")
            Button("Cancel", role: .cancel) {}
        } message: { missing in
            Text(missing.problem)
        }
        .onOpenURL { url in if url.scheme?.lowercased() == "bunnyhop" { show(.setup(url.absoluteString)) } }
    }
    private var brand: some View {
        HStack(spacing: 9) {
            if intro, let image = Self.appIcon {
                Image(uiImage: image).resizable().frame(width: 34, height: 34)
                    .clipShape(RoundedRectangle(cornerRadius: 8)).accessibilityHidden(true)
            }
            Text("bunnyhop").font(Font(HopFont.name(size: nameSize) as CTFont)).lineLimit(1).minimumScaleFactor(0.65)
            Circle().fill(store.connected ? HopColor.green : HopColor.muted)
                .frame(width: 10, height: 10).accessibilityLabel(connectionLabel)
        }
    }

    private var settings: some View {
        Button(store.paired ? "Settings" : "Pair Mac") { show(.setup(nil)) }
            .buttonStyle(.bordered).controlSize(.large).accessibilityIdentifier("setup")
    }

    @ViewBuilder private var notice: some View {
        if !store.connectionNotice.isEmpty || !store.actionNotice.isEmpty || !store.macNotice.isEmpty {
            let canRetry = store.paired && !store.connected
            HStack(alignment: .center, spacing: 8) {
                Text(!store.actionNotice.isEmpty ? store.actionNotice
                     : !store.connectionNotice.isEmpty ? store.connectionNotice : store.macNotice)
                    .font(HopFont.text(.footnote)).foregroundColor(HopColor.cream)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.leading, 12)
                if canRetry {
                    Button("Retry") { store.retry() }.buttonStyle(.bordered)
                        .padding(.trailing, 6)
                } else if !store.actionNotice.isEmpty {
                    Button { store.actionNotice = "" } label: {
                        Image(systemName: "xmark")
                            .frame(width: 44, height: 44)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Dismiss")
                    .accessibilityIdentifier("dismiss-notice")
                }
            }
            .padding(.trailing, !canRetry && store.actionNotice.isEmpty ? 12 : 0)
            .frame(minHeight: 44)
            .background(HopColor.card, in: RoundedRectangle(cornerRadius: 10))
        }
    }

    @ViewBuilder private var continueSetup: some View {
        if let guide = store.layout.firstHop, guide.paused || !(store.page?.pins.contains { $0.id == guide.pinID } ?? false) {
            Button("Continue setup") { store.resumeFirstHop() }.buttonStyle(.bordered)
        }
    }

    @ViewBuilder private func pages(_ layout: DeckPresentation) -> some View {
        if store.layout.pages.isEmpty { Spacer() }
        else {
            TabView(selection: Binding(get: { store.layout.selected }, set: { store.select($0) })) {
                ForEach(store.layout.pages) { page in pageBody(page, layout: layout).tag(Optional(page.id)) }
            }
            .tabViewStyle(.page(indexDisplayMode: .never))
        }
    }

    private func pageBar(sidebar: Bool) -> some View {
        ScrollViewReader { reader in
            ScrollView(sidebar ? .vertical : .horizontal, showsIndicators: false) {
                if sidebar {
                    VStack(alignment: .leading, spacing: 6) { pageItems(sidebar: true) }
                } else {
                    HStack(spacing: 6) { pageItems(sidebar: false) }
                }
            }
            .onChange(of: store.layout.selected) { id in if let id { withAnimation { reader.scrollTo(id, anchor: .center) } } }
        }
    }

    @ViewBuilder private func pageItems(sidebar: Bool) -> some View {
        ForEach(store.layout.pages) { page in
            let selected = store.layout.selected == page.id
            Button { store.select(page.id) } label: {
                HStack(spacing: 9) {
                    if sidebar {
                        Image(systemName: page.live ? "terminal" : "square.grid.2x2").accessibilityHidden(true)
                    }
                    Text(page.name).font(HopFont.text(.subheadline, .semibold)).lineLimit(sidebar ? 2 : 1)
                    if sidebar { Spacer(minLength: 0) }
                }
                .padding(.horizontal, 13).frame(minHeight: 44).foregroundColor(selected ? HopColor.cream : .white)
                .background(selected ? HopColor.wine : HopColor.card, in: RoundedRectangle(cornerRadius: 10))
            }
            .id(page.id).buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
            .modifier(ReorderTarget(item: .page(page.id), tap: { store.select(page.id) }, move: { source in
                if case .page(let id) = source { store.movePage(id, to: page.id) }
            }, adjacent: { offset in
                let ids = store.layout.pages.map(\.id)
                if let i = ids.firstIndex(of: page.id), ids.indices.contains(i + offset) {
                    store.movePage(page.id, to: ids[i + offset])
                }
            }) {
                Button("Rename page") { show(.pageName(page)) }
                Button(page.live ? "Hide live tmux windows" : "Show live tmux windows") { store.setLive(page.id, !page.live) }
                if page.live { Button("Choose tmux session") { show(.source(page.id)) } }
                Button("Delete page", role: .destructive) {
                    deletion = Deletion(title: "Delete " + page.name + "?", message: "This removes the page and its buttons.") { store.deletePage(page.id) }
                }
            })
        }
        Button { show(.newPage) } label: {
            HStack(spacing: 7) {
                Image(systemName: "plus")
                if store.layout.pages.isEmpty { Text("Add your first page") }
                else if sidebar { Text("Add page") }
            }
            .font(HopFont.text(.subheadline, .semibold)).padding(.horizontal, 12).frame(minWidth: 44, minHeight: 44)
            .background(HopColor.card, in: RoundedRectangle(cornerRadius: 10))
        }.buttonStyle(.plain).accessibilityLabel("Add a page").accessibilityIdentifier("add-page")
    }

    private func pageBody(_ page: DeckPage, layout: DeckPresentation) -> some View {
        let current = page.id == store.layout.selected
        let buttons = page.buttons(liveWindows: current && page.live ? store.snapshot.windows : [])
        let routes = buttons.map(\.id)
        let focused = current && store.connected ? store.snapshot.focusedButton(on: routes) : nil
        let columns = Array(repeating: GridItem(.flexible(), spacing: layout.gap), count: layout.columns)
        return ScrollView {
            if let guide = store.layout.firstHop, !guide.paused, page.pins.contains(where: { $0.id == guide.pinID }) {
                VStack(alignment: .leading, spacing: 5) {
                    Text("Try your first hop").font(HopFont.text(.title2, .bold)).accessibilityAddTraits(.isHeader)
                    Text("Tap your new button to bring the app forward on your Mac.").foregroundColor(HopColor.muted)
                    Button("Set up later") { store.editFirstHop { $0.paused = true } }.frame(minHeight: 44)
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            LazyVGrid(columns: columns, alignment: .leading, spacing: layout.gap) {
                ForEach(buttons) { button in
                    tile(button, page: page, focused: button.id == focused, height: layout.tileHeight)
                        .modifier(ReorderTarget(item: .button(page.id, button.id), tap: { tap(button, on: page) }, move: { source in
                            if case .button(let owner, let route) = source, owner == page.id {
                                store.moveButton(route, to: button.id, on: owner, visible: routes)
                            }
                        }, adjacent: { offset in
                            if let i = routes.firstIndex(of: button.id), routes.indices.contains(i + offset) {
                                store.moveButton(button.id, to: routes[i + offset], on: page.id, visible: routes)
                            }
                        }) { tileActions(button, on: page) })
                }
                Button { show(store.paired ? .add(page.id) : .setup(nil)) } label: {
                    Image(systemName: "plus").font(HopFont.text(.title2)).foregroundColor(HopColor.cream)
                        .frame(maxWidth: .infinity, minHeight: layout.tileHeight)
                        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(HopColor.muted, style: StrokeStyle(lineWidth: 1, dash: [5,4])))
                }.buttonStyle(.plain).accessibilityLabel("Add a button").accessibilityIdentifier("add-button")
            }
            if current && page.live {
                if let notice = store.snapshot.notice, !notice.isEmpty {
                    Text(notice).font(HopFont.text(.footnote)).foregroundColor(HopColor.muted).padding(.top, 8)
                }
                if store.snapshot.chooseSource || (!store.connected && page.source == TmuxSource()) {
                    Button("Choose tmux session") { show(store.paired ? .source(page.id) : .setup(nil)) }.buttonStyle(.bordered).controlSize(.large)
                }
            }
        }
    }
    @ViewBuilder private func tile(_ button: DeckButton, page: DeckPage, focused: Bool, height: CGFloat) -> some View {
        switch button {
        case .pin(let pin):
            Button { tap(button, on: page) } label: {
                HopTile(icon: pin.appID.map { MacAppIcon(store: store, app: $0) }, minHeight: height, title: pin.name,
                        subtitle: pin.isTmux ? pin.kind : nil, active: focused, activity: store.activity(for: pin))
            }
            .buttonStyle(.plain).accessibilityIdentifier("pin-" + pin.id.uuidString)
        case .window(let window):
            Button { tap(button, on: page) } label: {
                HopTile(icon: nil, minHeight: height, title: window.name, subtitle: window.detail,
                        active: focused, activity: store.connected ? window.activity : nil)
            }.buttonStyle(.plain)
        }
    }

    private func tap(_ button: DeckButton, on page: DeckPage) {
        switch button {
        case .pin(let pin): store.tap(pin.route, source: pin.isTmux ? (pin.source ?? page.source) : nil, pinID: pin.id)
        case .window(let window): store.tap(window.id, source: page.source)
        }
    }

    @ViewBuilder private func tileActions(_ button: DeckButton, on page: DeckPage) -> some View {
        switch button {
        case .pin(let pin):
            Button(pin.isTmux ? "Rename tmux window" : "Rename button") {
                if pin.isTmux { show(.windowName(pin.route, pin.name, pin.source ?? page.source, store.connectionID)) }
                else { show(.pinName(page.id, pin)) }
            }
            Button("Pick again…") { show(.pickAgain(page.id, pin)) }
            Button("Remove button", role: .destructive) {
                deletion = Deletion(title: "Remove " + pin.name + "?", message: "This removes its button from " + page.name + ".") { store.removePin(pin.id, from: page.id) }
            }
        case .window(let window):
            Button("Rename tmux window") { show(.windowName(window.id, window.name, page.source, store.connectionID)) }
        }
    }

    @ViewBuilder private func sheetBody(_ content: SheetContent) -> some View {
        switch content {
        case .setup(let link, let paste): ConnectionSettings(store: store, initialLink: link, focusLink: paste)
        case .scanner:
            PairQRScanner(onCode: { link in scannedLink = link; sheet = nil }, onCancel: { sheet = nil })
        case .newPage: NewPageView(store: store)
        case .add(let id): AddPinView(store: store, pageID: id)
        case .pickAgain(let page, let pin): AddPinView(store: store, pageID: page, replacing: pin)
        case .source(let id):
            NavigationView { SourcePicker(store: store, current: store.layout.pages.first { $0.id == id }?.source ?? TmuxSource()) {
                store.setSource(id, $0); sheet = nil
            }.toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { sheet = nil } } } }.navigationViewStyle(.stack)
        case .pageName(let page):
            NameEditor(title: "Rename page", initial: page.name) { store.renamePage(page.id, to: $0); sheet = nil }
        case .pinName(let page, let pin):
            NameEditor(title: "Rename button", initial: pin.name) { store.renamePin(pin.id, on: page, to: $0); sheet = nil }
        case .windowName(let route, let name, let source, let identity):
            NameEditor(title: "Rename tmux window", initial: name) { value in
                guard store.connectionID == identity else { throw DeckFailure("The Mac changed. Open the window again.") }
                try await store.renameWindow(route, to: value, source: source); sheet = nil
            }
        }
    }
}

/// A button on the deck. The tile holds only what it shows, so it redraws only when that changes.
struct HopTile: View {
    let icon: MacAppIcon?
    let minHeight: CGFloat
    let title: String
    let subtitle: String?
    let active: Bool
    let activity: AgentActivity?
    var body: some View {
        HStack(spacing: 8) {
            if let icon { icon }
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(HopFont.text(.headline, .semibold)).foregroundColor(active ? HopColor.cream : .white).lineLimit(3)
                if let subtitle { Text(subtitle).font(HopFont.text(.caption)).foregroundColor(active ? HopColor.cream : HopColor.muted).lineLimit(2) }
                if let activity, let status = activityLabel(activity.status) {
                    HStack(spacing: 4) { Circle().fill(status.1).frame(width: 7, height: 7); Text(status.0).font(HopFont.text(.caption, .medium)) }
                        .foregroundColor(status.1).accessibilityElement(children: .ignore)
                        .accessibilityLabel(activity.agent + " " + status.0)
                }
            }
            Spacer(minLength: 0)
        }.padding(11).frame(maxWidth: .infinity, minHeight: minHeight, alignment: .leading)
        .background(HopColor.card, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(active ? HopColor.focusRing : .clear, lineWidth: 3))
        .accessibilityElement(children: .combine).accessibilityAddTraits(active ? .isSelected : [])
    }
    private func activityLabel(_ activity: String) -> (String, Color)? {
        switch activity {
        case "busy": return ("Working", Color(red: 0.57, green: 0.79, blue: 1))
        case "waiting": return ("Needs input", Color(red: 1, green: 0.8, blue: 0.49))
        case "idle": return ("Ready", Color(red: 0.64, green: 0.85, blue: 0.7))
        default: return nil
        }
    }
}

/// A Mac app's icon. The view reads the store's icons without observing the store: it copies the connection it shows
/// the icon for, so it redraws and reloads only when the app or the connection changes.
struct MacAppIcon: View {
    let store: DeckStore
    let app: String
    private let connection: Int
    private let connected: Bool
    @State private var image: UIImage?
    @State private var imageOwner: Int?

    init(store: DeckStore, app: String) {
        self.store = store
        self.app = app
        connection = store.connectionID
        connected = store.connected
    }
    var body: some View {
        Group {
            if let image { Image(uiImage: image).resizable().scaledToFit() }
            else { Image(systemName: "app.dashed").foregroundColor(HopColor.muted) }
        }.frame(width: 33, height: 33).accessibilityHidden(true)
        .task(id: "\(app)-\(connection)-\(connected)") {
            if imageOwner != connection { image = nil; imageOwner = connection }
            if store.paired {
                let icon = await store.icon(for: app)
                if !Task.isCancelled, let icon { image = icon }
            }
        }
    }
}

/// The dictate button. It copies the dictation state it shows, so it updates only when that changes.
private struct DictateControl: UIViewRepresentable {
    let store: DeckStore
    private let recording: Bool
    private let holdToDictate: Bool
    private let connected: Bool

    init(store: DeckStore) {
        self.store = store
        recording = store.recording != nil
        holdToDictate = store.holdToDictate
        connected = store.connected
    }
    final class Control: UIButton {
        weak var store: DeckStore?
        private var heldRecording: String?
        @objc func down() {
            guard let store, store.holdToDictate, store.recording == nil else { return }
            store.startDictation()
            heldRecording = store.recording
        }
        @objc func up() {
            if store?.holdToDictate == true { releaseHold(submit: true) } else { store?.dictateTap() }
        }
        @objc func cancel() { releaseHold(submit: false) }
        private func releaseHold(submit: Bool) {
            guard let heldRecording else { return }
            self.heldRecording = nil
            if store?.recording == heldRecording { store?.finishDictation(submit: submit) }
        }
        override func accessibilityActivate() -> Bool { guard isEnabled else { return false }; store?.dictateTap(); return true }
    }
    func makeUIView(context: Context) -> Control {
        let control = Control(type: .system)
        control.addTarget(control, action: #selector(Control.down), for: .touchDown)
        control.addTarget(control, action: #selector(Control.up), for: .touchUpInside)
        control.addTarget(control, action: #selector(Control.cancel), for: [.touchCancel, .touchUpOutside])
        control.accessibilityIdentifier = "dictate"
        return control
    }
    // Rotation or Split View can move this control into or out of the sidebar mid-press.
    static func dismantleUIView(_ control: Control, coordinator: ()) { control.cancel() }
    func updateUIView(_ control: Control, context: Context) {
        control.store = store
        var style = UIButton.Configuration.filled()
        style.title = recording ? (holdToDictate ? "Release to finish" : "Finish dictation") : (holdToDictate ? "Hold to dictate" : "Dictate")
        style.image = UIImage(systemName: recording ? "waveform" : "mic.fill")
        style.imagePadding = 7; style.cornerStyle = .fixed; style.background.cornerRadius = 13
        style.titleTextAttributesTransformer = UIConfigurationTextAttributesTransformer {
            var attributes = $0; attributes.font = HopFont.uiText(.body, .semibold); return attributes
        }
        style.baseBackgroundColor = UIColor(HopColor.wine); style.baseForegroundColor = UIColor(HopColor.cream)
        control.configuration = style; control.isEnabled = connected
        control.accessibilityHint = "Record with Superwhisper on your Mac"
    }
}
