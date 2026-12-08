import Foundation

@main
struct ReleaseListChecks {
    static func main() throws {
        func check(_ condition: Bool, _ message: String) {
            if !condition { print("失敗: \(message)"); exit(1) }
        }
        let manager = FileManager.default
        let root = manager.temporaryDirectory.appendingPathComponent("release-list-\(UUID().uuidString)")
        defer { try? manager.removeItem(at: root) }
        func put(_ path: String, bytes: Int) throws {
            let url = root.appendingPathComponent(path)
            try manager.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(count: bytes).write(to: url)
        }
        func found(_ platform: String) -> String? {
            AppIconFinder.find(folder: root.path, platform: platform).map { $0.pathComponents.suffix(3).joined(separator: "/") }
        }
        try manager.createDirectory(at: root, withIntermediateDirectories: true)
        check(found("ios") == nil && found("android") == nil, "画像がなければ仮アイコン")
        try put("ios/Runner/Assets.xcassets/AppIcon.appiconset/small.png", bytes: 1)
        try put("ios/Runner/Assets.xcassets/AppIcon.appiconset/large.png", bytes: 9)
        try put("ios/Runner/Assets.xcassets/AppIconDebug.appiconset/debug.png", bytes: 99)
        try put("macos/Runner/Assets.xcassets/AppIcon.appiconset/mac.png", bytes: 5)
        try put("android/app/src/debug/res/mipmap-xxxhdpi/ic_launcher.png", bytes: 99)
        try put("android/app/src/main/res/mipmap-mdpi/ic_launcher.png", bytes: 2)
        try put("android/app/src/main/res/mipmap-xxxhdpi/ic_launcher.png", bytes: 8)
        check(found("ios") == "Assets.xcassets/AppIcon.appiconset/large.png", "iOS のアイコン \(found("ios") ?? "-")")
        check(found("macos") == "Assets.xcassets/AppIcon.appiconset/mac.png", "Mac のアイコン")
        check(found("android") == "res/mipmap-xxxhdpi/ic_launcher.png", "Android のアイコン \(found("android") ?? "-")")

        let file = root.appendingPathComponent("list-aliases.json")
        var aliases = ReleaseAliases(url: file)
        check(aliases.set("  本命  ", for: "a") && ReleaseAliases(url: file)["a"] == "本命", "別名の保存と読み直し")
        check(aliases.set("", for: "a") && ReleaseAliases(url: file)["a"] == nil, "空で別名を外す")
        try Data("broken".utf8).write(to: file)
        check(!aliases.set("x", for: "a"), "壊れた保存は上書きしない")

        check(ReleaseTone(flightState: "hold", label: "ホールド") == .hold, "ホールド")
        check(ReleaseTone(flightState: "preparing", label: "準備中・要対応") == .attention, "要対応")
        check(ReleaseTone(flightState: "preparing", label: "準備中") == .preparing, "準備中")
        check(ReleaseTone(flightState: "launched", label: "打ち上げ成功") == .published, "公開")
        check(ReleaseTone(progress: .inReview) == .waiting && ReleaseTone(progress: .revision) == .attention, "Mac の段階")
        print("Release list checks passed.")
    }
}
