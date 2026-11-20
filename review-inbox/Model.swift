import AppKit
import Foundation
import UserNotifications

struct Review: Codable, Identifiable {
    struct Smoke: Codable {
        let name, status, observed: String
    }
    let id, number: Int
    let repo, title, ts, note: String
    let findings: Int?
    let smoke: [Smoke]
    let github, flow, slack: URL
    let reviewed, checked: Bool

    @MainActor
    func openRequest() {
        if let desktopLink = SlackRequestLink.desktopURL(for: slack),
           NSWorkspace.shared.open(desktopLink) {
            return
        }
        NSWorkspace.shared.open(slack)
    }

    var incomplete: Bool { !note.hasPrefix("Review complete") }
    var reportedFindings: Int? {
        // Blocked historical workers also emitted an empty findings array.
        if findings == 0 && note.components(separatedBy: " · ").contains(where: { $0.hasPrefix("code review blocked:") }) {
            return nil
        }
        return findings
    }
    var counts: String {
        let count = reportedFindings.map { "\($0) finding\($0 == 1 ? "" : "s")" } ?? "Findings unavailable"
        let failed = smoke.filter { $0.status == "failed" }.count
        let blocked = smoke.filter { $0.status == "blocked" }.count
        if failed > 0 { return "\(count) · \(failed) smoke failed" }
        if blocked > 0 { return "\(count) · \(blocked) smoke blocked" }
        if smoke.isEmpty { return "\(count) · No smoke results" }
        return "\(count) · \(smoke.count) smoke passed"
    }
}

enum SlackRequestLink {
    private static let workspaceID = "T0BQTNSUF"

    static func desktopURL(for permalink: URL) -> URL? {
        guard let source = URLComponents(url: permalink, resolvingAgainstBaseURL: false),
              source.scheme == "https",
              let host = source.host?.lowercased(),
              ["openai.slack.com", "openai.enterprise.slack.com"].contains(host) else { return nil }
        let path = source.path.split(separator: "/")
        guard path.count == 3, path[0] == "archives",
              path[1].range(of: #"^[CGD][A-Z0-9]+$"#, options: .regularExpression) != nil,
              path[2].range(of: #"^p[0-9]{16}$"#, options: .regularExpression) != nil else { return nil }
        let digits = path[2].dropFirst()
        let timestamp = "\(digits.prefix(10)).\(digits.suffix(6))"
        let parent = source.queryItems?.first { $0.name == "thread_ts" }?.value ?? timestamp
        guard parent.range(of: #"^[0-9]{10}\.[0-9]{6}$"#, options: .regularExpression) != nil else { return nil }

        var desktop = URLComponents()
        desktop.scheme = "slack"
        desktop.host = "channel"
        desktop.queryItems = [
            URLQueryItem(name: "team", value: workspaceID),
            URLQueryItem(name: "id", value: String(path[1])),
            URLQueryItem(name: "message", value: timestamp),
            URLQueryItem(name: "thread_ts", value: parent)
        ]
        return desktop.url
    }
}

struct InboxError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

enum Remote {
    enum Command: String {
        case list, mark, reopen, size, delete
        case markLocal = "mark-local"
    }

    static func run(_ command: Command, _ id: Int? = nil) async throws -> Data {
        try await Task.detached(priority: .utility) {
            let errors = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            guard FileManager.default.createFile(atPath: errors.path, contents: nil, attributes: [.posixPermissions: 0o600]) else {
                throw InboxError(message: "Could not create the SSH error log.")
            }
            defer { try? FileManager.default.removeItem(at: errors) }
            let errorFile = try FileHandle(forWritingTo: errors)
            defer { try? errorFile.close() }
            let process = Process(), output = Pipe()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            process.arguments = ["-T", "-oBatchMode=yes", "-oConnectTimeout=8", "-oServerAliveInterval=10",
                                 "-oServerAliveCountMax=2", "oai", "/usr/bin/python3",
                                 "~/code/config/scripts/pr-review-inbox", command.rawValue] + (id.map { [String($0)] } ?? [])
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = output
            process.standardError = errorFile
            try process.run()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else {
                let reason = (try? String(contentsOf: errors, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
                throw InboxError(message: reason?.isEmpty == false ? String(reason!.suffix(600)) : "SSH exited with status \(process.terminationStatus).")
            }
            return data
        }.value
    }
}

@MainActor
final class Inbox: ObservableObject {
    struct Cache: Codable {
        var reviews: [Review] = []
        var announced: Set<Int> = []
        var lastSync: Date?
    }
    struct Deletion: Identifiable {
        let id: Int
        let number: Int
        let bytes: Int64
    }
    @Published var cache = Cache()
    @Published var reviewed = false
    @Published var selected: Int?
    @Published var busy = false
    @Published var error: String?
    @Published var notice: String?
    @Published var deletion: Deletion?
    @Published var authorization: UNAuthorizationStatus = .notDetermined
    let center = UNUserNotificationCenter.current()
    private let file: URL
    private var requestedSelection: Int?
    var visible: [Review] { cache.reviews.filter { $0.reviewed == reviewed } }
    var detail: Review? { visible.first { $0.id == selected } }

    init() {
        file = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Review Inbox/inbox.json")
        if let data = try? Data(contentsOf: file), let cached = try? JSONDecoder().decode(Cache.self, from: data) {
            cache = cached
        }
        selectFirst()
    }

    func selectFirst() {
        if !visible.contains(where: { $0.id == selected }) { selected = visible.first?.id }
    }
    func open(_ id: Int) {
        guard let item = cache.reviews.first(where: { $0.id == id }) else {
            requestedSelection = id
            return
        }
        requestedSelection = nil
        reviewed = item.reviewed
        selected = id
    }
    private func persist() throws {
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        try JSONEncoder().encode(cache).write(to: file, options: .atomic)
    }
    func notifications(prompt: Bool) async {
        if prompt, await center.notificationSettings().authorizationStatus == .notDetermined {
            do { _ = try await center.requestAuthorization(options: [.alert, .sound]) }
            catch { self.error = error.localizedDescription }
        }
        authorization = await center.notificationSettings().authorizationStatus
    }
    private func load() async throws {
        let data = try await Remote.run(.list)
        let items = try JSONDecoder().decode([Review].self, from: data)
        // Import the existing backlog quietly on first connection. Later arrivals
        // survive sleep, SSH outages, app restarts and temporary notification denial.
        if cache.lastSync == nil { cache.announced.formUnion(items.map(\.id)) }
        cache.reviews = items
        cache.lastSync = Date()
        if let id = requestedSelection { open(id) }
        selectFirst()
        try persist()
        await notifications(prompt: false)
        for item in items where !cache.announced.contains(item.id) {
            if !item.reviewed {
                guard authorization == .authorized || authorization == .provisional else { continue }
                let content = UNMutableNotificationContent()
                content.title = "\(item.incomplete ? "Review incomplete" : "Review ready") · #\(item.number)"
                content.subtitle = item.title
                content.body = item.counts
                content.sound = .default
                content.userInfo = ["id": item.id]
                try await center.add(UNNotificationRequest(identifier: "review-\(item.id)", content: content, trigger: nil))
            }
            cache.announced.insert(item.id)
            try persist()
        }
    }
    func refresh() async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do { try await load(); error = nil }
        catch { self.error = error.localizedDescription }
    }
    func act(_ command: Remote.Command, on item: Review) async {
        guard !busy else { return }
        busy = true
        error = nil
        notice = nil
        defer { busy = false }
        do {
            let result = try await Remote.run(command, item.id)
            if command == .size {
                struct Size: Decodable { let bytes: Int64 }
                deletion = Deletion(id: item.id, number: item.number, bytes: try JSONDecoder().decode(Size.self, from: result).bytes)
            } else {
                switch command {
                case .mark: notice = "✅ on Slack · #\(item.number) marked reviewed"
                case .markLocal: notice = "#\(item.number) marked reviewed"
                case .reopen: notice = "#\(item.number) moved to Inbox"
                case .delete: notice = "Deleted #\(item.number) and its run files on oai"
                default: break
                }
                if command == .mark || command == .markLocal || command == .delete {
                    center.removeDeliveredNotifications(withIdentifiers: ["review-\(item.id)"])
                }
                try await load()
            }
        } catch { self.error = error.localizedDescription }
    }
}
