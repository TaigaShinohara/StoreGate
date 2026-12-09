import AppKit
import SwiftUI

extension ReleaseTone {
    var color: Color {
        switch self {
        case .preparing: .gray
        case .attention: .orange
        case .hold: .red
        case .approval: .purple
        case .waiting: .blue
        case .tested: .teal
        case .published: .green
        }
    }
}

/// 配信案件の一覧の1行。アイコン、名前（別名があれば別名）、対象、状況。
struct ReleaseRow: View {
    let name: String
    let detail: String
    let icon: NSImage?
    let status: (label: String, symbol: String, tone: ReleaseTone)

    var body: some View {
        HStack(spacing: 10) {
            Group {
                if let icon {
                    Image(nsImage: icon).resizable().interpolation(.high)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                } else {
                    // 仮アイコン。点線の枠と頭文字で、本物のアイコンではないと分かるようにする。
                    RoundedRectangle(cornerRadius: 8).fill(.quaternary)
                        .overlay(RoundedRectangle(cornerRadius: 8)
                            .strokeBorder(.tertiary, style: StrokeStyle(lineWidth: 1, dash: [3, 3])))
                        .overlay(Text(name.prefix(1).uppercased()).font(.headline).foregroundStyle(Color.subtle))
                }
            }
            .frame(width: 36, height: 36)
            .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(name).font(.headline).lineLimit(2)
                Text(detail).font(.caption).foregroundStyle(Color.subtle)
                HStack(spacing: 4) {
                    Image(systemName: status.symbol).foregroundStyle(status.tone.color)
                    Text(status.label)
                }
                .font(.caption.weight(.medium))
                .padding(.horizontal, 7)
                .padding(.vertical, 2)
                .background(status.tone.color.opacity(0.2), in: Capsule())
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

/// 別名を付けるシート。
struct AliasSheet: View {
    let original: String
    let save: (String) -> Bool
    @State var alias: String
    @State private var failed = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("別名を付ける").font(.title2.bold())
            TextField(original, text: $alias).onSubmit(commit)
            Text("このMacの一覧だけで使います。空にすると元の名前に戻ります。")
                .font(.callout).foregroundStyle(Color.subtle)
            if failed { Text("別名を保存できませんでした。保存先を確認してください。").foregroundStyle(Color.danger) }
            HStack {
                Spacer()
                Button("キャンセル", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存", action: commit).buttonStyle(.borderedProminent).tint(.storeGateFill).keyboardShortcut(.defaultAction)
            }
        }
        .padding(22)
        .frame(width: 420)
    }

    private func commit() {
        if save(alias) { dismiss() } else { failed = true }
    }
}
