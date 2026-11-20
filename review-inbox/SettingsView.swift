import SwiftUI

@MainActor
final class SettingsActions: ObservableObject {
    @Published var openAtLogin = false
    @Published var changingLogin = false
    @Published var loginMessage: String?
    @Published var testingNotification = false
    @Published var notificationMessage: String?
    @Published var refreshID = 0
}

struct SettingsView: View {
    @ObservedObject var inbox: Inbox
    @ObservedObject var display: DisplayPreferences
    @ObservedObject var actions: SettingsActions
    let setLogin: (Bool) -> Void
    let testNotification: () -> Void

    var body: some View {
        GeometryReader { geometry in
            ScrollView {
                VStack(spacing: 0) {
                    if geometry.size.width >= 640 {
                        HStack(alignment: .top, spacing: 0) {
                            preferences.frame(width: geometry.size.width * 0.52)
                            preview.frame(maxWidth: .infinity)
                        }
                        .background(alignment: .trailing) {
                            InboxInk.sidebar.frame(width: geometry.size.width * 0.48)
                        }
                    } else {
                        VStack(spacing: 0) { preferences; Hairline(); preview }
                    }
                    Hairline()
                    WatcherSettings(inbox: inbox, refreshID: actions.refreshID).padding(20)
                }.frame(maxWidth: .infinity)
            }
        }
        .foregroundStyle(InboxInk.ink)
        .background(InboxInk.paper)
        .frame(minWidth: 540, minHeight: 440)
    }

    private var preferences: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("Display", systemImage: "display").font(.headline)
            VStack(alignment: .leading, spacing: 5) {
                Text("Appearance").fontWeight(.medium)
                Picker("Appearance", selection: Binding(get: { display.appearance }, set: display.setAppearance)) {
                    ForEach(InboxAppearance.allCases, id: \.self) { Text($0.rawValue) }
                }.pickerStyle(.segmented).controlSize(.small).labelsHidden()
                if display.appearance == .system {
                    Text("Follows your Mac’s appearance.").font(.caption).foregroundStyle(InboxInk.muted)
                }
            }
            VStack(alignment: .leading, spacing: 5) {
                Text("Inbox text size").fontWeight(.medium)
                Picker("Inbox text size", selection: Binding(get: { display.textSize }, set: { display.setSize($0) })) {
                    ForEach(InboxTextSize.allCases, id: \.self) { Text($0.label) }
                }.pickerStyle(.segmented).controlSize(.small).labelsHidden()
            }
            Hairline().padding(.vertical, 3)
            Label("On this Mac", systemImage: "laptopcomputer").font(.headline)
            HStack {
                Toggle("Open at login", isOn: Binding(get: { actions.openAtLogin }, set: setLogin))
                    .toggleStyle(.switch).controlSize(.small).disabled(actions.changingLogin)
                if actions.changingLogin {
                    ProgressView().controlSize(.small).accessibilityLabel("Updating login setting")
                }
            }
            if let message = actions.loginMessage {
                Text(message).font(.caption).foregroundStyle(InboxInk.warning)
            }
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Review notifications").fontWeight(.medium)
                    Text("Managed in macOS System Settings.").font(.caption).foregroundStyle(InboxInk.muted)
                }
                Spacer(minLength: 6)
                Button(action: testNotification) {
                    if actions.testingNotification { ActivityLabel("Sending…") }
                    else { Text("Send test") }
                }.disabled(actions.testingNotification)
            }
            Button("Open Notification Settings…") {
                if let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") {
                    NSWorkspace.shared.open(url)
                }
            }
            if let message = actions.notificationMessage {
                Text(message).font(.caption).foregroundStyle(InboxInk.muted)
            }
        }.padding(20)
    }

    private var preview: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Inbox preview").font(.headline)
            VStack(alignment: .leading, spacing: 0) {
                Label("Review Inbox", systemImage: "tray").font(.caption.weight(.semibold))
                    .frame(maxWidth: .infinity, alignment: .leading).padding(8).background(InboxInk.sidebar)
                Hairline()
                VStack(alignment: .leading, spacing: 5) {
                    Text("Fix terminal scrolling").font(display.textSize.rowFont)
                    Text("#1842 · 2 findings").font(display.textSize.metaFont).foregroundStyle(InboxInk.muted)
                }
                .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                .background(InboxInk.selection, in: RoundedRectangle(cornerRadius: 5))
                .padding(6)
                Label("2 smoke checks passed", systemImage: "checkmark.circle")
                    .font(display.textSize.bodyFont).foregroundStyle(InboxInk.success).padding(8)
            }
            .background(InboxInk.paper, in: RoundedRectangle(cornerRadius: 7))
            .clipShape(RoundedRectangle(cornerRadius: 7))
            .overlay { RoundedRectangle(cornerRadius: 7).strokeBorder(InboxInk.rule) }
        }
        .padding(20).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(InboxInk.sidebar)
    }
}

private struct WatcherSettings: View {
    @ObservedObject var inbox: Inbox
    let refreshID: Int
    @State private var host = ""
    @State private var directory = ""
    @State private var running: Bool?
    @State private var activity: String?
    @State private var problem: String?

    private var target: WatcherLocation {
        WatcherLocation(host: host.trimmingCharacters(in: .whitespacesAndNewlines),
                        directory: directory.trimmingCharacters(in: .whitespacesAndNewlines))
    }
    private var pending: Bool { activity != nil }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("Remote watcher", systemImage: "server.rack").font(.headline)
                Spacer()
                if let activity {
                    ActivityLabel(activity)
                } else {
                    Text(running.map { $0 ? "Running" : "Stopped" } ?? "Status unavailable")
                        .foregroundStyle(running == true ? InboxInk.success : InboxInk.muted)
                }
                Button { Task { await refresh() } } label: { Image(systemName: "arrow.clockwise") }
                    .accessibilityLabel("Refresh watcher status").help("Refresh watcher status").disabled(pending)
            }
            HStack(alignment: .top, spacing: 12) {
                field("SSH host", text: $host).frame(maxWidth: 190)
                field("Script directory", text: $directory)
            }.disabled(running == true || pending)
            HStack {
                Text(running == true ? "Stop the watcher before changing its location." :
                     "The inbox syncs from the saved location.")
                    .font(.caption).foregroundStyle(InboxInk.muted)
                Spacer(minLength: 8)
                Button("Stop watcher") { Task { await operate(.watcherStop) } }
                    .disabled(running != true || pending)
                if target != inbox.location {
                    Button("Save location") { Task { await saveLocation() } }
                        .disabled(running == true || pending || inbox.busy)
                }
                Button("Start watcher") { Task { await operate(.watcherStart) } }
                    .buttonStyle(.borderedProminent)
                    .disabled(running != false || pending || target != inbox.location)
            }
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle")
                    .foregroundStyle(InboxInk.warning).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
        .task(id: refreshID) {
            host = inbox.location.host
            directory = inbox.location.directory
            await refresh()
        }
    }

    private func field(_ label: String, text: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.subheadline.weight(.medium))
            TextField(label, text: text).labelsHidden().font(.system(.body, design: .monospaced))
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private func status(_ command: Remote.Command, at location: WatcherLocation) async throws -> Bool {
        struct Status: Decodable { let running: Bool }
        let data = try await Remote.run(command, at: location)
        return try JSONDecoder().decode(Status.self, from: data).running
    }

    private func refresh() async {
        await operate(.watcherStatus)
    }

    private func operate(_ command: Remote.Command) async {
        guard !pending else { return }
        switch command {
        case .watcherStart: activity = "Starting watcher…"
        case .watcherStop: activity = "Stopping watcher…"
        default: activity = "Checking status…"
        }
        problem = nil
        defer { activity = nil }
        do { running = try await status(command, at: inbox.location) }
        catch {
            problem = error.localizedDescription
            running = try? await status(.watcherStatus, at: inbox.location)
        }
    }

    private func saveLocation() async {
        guard running != true, !pending else { return }
        let newLocation = target
        activity = "Saving location…"
        problem = nil
        defer { activity = nil }
        do {
            if (try? await status(.watcherStatus, at: inbox.location)) == true {
                running = true
                throw InboxError(message: "Stop the current watcher before changing its location.")
            }
            let newStatus = try await status(.watcherStatus, at: newLocation)
            try await inbox.changeLocation(to: newLocation)
            host = newLocation.host
            directory = newLocation.directory
            running = newStatus
        } catch { problem = error.localizedDescription }
    }
}
