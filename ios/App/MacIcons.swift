import CryptoKit
import ImageIO
import UIKit

/// The Mac app icons the tiles show. Each icon is cached in memory and on disk for the paired Mac, and read from the
/// Mac while connected when neither cache has it. Reset drops the icons and the reads of the Mac before.
@MainActor
final class MacIcons {
    private let memory = NSCache<NSString, UIImage>()
    private var loads: [String: Task<UIImage?, Never>] = [:]
    private var generation = 0

    init() { memory.countLimit = 64 }

    func reset() {
        generation += 1
        for load in loads.values { load.cancel() }
        loads.removeAll()
        memory.removeAllObjects()
    }

    func icon(for app: String, from connection: MacConnection, connected: Bool) async -> UIImage? {
        if let image = memory.object(forKey: app as NSString) { return image }
        let id = generation
        let files = MacIconFiles.shared, fingerprint = connection.identityFingerprint
        if !connected {
            guard let data = await files.read(app, fingerprint: fingerprint), id == generation, let image = Self.decodeIcon(data) else { return nil }
            memory.setObject(image, forKey: app as NSString); return image
        }
        if let load = loads[app] {
            let image = await load.value
            return id == generation ? image : nil
        }
        let load = Task { () -> UIImage? in
            if let data = await files.read(app, fingerprint: fingerprint), let image = Self.decodeIcon(data) { return image }
            guard !Task.isCancelled else { return nil }
            guard let result = try? await connection.request("/icons/" + app), let png = result["png"] as? String,
                  png.utf8.count <= 90_000, let bytes = Data(base64Encoded: png), let image = Self.decodeIcon(bytes) else { return nil }
            await files.write(bytes, app: app, fingerprint: fingerprint)
            return image
        }
        loads[app] = load
        let image = await load.value
        guard id == generation else { return nil }
        loads[app] = nil
        if let image { memory.setObject(image, forKey: app as NSString) }
        return image
    }
    private static func decodeIcon(_ bytes: Data) -> UIImage? {
        guard bytes.count <= 65_536,
              let src = CGImageSourceCreateWithData(bytes as CFData, nil), CGImageSourceGetType(src) as String? == "public.png",
              let spec = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
              spec[kCGImagePropertyPixelWidth] as? Int == 96, spec[kCGImagePropertyPixelHeight] as? Int == 96,
              let image = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
        return UIImage(cgImage: image)
    }
}

private actor MacIconFiles {
    static let shared = MacIconFiles()
    private let directory = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?.appendingPathComponent("MacIcons", isDirectory: true)
    private func file(_ app: String, _ fingerprint: String) -> URL? {
        let digest = SHA256.hash(data: Data((fingerprint + "/" + app).utf8))
        return directory?.appendingPathComponent(digest.map { String(format: "%02x", $0) }.joined())
    }
    func read(_ app: String, fingerprint: String) -> Data? {
        guard let url = file(app, fingerprint), let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize,
              (1...65_536).contains(size) else { return nil }
        return try? Data(contentsOf: url)
    }
    func write(_ data: Data, app: String, fingerprint: String) {
        guard let directory, let url = file(app, fingerprint) else { return }
        let manager = FileManager.default
        do {
            try manager.createDirectory(at: directory, withIntermediateDirectories: true)
            try data.write(to: url, options: [.atomic, .completeFileProtection])
            let files = try manager.contentsOfDirectory(at: directory, includingPropertiesForKeys: [.contentModificationDateKey], options: .skipsHiddenFiles)
            if files.count > 96 {
                let oldest = files.sorted {
                    ((try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast) <
                    ((try? $1.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast)
                }
                for stale in oldest.prefix(files.count - 96) { try? manager.removeItem(at: stale) }
            }
        } catch { /* The in-memory icon is still available when disk caching is unavailable. */ }
    }
}
