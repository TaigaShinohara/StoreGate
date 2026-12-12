import SwiftUI

/// 版の「現在地」。段階の判定は `delivery/journey.py` が行い、画面は受け取った状態を表示するだけ。
struct Journey: Decodable, Sendable {
    let stages: [Stage]
    let current: String?
    let turn: String?
    let next: Next?

    struct Stage: Decodable, Identifiable, Sendable {
        var id: String { key }
        let key: String
        let title: String
        let state: String
        let owner: String
        /// 現在地より後の段階に残っている要対応の件数。古い出力にはない。
        let attention: Int?

        var flagged: Bool { (attention ?? 0) > 0 && !["current", "waiting", "attention"].contains(state) }

        /// 記号は Mac 案件の工程一覧（`DeliveryConsole`）と揃える。知らない状態は未着手として扱う。
        var symbol: String {
            ["done": "checkmark.circle.fill", "current": "arrow.right.circle.fill", "waiting": "clock",
             "attention": "exclamationmark.circle.fill", "skipped": "minus"][state] ?? "circle.dotted"
        }

        var stateLabel: String {
            ["done": "完了", "current": "今ここ", "waiting": "待ち", "attention": "要対応",
             "skipped": "対象外"][state] ?? "これから"
        }
    }

    /// 次の一手の正本。画面に出すのは中央の「次にすること」だけで、パネルには繰り返さない。
    struct Next: Decodable, Sendable {
        let code: String
        let title: String
        let owner: String?
        let state: String?
        let reason: String?
        let resume_when: String?
        let device: String?
        let category: String?
        let command: [String]?

        /// 工程一覧にない一手（テストの前提確認など）も、同じ形で中央に出せるようにする。
        var step: HandoffStep {
            HandoffStep(code: code, title: title, owner: owner ?? "none", state: state ?? "waiting", reason: reason ?? "",
                        resume_when: resume_when ?? "", device: device, impact: nil, category: category, command: command)
        }
    }

    static func ownerLabel(_ owner: String?) -> String {
        ["ai": "AI", "operator": "配信担当", "tester": "テスター", "owner": "あなた", "store": "ストア"][owner ?? ""] ?? ""
    }

    func place(_ stage: Stage) -> String {
        let place = stage.key == current && !["current", "done"].contains(stage.state) ? "\(stage.stateLabel)・今ここ" : stage.stateLabel
        return stage.flagged ? "\(place)・要対応 \(stage.attention ?? 0)件" : place
    }

    func spoken(_ stage: Stage) -> String {
        let turn = ["done", "skipped"].contains(stage.state) ? "" : Self.ownerLabel(stage.owner)
        return [stage.title, place(stage), turn.isEmpty ? "" : "\(turn)の番"].filter { !$0.isEmpty }.joined(separator: "、")
    }
}

/// パネルに出す実行状況。結果の本文とエラー文は中央の表示が正本で、ここには繰り返さない。
struct JourneyActivity: Equatable {
    enum State: Equatable { case running, finished, failed, notRun }

    let name: String
    let release: String?
    var state = State.running

    init(arguments: [String]) {
        name = Self.name(arguments)
        release = arguments.count > 1 && arguments[1].contains("/") ? arguments[1] : nil
    }

    var text: String {
        switch state {
        case .running: "\(name)を実行中"
        case .finished: "直前の操作: \(name)（処理が終わりました）"
        case .failed: "直前の操作: \(name)（エラーで止まりました）"
        case .notRun: "直前の操作: \(name)（実行していません）"
        }
    }

    /// 配信エンジンのコマンド名を、画面の言葉にする。
    static func name(_ arguments: [String]) -> String {
        let command = arguments.first ?? ""
        if ["submit", "publish"].contains(command) {
            let action = command == "submit" ? "審査送信" : "本番公開"
            if arguments.contains("--approve") || arguments.contains("--use-approval") { return action }
            return arguments.contains("--save-approval") ? "承認の保存" : "\(action)の内容確認"
        }
        if ["resume", "preflight"].contains(command), arguments.contains("--store") { return "ストアの読み取り照会" }
        if command == "resume", arguments.contains(where: { $0.hasPrefix("--device") }) { return "端末の読み取り" }
        if command == "approval-packet", arguments.contains("--baseline") { return "確認票の保存" }
        return [
            "list": "一覧の読み込み", "prepare": "点検・準備", "resume": "自動でできる作業", "preflight": "始める前の確認",
            "approval-packet": "確認票の作成", "intake": "回答の保存", "attest": "確認結果の記録",
            "review-finding": "指摘の確認の記録", "record-readback": "端末の表示の記録",
            "record-test": "テスト結果の保存", "test-link": "テスト参加リンクの保存",
            "register": "アプリ設定の読み込み", "release": "バージョン設定の読み込み", "qa": "登録したテスト",
            "import-qa": "CIのテスト結果の読み込み", "capture": "スクリーンショットの撮影", "draft": "下書きの保存",
            "upload-build": "ビルドのアップロード", "review-draft": "審査の下書き作成", "build": "ビルド",
            "store-status": "審査と公開の状況の照会", "verify-publication": "公開の確認",
        ][command] ?? "処理"
    }
}

struct JourneyRail: View {
    /// 版の名前とビルドは中央の見出しが正本なので、ここには持たない。
    struct Subject {
        let phase: String?
        let journey: Journey?
    }

    let subject: Subject?
    let activity: JourneyActivity?
    let openStage: (String) -> Void
    /// 案件が替わると、クリックした段階の強調を外す。
    var releaseID: String = ""
    @State private var clicked: String?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("現在地").font(.headline).accessibilityAddTraits(.isHeader)
                if let subject {
                    if let phase = subject.phase {
                        Text(phase == "production" ? "本番配信" : "テスト配信").font(.callout)
                    }
                    if let journey = subject.journey {
                        journeyBody(journey)
                    } else {
                        Text("このバージョンの現在地は、まだ読み取れません。").foregroundStyle(Color.subtle)
                            .storeGateCheckID("journey-empty")
                    }
                } else {
                    Text("左の一覧からアプリを選ぶと表示します。").foregroundStyle(Color.subtle)
                }
                if let activity { activityLine(activity) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
        }
        .onChange(of: releaseID) { _, _ in clicked = nil }
        .onChange(of: subject?.phase) { _, _ in clicked = nil }
        .storeGateCheckID("journey-rail")
    }

    @ViewBuilder private func journeyBody(_ journey: Journey) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(journey.stages) { stage in
                Button { clicked = stage.key; openStage(stage.key) } label: { row(stage, in: journey) }
                    .buttonStyle(.plain)
                    .accessibilityLabel(journey.spoken(stage))
                    .accessibilityHint("中央の該当する項目を表示します")
                    .storeGateCheckID("journey-stage-\(stage.key)")
            }
        }
        .animation(reduceMotion ? nil : .easeOut(duration: 0.25),
                   value: journey.stages.map(\.state) + [journey.current ?? ""])
        let turn = Journey.ownerLabel(journey.turn)
        if !turn.isEmpty {
            Text("いまの番: \(turn)").font(.callout.bold()).storeGateCheckID("journey-turn")
        }
    }

    private func row(_ stage: Journey.Stage, in journey: Journey) -> some View {
        let here = stage.key == journey.current
        // 完了した段階は目立たせない。今いる段階が完了表示でも、そこは通常の濃さにする。
        let finished = stage.state == "done" && !here && !stage.flagged
        return HStack(spacing: 8) {
            Image(systemName: stage.flagged ? "exclamationmark.circle" : stage.symbol)
                .foregroundStyle(stage.state == "attention" || stage.flagged ? Color.warning : here ? Color.primary : Color.subtle)
                .frame(width: 18)
            VStack(alignment: .leading, spacing: 1) {
                Text(stage.title).fontWeight(here ? .semibold : .regular)
                    .foregroundStyle(finished ? Color.subtle : Color.primary)
                // まだ先の段階は点線の輪で分かる。同じ言葉を段階の数だけ並べない。
                if here {
                    // 今いる段階は、アプリの主ボタンと同じ緑の札で示す。クリックした項目の青い塗りと混ざらない。
                    Text(journey.place(stage)).font(.footnote.bold()).foregroundStyle(.white)
                        .padding(.horizontal, 10).padding(.vertical, 3)
                        .background(Color.storeGateFill, in: Capsule())
                        .padding(.top, 3)
                } else if journey.place(stage) != "これから" {
                    Text(journey.place(stage)).font(.caption).foregroundStyle(stage.flagged ? Color.warning : Color.subtle)
                }
            }
            Spacer(minLength: 0)
        }
        // 完了した段階は、文字も記号もまとめて薄くする。
        .opacity(finished ? 0.4 : 1)
        .padding(.horizontal, 10)
        .padding(.vertical, 9)
        .background(stage.key == clicked ? Color.accentColor.opacity(0.15) : Color.clear, in: RoundedRectangle(cornerRadius: 6))
        .overlay { if here { RoundedRectangle(cornerRadius: 6).strokeBorder(Color.storeGateFill.opacity(0.8), lineWidth: 1) } }
        .contentShape(Rectangle())
    }

    private func activityLine(_ activity: JourneyActivity) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Divider()
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                if activity.state == .running {
                    ProgressView().controlSize(.small).accessibilityHidden(true)
                } else {
                    Image(systemName: activity.state == .finished ? "info.circle" : "exclamationmark.circle")
                        .foregroundStyle(activity.state == .finished ? Color.subtle : Color.warning)
                        .accessibilityHidden(true)
                }
                Text(activity.text).font(.callout)
            }
            .accessibilityElement(children: .combine)
            .storeGateCheckID(activity.state == .running ? "journey-activity-running" : "journey-activity-result")
        }
    }
}
