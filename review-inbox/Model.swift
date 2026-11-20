import AppKit
import CryptoKit
import Foundation
import UserNotifications

struct Review: Codable, Identifiable {
    struct PreviousFinding: Codable {
        let path, body, verdict, reason: String
        let line: Int?
    }
    struct Smoke: Codable {
        let name, status, observed: String
        let expected: String?
    }
    struct Outcome: Codable {
        let code: String
        let detail, reviewer, commit: String?
        let url: URL?

        var title: String {
            switch code {
            case "already_reviewed": return "Already reviewed"
            case "older_review": return "Review on an older commit"
            case "ready_to_merge": return "Ready to merge"
            case "merged": return "PR merged"
            case "closed": return "PR closed"
            case "request_changed": return "Slack request changed"
            case "slack_complete": return "Completed on Slack"
            case "assignment_unclear": return "Check Slack assignment"
            case "worker_failed": return "Worker failed"
            default: return "Review stopped"
            }
        }

        var suggestsIgnore: Bool {
            ["already_reviewed", "ready_to_merge", "merged", "closed", "request_changed", "slack_complete"].contains(code)
        }

        var message: String {
            if let detail { return detail }
            switch code {
            case "already_reviewed":
                let who = reviewer.map { "@\($0) already reviewed this PR" } ?? "GitHub already had a review for this PR"
                let revision = commit.map { " at \($0.prefix(12))" } ?? ""
                return "\(who)\(revision). The watcher stopped before adding new drafts."
            case "older_review": return "GitHub reported a review on \(commit.map { String($0.prefix(12)) } ?? "an earlier commit"). Check whether the current version needs your review."
            case "ready_to_merge": return "GitHub reports that this PR is ready to merge."
            case "merged", "closed": return "The watcher stopped because the PR is no longer open."
            case "request_changed", "assignment_unclear": return "The watcher could no longer confirm that this PR was assigned to you."
            case "slack_complete": return "The Slack request already had a completion checkmark."
            default: return "Open Run details for the watcher’s report."
            }
        }
    }
    struct CleanupError: Codable {
        let command, detail: String
    }
    struct Selection: Codable {
        struct Option: Codable, Identifiable {
            let id, number: Int
            let github: URL
        }
        let revision: String
        let options: [Option]
        let excerpt: String?
        let pending: Bool
    }
    struct RelatedRequest: Codable, Identifiable {
        let id, number: Int
        let repo, phase: String
        let reason: String?
        let reviewed: Bool
        let ignored: Bool?
        let github: URL

        var status: String {
            if ignored == true { return "Ignored" }
            switch phase {
            case "skipped": return reason.map { "Skipped · \($0)" } ?? "Skipped"
            case "queued": return "Queued"
            case "running": return "Processing"
            default: return reviewed ? "Reviewed" : "Ready"
            }
        }
    }
    let id, number: Int
    let repo, title, ts, note: String
    let author: String?
    let findings: Int?
    let smoke: [Smoke]
    let github, flow: URL
    let slack: URL?
    let reviewed, checked: Bool
    let ignored: Bool?
    var processed: Bool { reviewed || ignored == true }
    var canIgnore: Bool { selection == nil && !processed && !inProgress && githubReview == nil }
    let dataRemoved: Bool?
    let outcome: Outcome?
    let cleanupError: CleanupError?
    let selection: Selection?
    var statusLine: String? {
        if let selection { return selection.pending ? "Choices saved · Queuing" : "Assignment unclear · Choose PRs" }
        if cleanupError != nil { return "Cleanup incomplete · Retry cleanup" }
        if let outcome {
            if outcome.suggestsIgnore { return processed ? outcome.title : "\(outcome.title) · Ignore & clean up" }
            let action = switch outcome.code {
            case "worker_failed": "Retry"
            case "older_review": "Inspect review"
            default: "Check request"
            }
            return "\(outcome.title) · \(action)"
        }
        let failed = smoke.filter { $0.status == "failed" }.count
        return failed > 0 ? "\(failed) smoke \(failed == 1 ? "check" : "checks") failed · Inspect" : nil
    }
    let attempt: Int?
    let retryState, retryReason: String?
    let processingState: String?
    let codeFinished, smokeFinished: Bool?
    let canSubmit, hasInlineDraft: Bool?
    let outdatedDraft: Bool?
    let canOpenCodex: Bool?
    let reviewedHead: String?
    let githubReview: URL?
    let githubReviewEvent: GitHubReviewAction?
    let approvalText: String?
    let approvalUnavailable: Bool?
    let relatedRequests: [RelatedRequest]?
    let previousHead: String?
    let previousFindings: [PreviousFinding]?
    var draftKey: String { "\(id):\(attempt ?? 0)" }

    @MainActor
    func openRequest() {
        if let slack, let desktopLink = SlackRequestLink.desktopURL(for: slack),
           NSWorkspace.shared.open(desktopLink) {
            return
        }
        NSWorkspace.shared.open(slack ?? github)
    }

    var requestDate: Date? {
        guard let seconds = Double(ts), seconds.isFinite else { return nil }
        return Date(timeIntervalSince1970: seconds)
    }
    var incomplete: Bool { !note.hasPrefix("Review complete") }
    var inProgress: Bool { processingState != nil || retryState == "queued" || retryState == "running" }
    var processingLabel: String? {
        switch processingState ?? retryState {
        case "queued": return processingState == nil ? "Retry queued" : "Queued"
        case "running": return processingState == nil ? "Retry running" : "Processing"
        case "notify": return "Saving results"
        default: return nil
        }
    }
    var showsProcessingSpinner: Bool {
        processingState == "running" || processingState == "notify" || retryState == "running"
    }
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

struct ComposerFindings: Decodable {
    struct Finding: Decodable {
        let path: String
        let line: Int?
        let body: String
    }
    let pending, local: [Finding]
    let draftUnavailable, findingsUnavailable: Bool
}

struct ReviewHeadStatus: Decodable {
    let reviewedHead, currentHead, state: String
    var stale: Bool { reviewedHead != currentHead }
}

struct DraftFindingsResult: Decodable {
    let pending, unplaced: Int
    let errors: [String]

    var summary: String {
        var parts = ["\(pending) verified pending inline draft\(pending == 1 ? "" : "s")."]
        if unplaced > 0 {
            parts.append("\(unplaced) finding\(unplaced == 1 ? "" : "s") couldn’t be added to the diff.")
        }
        return (parts + errors).joined(separator: " ")
    }
}

enum GitHubReviewAction: String, CaseIterable, Codable, Identifiable {
    case approve = "APPROVE"
    case comment = "COMMENT"
    case requestChanges = "REQUEST_CHANGES"

    var id: Self { self }
    var label: String {
        switch self {
        case .approve: return "Approve"
        case .comment: return "Comment"
        case .requestChanges: return "Request changes"
        }
    }
}

struct InboxError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

struct WatcherLocation: Codable, Equatable {
    let host: String
    let directory: String

    static let initial = Self(host: "oai", directory: "~/code/config/scripts")

    func validate() throws {
        let hostPattern = #"^([a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9_][a-zA-Z0-9_.:-]*$"#
        guard host.range(of: hostPattern, options: .regularExpression) != nil else {
            throw InboxError(message: "Enter an SSH host or alias, optionally with a username.")
        }
        guard (directory.hasPrefix("/") || directory.hasPrefix("~/")),
              directory.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }) else {
            throw InboxError(message: "Enter an absolute script directory or use ~/ for the remote home directory.")
        }
    }

    var namespace: String {
        if self == Self.initial { return "" }
        return SHA256.hash(data: Data("\(host)\n\(directory)".utf8))
            .map { String(format: "%02x", $0) }.joined()
    }

    var inboxScript: String {
        // SSH passes its command to the remote user's shell.
        let relative = directory.hasPrefix("~/")
        let dir = relative ? String(directory.dropFirst(2)) : directory
        let path = "\(dir)/pr-review-inbox".replacingOccurrences(of: "'", with: "'\\''")
        return (relative ? "\"$HOME/\"" : "") + "'\(path)'"
    }
}

enum Remote {
    enum Command: String {
        case list, mark, ignore, reopen, size, clean, delete, retry, findings, submit
        case headStatus = "head-status", reviewLatest = "review-latest", replaceDraft = "replace-draft"
        case markLocal = "mark-local"
        case draftFindings = "draft-findings"
        case findPR = "find-pr", openCodex = "open-codex", choosePRs = "choose-prs"
        case watcherStatus = "watcher-status", watcherStart = "watcher-start", watcherStop = "watcher-stop"
    }

    @MainActor
    static func attachCodex(_ session: String, at location: WatcherLocation) async throws {
        try location.validate()
        guard session.range(of: #"^review-[a-f0-9]{20}$"#, options: .regularExpression) != nil else {
            throw InboxError(message: "The watcher returned an invalid Codex session.")
        }
        let remote = "/usr/bin/python3 \(location.inboxScript) attach-codex \(session)"
        let command = "/usr/bin/ssh -t -oBatchMode=yes -oConnectTimeout=8 -- "
            + shellQuote(location.host) + " " + shellQuote(remote)
        let script = FileManager.default.temporaryDirectory
            .appendingPathComponent("review-inbox-\(UUID().uuidString).command")
        let source = "#!/bin/sh\n/bin/rm -f -- \"$0\"\nexec \(command)\n"
        try Data(source.utf8).write(to: script, options: .withoutOverwriting)
        do {
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
            guard let terminal = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.Terminal") else {
                throw InboxError(message: "Terminal could not be found.")
            }
            _ = try await NSWorkspace.shared.open([script], withApplicationAt: terminal, configuration: .init())
        } catch {
            try? FileManager.default.removeItem(at: script)
            throw error
        }
    }

    private static func shellQuote(_ value: String) -> String {
        "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    static func run(_ command: Command, _ id: Int? = nil, at location: WatcherLocation, input: Data? = nil,
                    includeProcessing: Bool = false) async throws -> Data {
        try location.validate()
        return try await Task.detached(priority: .utility) {
            let errors = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            guard FileManager.default.createFile(atPath: errors.path, contents: nil, attributes: [.posixPermissions: 0o600]) else {
                throw InboxError(message: "Could not create the SSH error log.")
            }
            defer { try? FileManager.default.removeItem(at: errors) }
            let errorFile = try FileHandle(forWritingTo: errors)
            defer { try? errorFile.close() }
            let process = Process(), output = Pipe()
            let stdin = input.map { _ in Pipe() }
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
            process.arguments = ["-T", "-oBatchMode=yes", "-oConnectTimeout=8", "-oServerAliveInterval=10",
                                 "-oServerAliveCountMax=2", "--", location.host, "/usr/bin/python3",
                                 location.inboxScript, command.rawValue] + (id.map { [String($0)] } ?? [])
            if includeProcessing { process.arguments?.append("--include-processing") }
            if let stdin { process.standardInput = stdin }
            else { process.standardInput = FileHandle.nullDevice }
            process.standardOutput = output
            process.standardError = errorFile
            try process.run()
            if let stdin, let input {
                try stdin.fileHandleForWriting.write(contentsOf: input)
                try stdin.fileHandleForWriting.close()
            }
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
    struct ReviewDraft {
        var message: String?
        var notifySlack = true
        var removeData = true
    }
    enum ProcessedFilter: String, CaseIterable {
        case all = "All processed"
        case reviewed = "Reviewed"
        case ignored = "Ignored"

        func includes(_ item: Review) -> Bool {
            switch self {
            case .all: return item.processed
            case .reviewed: return item.reviewed
            case .ignored: return item.ignored == true
            }
        }
    }
    struct Cache: Codable {
        var reviews: [Review] = []
        var announced: Set<Int> = []
        var lastSync: Date?
        var pendingCount: Int { reviews.filter { !$0.processed }.count }
    }
    struct Removal: Identifiable {
        let item: Review
        var id: Int { item.id }
        let bytes: Int64
        let command: Remote.Command
    }
    struct CleanupFailure {
        let item: Review
        let command: Remote.Command
        let reason: String
        let markedReview: Bool
    }
    enum Operation {
        case sync
        case changeLocation
        case findPR
        case review(Review, String)
    }
    @Published var cache = Cache()
    @Published var showingProcessed = false
    @Published var processedFilter = ProcessedFilter.all
    @Published var selected: Int?
    @Published private(set) var operation: Operation?
    @Published var error: String?
    @Published var notice: String?
    @Published var removal: Removal?
    @Published var cleanupFailure: CleanupFailure?
    @Published var authorization: UNAuthorizationStatus = .notDetermined
    @Published private(set) var location: WatcherLocation
    var reviewDrafts: [String: ReviewDraft] = [:]
    @Published private(set) var headStatuses: [String: ReviewHeadStatus] = [:]
    let center = UNUserNotificationCenter.current()
    private let defaults = UserDefaults.standard
    private static let locationKey = "WatcherLocation"
    private var file: URL { Self.cacheFile(for: location) }
    private var requestedSelection: Int?
    var visible: [Review] {
        cache.reviews.filter(isVisible).sorted { first, second in
            switch (first.requestDate, second.requestDate) {
            case let (a?, b?) where a != b: return showingProcessed ? a > b : a < b
            case (_?, nil): return true
            case (nil, _?): return false
            default: return showingProcessed ? first.id > second.id : first.id < second.id
            }
        }
    }
    private func isVisible(_ item: Review) -> Bool {
        showingProcessed ? processedFilter.includes(item) : !item.processed
    }
    var detail: Review? { cache.reviews.first { $0.id == selected && isVisible($0) } }
    var busy: Bool { operation != nil }
    var syncing: Bool {
        if case .sync = operation { return true }
        return false
    }

    init() {
        location = UserDefaults.standard.data(forKey: Self.locationKey)
            .flatMap { try? JSONDecoder().decode(WatcherLocation.self, from: $0) } ?? .initial
        cache = Self.readCache(for: location)
        selectFirst()
    }

    private static func cacheFile(for location: WatcherLocation) -> URL {
        let name = location.namespace.isEmpty ? "inbox.json" : "inbox-\(location.namespace).json"
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Review Inbox").appendingPathComponent(name)
    }

    private static func readCache(for location: WatcherLocation) -> Cache {
        guard let data = try? Data(contentsOf: cacheFile(for: location)),
              let cached = try? JSONDecoder().decode(Cache.self, from: data) else { return Cache() }
        return cached
    }

    func changeLocation(to target: WatcherLocation) async throws {
        guard target != location else { return }
        guard !busy else { throw InboxError(message: "Wait for the current inbox operation to finish.") }
        operation = .changeLocation
        defer { operation = nil }
        let items = try await Self.fetch(target)
        defaults.set(try JSONEncoder().encode(target), forKey: Self.locationKey)
        location = target
        reviewDrafts.removeAll()
        headStatuses.removeAll()
        cache = Self.readCache(for: target)
        requestedSelection = nil
        removal = nil
        cleanupFailure = nil
        selected = nil
        showingProcessed = false
        processedFilter = .all
        notice = nil
        do { try await load(items); error = nil }
        catch { self.error = error.localizedDescription }
    }

    private func notificationID(_ id: Int) -> String {
        location.namespace.isEmpty ? "review-\(id)" : "review-\(location.namespace)-\(id)"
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
        showingProcessed = item.processed
        if item.processed && !processedFilter.includes(item) { processedFilter = .all }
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
    private static func fetch(_ location: WatcherLocation) async throws -> [Review] {
        let data: Data
        do {
            data = try await Remote.run(.list, at: location, includeProcessing: true)
        } catch let error as InboxError where error.message.contains("unrecognized arguments: --include-processing") {
            data = try await Remote.run(.list, at: location)
        }
        return try JSONDecoder().decode([Review].self, from: data)
    }

    private func load(_ items: [Review]) async throws {
        for item in items where (item.attempt ?? 0) > (cache.reviews.first { $0.id == item.id }?.attempt ?? 0) {
            cache.announced.remove(item.id)
        }
        // Import the existing backlog quietly on first connection. Later arrivals
        // survive sleep, SSH outages, app restarts and temporary notification denial.
        if cache.lastSync == nil { cache.announced.formUnion(items.filter { !$0.inProgress }.map(\.id)) }
        cache.reviews = items
        cache.lastSync = Date()
        if let id = requestedSelection { open(id) }
        selectFirst()
        try persist()
        await notifications(prompt: false)
        for item in items where !item.inProgress && item.selection == nil && !cache.announced.contains(item.id) {
            if !item.processed {
                guard authorization == .authorized || authorization == .provisional else { continue }
                let content = UNMutableNotificationContent()
                content.title = "\(item.outcome?.title ?? (item.selection != nil ? "Choose PRs" : (item.incomplete ? "Review incomplete" : "Review ready"))) · #\(item.number)"
                content.subtitle = item.title
                content.body = item.statusLine ?? item.counts
                content.sound = .default
                content.userInfo = ["id": item.id, "watcher": location.namespace]
                try await center.add(UNNotificationRequest(identifier: notificationID(item.id), content: content, trigger: nil))
            }
            cache.announced.insert(item.id)
            try persist()
        }
    }
    func refresh() async {
        guard !busy else { return }
        operation = .sync
        defer { operation = nil }
        do { try await load(Self.fetch(location)); error = nil }
        catch { self.error = error.localizedDescription }
    }

    func findPR(_ url: String, queue: Bool) async throws -> Bool {
        guard !busy else { throw InboxError(message: "Wait for the current inbox operation to finish.") }
        operation = .findPR
        defer { operation = nil }
        struct Request: Encodable { let url: String; let queue: Bool }
        struct Result: Decodable { let id: Int? }
        let input = try JSONEncoder().encode(Request(url: url, queue: queue))
        let data = try await Remote.run(.findPR, at: location, input: input)
        guard let id = try JSONDecoder().decode(Result.self, from: data).id else { return false }
        open(id)
        do { try await load(Self.fetch(location)); error = nil }
        catch { self.error = error.localizedDescription }
        return true
    }

    func openCodex(for item: Review) async {
        guard !busy, item.canOpenCodex == true else { return }
        operation = .review(item, "Opening Codex…")
        defer { operation = nil }
        error = nil
        notice = nil
        do {
            struct Request: Encodable { let attempt: Int }
            struct Session: Decodable { let session, head: String; let currentHead: String? }
            let input = try JSONEncoder().encode(Request(attempt: item.attempt ?? 0))
            let data = try await Remote.run(.openCodex, item.id, at: location, input: input)
            let session = try JSONDecoder().decode(Session.self, from: data)
            try await Remote.attachCodex(session.session, at: location)
            if let current = session.currentHead, current != session.head {
                notice = "Opened reviewed commit \(session.head.prefix(12)). GitHub is at \(current.prefix(12))."
            } else if session.currentHead == nil {
                notice = "Opened reviewed commit \(session.head.prefix(12)). Current GitHub head unavailable."
            }
        } catch {
            self.error = "Couldn’t open Codex for #\(item.number). \(error.localizedDescription)"
        }
    }
    func prepareRemoval(of item: Review, command: Remote.Command) async {
        guard !busy else { return }
        operation = .review(item, "Checking review data size…")
        error = nil
        defer { operation = nil }
        do {
            struct Size: Decodable { let bytes: Int64 }
            let data = try await Remote.run(.size, item.id, at: location)
            removal = Removal(item: item, bytes: try JSONDecoder().decode(Size.self, from: data).bytes,
                              command: command)
        } catch { self.error = error.localizedDescription }
    }

    func composerFindings(for item: Review, at target: WatcherLocation) async throws -> ComposerFindings {
        let data = try await Remote.run(.findings, item.id, at: target)
        return try JSONDecoder().decode(ComposerFindings.self, from: data)
    }

    func headStatus(for item: Review, at target: WatcherLocation) async throws -> ReviewHeadStatus {
        let data = try await Remote.run(.headStatus, item.id, at: target)
        let status = try JSONDecoder().decode(ReviewHeadStatus.self, from: data)
        if location == target { headStatuses[item.draftKey] = status }
        return status
    }

    func statusLine(for item: Review) -> String? {
        if !item.processed && !item.inProgress && item.cleanupError == nil,
           let head = headStatuses[item.draftKey] {
            if head.state != "OPEN" { return "PR \(head.state.lowercased()) · Ignore & clean up" }
            if head.stale { return "New commits · Review latest" }
        }
        return item.statusLine
    }

    func reviewLatest(_ item: Review, status: ReviewHeadStatus, at target: WatcherLocation) async throws {
        guard !busy, location == target else { throw InboxError(message: "Wait for the current operation and try again.") }
        operation = .review(item, "Queueing latest version…")
        defer { operation = nil }
        struct Request: Encodable { let attempt: Int; let reviewedHead, currentHead: String }
        let input = try JSONEncoder().encode(Request(attempt: item.attempt ?? 0,
                                                     reviewedHead: status.reviewedHead, currentHead: status.currentHead))
        _ = try await Remote.run(.reviewLatest, item.id, at: target, input: input)
        notice = "Review of the latest version queued for #\(item.number)"
        try await load(Self.fetch(target))
    }

    func addInlineDrafts(for item: Review, at target: WatcherLocation, replacing: Bool = false) async throws -> DraftFindingsResult {
        guard !busy, location == target else {
            throw InboxError(message: "The inbox is busy or the watcher changed. Reopen the review and try again.")
        }
        operation = .review(item, "Saving inline drafts…")
        defer { operation = nil }
        let input = try JSONEncoder().encode(["attempt": item.attempt ?? 0])
        let data = try await Remote.run(replacing ? .replaceDraft : .draftFindings, item.id, at: target, input: input)
        let result = try JSONDecoder().decode(DraftFindingsResult.self, from: data)
        do { try await load(Self.fetch(target)) }
        catch { self.error = "Couldn’t refresh Inbox. \(error.localizedDescription)" }
        return result
    }

    private func markOnSlack(_ item: Review, at target: WatcherLocation) async throws -> Bool {
        struct Result: Decodable { let slackDeferred: Bool? }
        let data = try await Remote.run(.mark, item.id, at: target)
        return try JSONDecoder().decode(Result.self, from: data).slackDeferred != true
    }

    func finish(_ item: Review, at target: WatcherLocation, action: GitHubReviewAction?, body: String,
                notifySlack: Bool, removeData: Bool) async throws {
        guard !busy, location == target else {
            throw InboxError(message: "Wait for the current operation or reopen this review after changing the watcher location.")
        }
        operation = .review(item, action == nil ? "Marking reviewed…" : "Submitting on GitHub…")
        defer { operation = nil }
        error = nil
        notice = nil
        cleanupFailure = nil
        if let action {
            struct Submission: Encodable {
                let event: GitHubReviewAction
                let body: String
                let attempt: Int
            }
            let data = try JSONEncoder().encode(Submission(event: action, body: body, attempt: item.attempt ?? 0))
            _ = try await Remote.run(.submit, item.id, at: target, input: data)
            notice = "GitHub review submitted for #\(item.number)"
        } else {
            _ = try await Remote.run(.markLocal, item.id, at: target)
            notice = "#\(item.number) marked reviewed"
        }
        center.removeDeliveredNotifications(withIdentifiers: [notificationID(item.id)])
        if notifySlack && item.slack != nil && !item.checked {
            operation = .review(item, "Adding ✅ on Slack…")
            do {
                if try await markOnSlack(item, at: target) == false {
                    notice = "\(notice ?? "") · Add ✅ on Slack after the other PRs are reviewed"
                }
            }
            catch { self.error = "Couldn’t add ✅ on Slack for #\(item.number). \(error.localizedDescription)" }
        }
        if removeData && item.dataRemoved != true {
            operation = .review(item, "Removing review data…")
            do { _ = try await Remote.run(.clean, item.id, at: target) }
            catch {
                cleanupFailure = CleanupFailure(item: item, command: .clean, reason: error.localizedDescription, markedReview: true)
            }
        }
        do { try await load(Self.fetch(target)) }
        catch {
            self.error = [self.error, "Couldn’t refresh Inbox. \(error.localizedDescription)"].compactMap { $0 }.joined(separator: " ")
        }
    }

    func choosePRs(for item: Review, selection: Review.Selection, choices: Set<Int>) async throws {
        guard !busy else { throw InboxError(message: "Wait for the current operation to finish.") }
        operation = .review(item, "Saving PR choices…")
        defer { operation = nil }
        struct Request: Encodable { let revision: String; let choices: [Int] }
        let input = try JSONEncoder().encode(Request(revision: selection.revision, choices: choices.sorted()))
        _ = try await Remote.run(.choosePRs, item.id, at: location, input: input)
        try await load(Self.fetch(location))
    }

    func act(_ command: Remote.Command, on item: Review) async {
        guard !busy else { return }
        let activity: String
        switch command {
        case .mark: activity = "Marking reviewed on Slack…"
        case .markLocal: activity = "Marking reviewed…"
        case .reopen: activity = "Moving to Inbox…"
        case .retry: activity = "Queueing retry…"
        case .ignore: activity = "Removing review data and archiving…"
        case .clean: activity = "Removing review data…"
        case .delete: activity = "Deleting review…"
        default: return
        }
        operation = .review(item, activity)
        error = nil
        notice = nil
        cleanupFailure = nil
        defer { operation = nil }
        let cleaning = command == .delete || command == .clean || command == .ignore
        do {
            let slackMarked: Bool
            if command == .mark {
                slackMarked = try await markOnSlack(item, at: location)
            } else {
                let input = command == .ignore ? try JSONEncoder().encode(["attempt": item.attempt ?? 0]) : nil
                _ = try await Remote.run(command, item.id, at: location, input: input)
                slackMarked = false
            }
            switch command {
            case .mark:
                notice = slackMarked ? "✅ on Slack · #\(item.number) marked reviewed"
                    : "#\(item.number) marked reviewed · Add ✅ on Slack after the other PRs are reviewed"
            case .markLocal: notice = "#\(item.number) marked reviewed"
            case .ignore:
                reviewDrafts.removeValue(forKey: item.draftKey)
                notice = "#\(item.number) ignored · Review data removed from \(location.host)"
            case .reopen: notice = "#\(item.number) moved to Inbox"
            case .retry: notice = "Retry requested for #\(item.number)"
            case .clean: notice = "Removed review data for #\(item.number) on \(location.host)"
            case .delete: notice = "Deleted #\(item.number) and its run files on \(location.host)"
            default: break
            }
            if command == .mark || command == .markLocal || command == .ignore || command == .delete {
                center.removeDeliveredNotifications(withIdentifiers: [notificationID(item.id)])
            }
            try await load(Self.fetch(location))
        } catch {
            if cleaning && notice == nil {
                cleanupFailure = CleanupFailure(item: item, command: command, reason: error.localizedDescription, markedReview: false)
            } else {
                self.error = error.localizedDescription
            }
        }
    }
}
