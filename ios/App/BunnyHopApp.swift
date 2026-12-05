import SwiftUI

@main
struct BunnyHopApp: App {
    @StateObject private var store = DeckStore()
    @Environment(\.scenePhase) private var phase

    init() { HopFont.styleNavigationBars() }

    var body: some Scene {
        WindowGroup {
            DeckView(store: store)
                .preferredColorScheme(.dark)
                .tint(HopColor.cream)
                .toggleStyle(SwitchToggleStyle(tint: HopColor.wine))
                .font(HopFont.text(.body))
                .onAppear { store.setActive(phase == .active) }
                .onChange(of: phase) { store.setActive($0 == .active) }
        }
    }
}
