import AppKit
import SwiftUI

enum InboxAppearance: String, CaseIterable {
    case system = "System", light = "Light", dark = "Dark"

    var native: NSAppearance? {
        switch self {
        case .system: return nil
        case .light: return NSAppearance(named: .aqua)
        case .dark: return NSAppearance(named: .darkAqua)
        }
    }
}

enum InboxTextSize: Int, CaseIterable {
    case small, medium, large, extraLarge

    var label: String {
        switch self {
        case .small: return "Small"
        case .medium: return "Medium"
        case .large: return "Large"
        case .extraLarge: return "Extra Large"
        }
    }

    // Reading text grows most. Navigation and headings have a smaller step
    // so the split view remains useful at the largest setting.
    private func font(_ points: CGFloat, step: CGFloat, weight: Font.Weight = .regular) -> Font {
        .system(size: points + CGFloat(rawValue) * step, weight: weight)
    }

    var titleFont: Font { font(26, step: 2.5, weight: .semibold) }
    var bodyFont: Font { font(13, step: 3.25) }
    var rowFont: Font { font(13, step: 2.5, weight: .medium) }
    var headingFont: Font { font(14, step: 2.5, weight: .semibold) }
    var controlFont: Font { font(12, step: 2, weight: .medium) }
    var metaFont: Font { font(11, step: 1.75) }
}

@MainActor
final class DisplayPreferences: NSObject, ObservableObject, NSMenuItemValidation {
    private let defaults: UserDefaults
    @Published private(set) var appearance: InboxAppearance
    @Published private(set) var textSize: InboxTextSize

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        appearance = InboxAppearance(rawValue: defaults.string(forKey: "DisplayAppearance") ?? "") ?? .system
        textSize = InboxTextSize(rawValue: defaults.integer(forKey: "InboxTextSize")) ?? .small
        super.init()
    }

    func makeViewMenu() -> NSMenu {
        let view = NSMenu(title: "View")
        let appearances = NSMenu(title: "Appearance")
        view.addItem(withTitle: appearances.title, action: nil, keyEquivalent: "").submenu = appearances
        for choice in InboxAppearance.allCases {
            let item = appearances.addItem(withTitle: choice.rawValue, action: #selector(chooseAppearance(_:)), keyEquivalent: "")
            item.target = self
        }
        let sizes = NSMenu(title: "Text Size")
        view.addItem(withTitle: sizes.title, action: nil, keyEquivalent: "").submenu = sizes
        for size in InboxTextSize.allCases {
            let item = sizes.addItem(withTitle: size.label, action: #selector(chooseSize(_:)), keyEquivalent: "")
            item.target = self
            item.tag = size.rawValue
        }
        view.addItem(.separator())
        for (label, key, step) in [("Increase Text Size", "+", 1), ("Decrease Text Size", "-", -1)] {
            let item = view.addItem(withTitle: label, action: #selector(stepSize(_:)), keyEquivalent: key)
            item.target = self
            item.tag = step
        }
        // Also accept Command-= on keyboard layouts where "+" requires Shift.
        let equal = view.addItem(withTitle: "Increase Text Size", action: #selector(stepSize(_:)), keyEquivalent: "=")
        equal.target = self
        equal.tag = 1
        equal.isHidden = true
        equal.allowsKeyEquivalentWhenHidden = true
        return view
    }

    @objc private func chooseAppearance(_ sender: NSMenuItem) {
        guard let value = InboxAppearance(rawValue: sender.title) else { return }
        setAppearance(value)
    }

    func setAppearance(_ value: InboxAppearance) {
        appearance = value
        defaults.set(value.rawValue, forKey: "DisplayAppearance")
        NSApp.appearance = value.native
    }

    func setSize(_ value: InboxTextSize?) {
        guard let value else { return }
        textSize = value
        defaults.set(value.rawValue, forKey: "InboxTextSize")
    }

    @objc private func chooseSize(_ sender: NSMenuItem) { setSize(InboxTextSize(rawValue: sender.tag)) }
    @objc private func stepSize(_ sender: NSMenuItem) { setSize(InboxTextSize(rawValue: textSize.rawValue + sender.tag)) }

    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        switch menuItem.action {
        case #selector(chooseAppearance(_:)):
            menuItem.state = menuItem.title == appearance.rawValue ? .on : .off
        case #selector(chooseSize(_:)):
            menuItem.state = menuItem.tag == textSize.rawValue ? .on : .off
        case #selector(stepSize(_:)):
            return InboxTextSize(rawValue: textSize.rawValue + menuItem.tag) != nil
        default: break
        }
        return true
    }
}
