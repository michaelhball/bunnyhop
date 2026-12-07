import SwiftUI
import UIKit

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
struct DictateControl: UIViewRepresentable {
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
