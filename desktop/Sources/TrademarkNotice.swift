import Foundation

// 各ストアの名称は文字で参照するだけで、公式のロゴ・バッジ・アイコンは使わない。
// 根拠: Appleの商標ガイドライン（名称の参照と帰属表示）、Google Play のブランドガイド。
enum TrademarkNotice {
    static let text = """
    App Store、Mac App Store は Apple Inc. のサービスマークです。
    Google Play は Google LLC の商標です。
    StoreGate は独立したアプリで、Apple Inc. と Google LLC の提供・承認・後援を受けていません。
    """
}
