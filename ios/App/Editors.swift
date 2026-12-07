import SwiftUI

struct NameEditor: View {
    let title: String
    let prompt: String
    let keyboard: UIKeyboardType
    let save: (String) async throws -> Void
    @State private var draft: String
    @State private var problem = ""
    @State private var saving = false
    @FocusState private var focused: Bool
    @Environment(\.dismiss) private var dismiss

    init(title: String, initial: String, prompt: String = "Name", keyboard: UIKeyboardType = .default,
         save: @escaping (String) async throws -> Void) {
        self.title = title; self.prompt = prompt; self.keyboard = keyboard
        self.save = save; _draft = State(initialValue: initial)
    }

    var body: some View {
        NavigationView {
            Form {
                Section {
                    TextField(prompt, text: $draft).focused($focused).keyboardType(keyboard)
                        .textInputAutocapitalization(keyboard == .URL ? .never : .sentences)
                        .disableAutocorrection(keyboard == .URL)
                        .submitLabel(.done).onSubmit(submit).disabled(saving)
                    if !problem.isEmpty { Text(problem).font(HopFont.text(.footnote)).foregroundColor(.orange) }
                }
            }
            .navigationTitle(title).navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() }.disabled(saving) }
                ToolbarItem(placement: .confirmationAction) { Button(saving ? "Saving…" : "Save", action: submit).disabled(saving) }
            }
            .onAppear { focused = true }
        }.navigationViewStyle(.stack).interactiveDismissDisabled(saving)
    }
    private func submit() {
        guard !saving else { return }
        let value = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { problem = "Enter a value to save."; focused = true; return }
        saving = true; problem = ""
        Task {
            do { try await save(value) }
            catch { problem = describe(error); focused = true }
            saving = false
        }
    }
}

struct NewPageView: View {
    @ObservedObject var store: DeckStore
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var live = false
    @State private var choosingFor: UUID?
    @FocusState private var typing: Bool
    private var value: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    var body: some View {
        NavigationView {
            if let choosingFor {
                SourcePicker(store: store, current: TmuxSource(), acceptSole: true) {
                    store.setSource(choosingFor, $0); dismiss()
                }
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } } }
            } else {
                Form {
                    TextField("Page name", text: $name).focused($typing).submitLabel(.done).onSubmit(add)
                    Section {
                        Toggle("Live tmux windows", isOn: $live)
                    } footer: { Text("Live pages follow a tmux session. You can add individual buttons to any page.") }
                }.navigationTitle("Add a page").navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                    ToolbarItem(placement: .confirmationAction) { Button("Add", action: add).disabled(value.isEmpty) }
                }
                .onAppear { typing = true }
            }
        }.navigationViewStyle(.stack)
    }
    private func add() {
        guard !value.isEmpty else { return }
        guard choosingFor == nil else { return }
        typing = false; store.addPage(value, live: live)
        if live && store.connected { choosingFor = store.layout.selected }
        else { dismiss() }
    }
}
