import AppKit
import Combine
import ServiceManagement
import SwiftUI
import UserNotifications

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, NSToolbarDelegate, UNUserNotificationCenterDelegate {
    let inbox = Inbox()
    let display = DisplayPreferences()
    var window: NSWindow!
    var statusItem: NSStatusItem!
    var timer: Timer?
    private var settingsWindow: NSWindow?
    private var pendingCountObserver: AnyCancellable?
    private let settings = SettingsActions()
    private let syncItem = NSToolbarItem.Identifier("ReviewInboxSyncStatus")

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.appearance = display.appearance.native
        inbox.center.delegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 940, height: 600),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Review Inbox"
        window.delegate = self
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
        appMenu.addItem(withTitle: "Settings…", action: #selector(showSettings), keyEquivalent: ",").target = self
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
        main.addItem(withTitle: "Edit", action: nil, keyEquivalent: "").submenu = makeEditMenu()
        main.addItem(withTitle: "View", action: nil, keyEquivalent: "").submenu = display.makeViewMenu()
        NSApp.mainMenu = main
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.image = NSImage(systemSymbolName: "tray.full", accessibilityDescription: "Review Inbox")
        statusItem.button?.imagePosition = .imageLeft
        statusItem.menu = appMenu.copy() as? NSMenu
        pendingCountObserver = inbox.$cache
            .map(\.pendingCount)
            .removeDuplicates()
            .sink { [weak self] count in
                self?.updatePendingCount(count)
            }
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

    private func updatePendingCount(_ count: Int) {
        let label = "Review Inbox, \(count) pending PR\(count == 1 ? "" : "s")"
        statusItem.button?.title = count.formatted()
        statusItem.button?.toolTip = label
        statusItem.button?.setAccessibilityLabel(label)
    }

    private func makeEditMenu() -> NSMenu {
        let edit = NSMenu(title: "Edit")
        // With no explicit target, AppKit sends these actions to the focused editor.
        edit.addItem(withTitle: "Undo", action: NSSelectorFromString("undo:"), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: NSSelectorFromString("redo:"), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        return edit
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
        setLogin(SMAppService.mainApp.status != .enabled)
    }

    private func setLogin(_ enabled: Bool) {
        guard !settings.changingLogin else { return }
        settings.changingLogin = true
        settings.loginMessage = nil
        Task {
            do {
                if enabled { try SMAppService.mainApp.register() }
                else { try await SMAppService.mainApp.unregister() }
                if SMAppService.mainApp.status == .requiresApproval {
                    settings.loginMessage = "Approve Review Inbox in Login Items."
                    SMAppService.openSystemSettingsLoginItems()
                }
            } catch {
                settings.loginMessage = error.localizedDescription
                if settingsWindow?.isVisible != true { inbox.error = error.localizedDescription }
            }
            updateLoginState()
            settings.changingLogin = false
        }
    }

    private func updateLoginState() {
        settings.openAtLogin = SMAppService.mainApp.status == .enabled
        for menu in [NSApp.mainMenu?.items.first?.submenu, statusItem.menu] {
            menu?.item(withTitle: "Open at Login")?.state = settings.openAtLogin ? .on : .off
        }
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        if statusItem != nil { updateLoginState() }
    }

    @objc func testNotification() {
        guard !settings.testingNotification else { return }
        settings.testingNotification = true
        settings.notificationMessage = nil
        Task {
            defer { settings.testingNotification = false }
            await inbox.notifications(prompt: true)
            guard inbox.authorization == .authorized || inbox.authorization == .provisional else {
                publishTestStatus("Enable notifications in System Settings to receive a test.")
                return
            }
            let content = UNMutableNotificationContent()
            content.title = "Review Inbox test"
            if let item = inbox.detail {
                content.body = "#\(item.number) · \(item.title)"
                content.userInfo = ["id": item.id, "watcher": inbox.location.namespace]
            } else { content.body = "Your Mac can receive review notifications." }
            content.sound = .default
            do {
                let id = "test-alert"
                inbox.center.removeDeliveredNotifications(withIdentifiers: [id])
                let sentAt = Date()
                try await inbox.center.add(UNNotificationRequest(identifier: id, content: content, trigger: nil))
                for _ in 0..<10 {
                    if await inbox.center.deliveredNotifications().contains(where: {
                        $0.request.identifier == id && $0.date >= sentAt
                    }) {
                        publishTestStatus("Delivered. Check Notification Center for the test.")
                        return
                    }
                    try await Task.sleep(nanoseconds: 300_000_000)
                }
                publishTestStatus("macOS accepted the test, but delivery could not be confirmed. Check Notification Settings and Focus.")
            }
            catch { publishTestStatus(error.localizedDescription) }
        }
    }

    private func publishTestStatus(_ message: String) {
        settings.notificationMessage = message
        if settingsWindow?.isVisible != true { inbox.notice = message }
    }

    @objc func showSettings() {
        if settingsWindow == nil {
            let panel = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 690, height: 560),
                                 styleMask: [.titled, .closable, .resizable],
                                 backing: .buffered, defer: false)
            panel.title = "Review Inbox Settings"
            panel.isReleasedWhenClosed = false
            panel.contentView = NSHostingView(rootView: SettingsView(
                inbox: inbox, display: display, actions: settings,
                setLogin: { [weak self] in self?.setLogin($0) },
                testNotification: { [weak self] in self?.testNotification() }
            ))
            if !panel.setFrameUsingName("ReviewInboxSettingsWindow") { panel.center() }
            panel.setFrameAutosaveName("ReviewInboxSettingsWindow")
            settingsWindow = panel
        }
        updateLoginState()
        settings.refreshID += 1
        NSApp.activate(ignoringOtherApps: true)
        settingsWindow?.makeKeyAndOrderFront(nil)
    }
    @objc func showInbox() {
        if NSApp.activationPolicy() != .regular { NSApp.setActivationPolicy(.regular) }
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }
    func windowWillClose(_ notification: Notification) {
        guard notification.object as? NSWindow === window else { return }
        // Let AppKit finish closing the window before changing activation policy.
        Task { @MainActor in
            if !window.isVisible { NSApp.setActivationPolicy(.accessory) }
        }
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
        let watcher = response.notification.request.content.userInfo["watcher"] as? String ?? ""
        Task { @MainActor in
            if let id, watcher == self.inbox.location.namespace { self.inbox.open(id) }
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
                Text("\(inbox.location.host) · Synced \(date.formatted(date: .omitted, time: .shortened))")
            } else {
                Text(inbox.location.host)
            }
            Button { Task { await inbox.refresh() } } label: {
                ZStack {
                    Image(systemName: "arrow.clockwise").opacity(inbox.syncing ? 0 : 1)
                    if inbox.syncing { ProgressView().controlSize(.small) }
                }
            }
            .buttonStyle(.plain).disabled(inbox.busy).help("Refresh inbox (⌘R)")
            .accessibilityLabel(inbox.syncing ? "Syncing inbox" : "Refresh inbox")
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
