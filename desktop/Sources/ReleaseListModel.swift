import Foundation

/// 一覧の行の状況。色は同じ意味の状態にまとめ、記号と文字を必ず添える。
enum ReleaseTone: Equatable {
    case preparing, attention, hold, approval, waiting, tested, published

    init(flightState: String, label: String) {
        self = switch flightState {
        case "launched": .published
        case "hold": .hold
        case _ where label.contains("要対応"): .attention
        case "go": .approval
        case "countdown", "reviewing", "confirming": .waiting
        case "hopped", "recorded": .tested
        default: .preparing
        }
    }

    init(progress: StoreProgress) {
        self = switch progress {
        case .published: .published
        case .revision: .attention
        case .processing, .reviewQueue, .inReview, .propagation: .waiting
        case .submission, .approved: .approval
        case .upload: .preparing
        }
    }
}

/// 一覧の別名。この Mac の表示だけに使い、ストアや配信エンジンには渡さない。
struct ReleaseAliases {
    let url: URL
    private(set) var values: [String: String] = [:]

    init(url: URL) {
        self.url = url
        if let data = try? Data(contentsOf: url),
           let saved = try? JSONDecoder().decode([String: String].self, from: data) { values = saved }
    }

    subscript(id: String) -> String? { values[id] }

    /// 空にすると別名を外す。保存できなければ表示も変えない。
    mutating func set(_ alias: String, for id: String) -> Bool {
        var next = values
        let trimmed = alias.trimmingCharacters(in: .whitespacesAndNewlines)
        next[id] = trimmed.isEmpty ? nil : trimmed
        // 読めないファイルは上書きしない。
        if let data = try? Data(contentsOf: url), (try? JSONDecoder().decode([String: String].self, from: data)) == nil { return false }
        guard let data = try? JSONEncoder().encode(next), (try? data.write(to: url, options: .atomic)) != nil else { return false }
        values = next
        return true
    }
}

/// プロジェクトのフォルダからアプリアイコンの画像を探す。読み取りだけで、見つからなければ nil。
enum AppIconFinder {
    private static let skipped: Set<String> = ["node_modules", "build", "Pods", "DerivedData", "vendor", "Carthage"]

    static func find(folder: String, platform: String) -> URL? {
        guard !folder.isEmpty else { return nil }
        let root = URL(fileURLWithPath: folder, isDirectory: true).resolvingSymlinksInPath()
        guard let walker = FileManager.default.enumerator(at: root, includingPropertiesForKeys: [.isDirectoryKey, .fileSizeKey],
                                                          options: [.skipsHiddenFiles]) else { return nil }
        // 小さいほど優先する。同順位なら大きい画像を使う。
        var best: (url: URL, rank: [Int])?
        var visited = 0
        for case let url as URL in walker {
            visited += 1
            if visited > 20_000 { break }
            let name = url.lastPathComponent
            if skipped.contains(name) || walker.level > 9 { walker.skipDescendants(); continue }
            guard ["png", "webp", "jpg", "jpeg"].contains(url.pathExtension.lowercased()),
                  let kind = priority(of: url, platform: platform) else { continue }
            let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            let rank = kind + [walker.level, -size]
            if best.map({ rank.lexicographicallyPrecedes($0.rank) }) ?? true { best = (url, rank) }
        }
        return best?.url
    }

    private static func priority(of url: URL, platform: String) -> [Int]? {
        let name = url.deletingPathExtension().lastPathComponent
        let parts = url.pathComponents
        let parent = parts.dropLast().last ?? ""
        if platform == "android" {
            // デバッグ版のアイコンは使わない。
            guard !parts.contains("debug") else { return nil }
            if name == "ic_launcher-playstore" { return [0] }
            guard parent.hasPrefix("mipmap") else { return nil }
            return name == "ic_launcher" ? [1] : name == "ic_launcher_round" ? [2] : nil
        }
        guard parent.hasSuffix(".appiconset"), !parent.contains("Debug") else { return nil }
        let wanted = platform == "macos" ? "macos" : "ios"
        return [parent == "AppIcon.appiconset" ? 0 : 1, parts.contains(wanted) ? 0 : 1]
    }
}
