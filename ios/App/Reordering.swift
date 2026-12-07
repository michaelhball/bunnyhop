import SwiftUI
import UIKit

/// What a long press drags on the deck: a page tab, or a button on a page.
enum DeckDrag: Equatable {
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

/// Tap, hold, and drag handling for a deck item. A hold without moving opens the item's actions, and a drag onto
/// another item of the same kind moves it there.
struct DeckTouchTarget: UIViewRepresentable {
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

/// Makes a page tab or button tappable, movable by dragging or by the accessibility actions, and editable.
struct ReorderTarget<Actions: View>: ViewModifier {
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
