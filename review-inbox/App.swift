import AppKit
import ServiceManagement
import SwiftUI
import UserNotifications

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSToolbarDelegate, UNUserNotificationCenterDelegate {
    let inbox = Inbox()
    let display = DisplayPreferences()
    var window: NSWindow!
    var statusItem: NSStatusItem!
    var timer: Timer?
    private let syncItem = NSToolbarItem.Identifier("ReviewInboxSyncStatus")

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.appearance = display.appearance.native
        inbox.center.delegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 940, height: 600),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Review Inbox"
        let toolbar = NSToolbar(identifier: "ReviewInboxToolbar")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        window.toolbar = toolbar
        window.toolbarStyle = .unifiedCompact
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: InboxView(inbox: inbox, display: display))
        if !window.setFrameUsingName("ReviewInboxWindow") { window.center() }
        window.setFrameAutosaveName("ReviewInboxWindow")
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Open Review Inbox", action: #selector(showInbox), keyEquivalent: "0").target = self
        appMenu.addItem(withTitle: "Refresh Inbox", action: #selector(refreshInbox), keyEquivalent: "r").target = self
        let loginItem = appMenu.addItem(withTitle: "Open at Login", action: #selector(toggleLogin(_:)), keyEquivalent: "")
        loginItem.target = self
        loginItem.state = SMAppService.mainApp.status == .enabled ? .on : .off
        appMenu.addItem(withTitle: "Send Test Notification", action: #selector(testNotification), keyEquivalent: "").target = self
        appMenu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit Review Inbox", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let main = NSMenu()
        let menuItem = NSMenuItem()
        main.addItem(menuItem)
        menuItem.submenu = appMenu
        main.addItem(withTitle: "View", action: nil, keyEquivalent: "").submenu = display.makeViewMenu()
        NSApp.mainMenu = main
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        statusItem.button?.image = NSImage(systemSymbolName: "tray.full", accessibilityDescription: "Review Inbox")
        statusItem.menu = appMenu.copy() as? NSMenu
        showInbox()
        Task {
            async let first: Void = inbox.refresh()
            await inbox.notifications(prompt: true)
            await first
        }
        timer = Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.inbox.refresh() }
        }
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(woke),
            name: NSWorkspace.didWakeNotification, object: nil)
    }
    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [.flexibleSpace, syncItem]
    }

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [.flexibleSpace, syncItem]
    }

    func toolbar(_ toolbar: NSToolbar, itemForItemIdentifier identifier: NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        guard identifier == syncItem else { return nil }
        let item = NSToolbarItem(itemIdentifier: identifier)
        item.label = "Inbox sync"
        item.autovalidates = false
        item.view = NSHostingView(rootView: SyncStatus(inbox: inbox, display: display))
        return item
    }

    @objc func refreshInbox() { Task { await inbox.refresh() } }

    @objc func woke() { Task { await inbox.refresh() } }
    @objc func toggleLogin(_ sender: NSMenuItem) {
        Task {
            do {
                if SMAppService.mainApp.status == .enabled { try await SMAppService.mainApp.unregister() }
                else { try SMAppService.mainApp.register() }
                let state: NSControl.StateValue = SMAppService.mainApp.status == .enabled ? .on : .off
                for menu in [NSApp.mainMenu?.items.first?.submenu, statusItem.menu] {
                    menu?.item(withTitle: "Open at Login")?.state = state
                }
                if SMAppService.mainApp.status == .requiresApproval { SMAppService.openSystemSettingsLoginItems() }
            } catch { inbox.error = error.localizedDescription; showInbox() }
        }
    }
    @objc func testNotification() {
        Task {
            await inbox.notifications(prompt: true)
            guard inbox.authorization == .authorized || inbox.authorization == .provisional else {
                inbox.notice = "Enable notifications in System Settings to receive a test."
                showInbox()
                return
            }
            let content = UNMutableNotificationContent()
            content.title = "Review Inbox test"
            if let item = inbox.detail {
                content.body = "#\(item.number) · \(item.title)"
                content.userInfo = ["id": item.id]
            } else { content.body = "Your Mac can receive review notifications." }
            content.sound = .default
            do {
                try await inbox.center.add(UNNotificationRequest(identifier: "test-alert", content: content, trigger: nil))
                inbox.notice = "macOS accepted the test notification."
            }
            catch { inbox.error = error.localizedDescription }
        }
    }
    @objc func showInbox() {
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        showInbox()
        return true
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler handler: @escaping (UNNotificationPresentationOptions) -> Void) {
        handler([.banner, .list, .sound])
    }
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler handler: @escaping () -> Void) {
        let id = response.notification.request.content.userInfo["id"] as? Int
        Task { @MainActor in
            if let id { self.inbox.open(id) }
            self.showInbox()
            await self.inbox.refresh()
        }
        handler()
    }
}

private struct SyncStatus: View {
    @ObservedObject var inbox: Inbox
    @ObservedObject var display: DisplayPreferences

    var body: some View {
        HStack(spacing: 7) {
            Image(systemName: "server.rack").accessibilityHidden(true)
            if let date = inbox.cache.lastSync {
                Text("oai · Synced \(date.formatted(date: .omitted, time: .shortened))")
            } else {
                Text("oai")
            }
            Button { Task { await inbox.refresh() } } label: {
                if inbox.busy { ProgressView().controlSize(.small) }
                else { Image(systemName: "arrow.clockwise") }
            }
            .buttonStyle(.plain).disabled(inbox.busy).help("Refresh inbox (⌘R)")
            .accessibilityLabel(inbox.busy ? "Syncing" : "Refresh inbox")
        }
        .font(display.textSize.metaFont).foregroundStyle(InboxInk.muted)
        .padding(.horizontal, 4).fixedSize()
    }
}

@main struct ReviewInboxApp {
    @MainActor static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { app.run() }
    }
}
