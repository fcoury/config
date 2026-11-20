import SwiftUI

// Resolve colors against the current window appearance, including a user override.
enum InboxInk {
    static let paper = adaptive(0xFEFDFB, 0x212223)
    static let sidebar = adaptive(0xF4F3F0, 0x292A2B)
    static let surface = adaptive(0xFAF9F7, 0x252627)
    static let ink = adaptive(0x242526, 0xEEEFED)
    static let muted = adaptive(0x616460, 0xB6B9B5)
    static let rule = adaptive(0xDEDED9, 0x454744)
    static let accent = adaptive(0x325587, 0xB6CBEF)
    static let selection = adaptive(0xE0E8F5, 0x353F50)
    static let action = accent
    static let actionText = adaptive(0xFFFFFF, 0x172537)
    static let success = adaptive(0x3B7153, 0xA2D2AD)
    static let warning = adaptive(0x955D1C, 0xEDC084)
    static let failure = adaptive(0xA23F3F, 0xEEB2AB)

    private static func adaptive(_ light: Int, _ dark: Int) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let rgb = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light
            return NSColor(srgbRed: CGFloat((rgb >> 16) & 255) / 255,
                           green: CGFloat((rgb >> 8) & 255) / 255,
                           blue: CGFloat(rgb & 255) / 255, alpha: 1)
        })
    }
}

struct InboxButtonStyle: ButtonStyle {
    var prominent = false
    var compact = false
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .padding(.horizontal, compact ? 9 : 12).padding(.vertical, compact ? 5 : 8)
            .foregroundStyle(prominent ? InboxInk.actionText : InboxInk.ink)
            .background(prominent ? InboxInk.action : InboxInk.surface, in: RoundedRectangle(cornerRadius: 7))
            .overlay {
                if !prominent { RoundedRectangle(cornerRadius: 7).strokeBorder(InboxInk.rule) }
            }
            .opacity(enabled ? (configuration.isPressed ? 0.72 : 1) : 0.55)
            .contentShape(Rectangle())
    }
}

struct Hairline: View {
    var body: some View { Rectangle().fill(InboxInk.rule).frame(height: 1) }
}

struct ActivityLabel: View {
    let title: String

    init(_ title: String) { self.title = title }

    var body: some View {
        HStack(spacing: 6) {
            ProgressView().controlSize(.small).accessibilityHidden(true)
            Text(title)
        }
        .foregroundStyle(InboxInk.muted)
        .accessibilityElement(children: .combine)
    }
}
