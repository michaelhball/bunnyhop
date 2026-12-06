import Foundation

/// Appends the bridge's error output and the companion's own notes to ~/Library/Logs/bunnyhop/companion.log, with
/// the local date and time on each line. Past 1 MB the file becomes companion.log.1, so the log stays small.
final class CompanionLog {
    let url: URL
    private let queue = DispatchQueue(label: "dev.bunnyhop.log")
    private var pending = [UInt8]()
    private static let limit = 1_000_000

    init() {
        let folder = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/bunnyhop")
        url = folder.appendingPathComponent("companion.log")
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    }

    func note(_ text: String) { write(Data((text + "\n").utf8)) }

    func write(_ data: Data) {
        queue.async { [self] in
            pending.append(contentsOf: data)
            var lines = Data()
            while let end = pending.firstIndex(of: 10) {
                let stamp = ISO8601DateFormatter.string(from: Date(), timeZone: .current, formatOptions: [.withInternetDateTime])
                lines.append(Data((stamp + " ").utf8))
                lines.append(contentsOf: pending[...end])
                pending.removeSubrange(...end)
            }
            if !lines.isEmpty { append(lines) }
        }
    }

    private func append(_ data: Data) {
        let files = FileManager.default
        if let size = (try? files.attributesOfItem(atPath: url.path))?[.size] as? Int, size > Self.limit {
            let older = url.appendingPathExtension("1")
            try? files.removeItem(at: older)
            try? files.moveItem(at: url, to: older)
        }
        if !files.fileExists(atPath: url.path) { files.createFile(atPath: url.path, contents: nil) }
        guard let handle = try? FileHandle(forWritingTo: url) else { return }
        defer { try? handle.close() }
        _ = try? handle.seekToEnd()
        try? handle.write(contentsOf: data)
    }
}
