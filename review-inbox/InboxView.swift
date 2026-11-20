import SwiftUI

private struct PullRequestLookup: View {
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var inbox: Inbox
    let size: InboxTextSize
    @FocusState private var urlFocused: Bool
    @State private var url = ""
    @State private var canQueue = false
    @State private var working = false
    @State private var problem: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Open pull request").font(size.headingFont)
            TextField("GitHub pull request URL", text: $url, prompt: Text("https://github.com/owner/repo/pull/123"))
                .focused($urlFocused).disabled(working)
                .onChange(of: url) { _ in
                    canQueue = false
                    problem = nil
                }
            if let problem {
                Text(problem).foregroundStyle(InboxInk.warning).textSelection(.enabled)
            } else if canQueue {
                Text("No review in Inbox. Run the code review and smoke checks on \(inbox.location.host).")
                    .foregroundStyle(InboxInk.muted)
            }
            HStack {
                if working { ActivityLabel(canQueue ? "Queueing review…" : "Finding review…") }
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }.disabled(working)
                Button(canQueue ? "Run review" : "Find review") {
                    Task { await find(queue: canQueue) }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(working || inbox.busy || url.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .font(size.controlFont)
        .padding(20).frame(width: 480)
        .onAppear { urlFocused = true }
        .interactiveDismissDisabled(working)
    }

    private func find(queue: Bool) async {
        working = true
        problem = nil
        defer { working = false }
        do {
            if try await inbox.findPR(url, queue: queue) { dismiss() }
            else { canQueue = true }
        } catch {
            problem = error.localizedDescription
        }
    }
}

struct InboxView: View {
    @ObservedObject var inbox: Inbox
    @ObservedObject var display: DisplayPreferences
    @FocusState private var queueFocused: Bool
    @State private var hovered: Int?
    @State private var showingPullRequest = false
    private var size: InboxTextSize { display.textSize }
    private var backgroundActivity: String? {
        if case .review(let item, let activity) = inbox.operation, inbox.detail?.id != item.id {
            return "#\(item.number) · \(activity)"
        }
        return nil
    }

    var body: some View {
        VStack(spacing: 0) {
            GeometryReader { bounds in
                let width = min(max(246, bounds.size.width * 0.32), 350)
                HSplitView {
                    sidebar.frame(minWidth: 246, idealWidth: width, maxWidth: width)
                    readingPane
                        .frame(minWidth: 380, maxWidth: .infinity)
                        .background(InboxInk.paper)
                }
            }
            if backgroundActivity != nil || inbox.cleanupFailure != nil || inbox.error != nil ||
                inbox.notice != nil || inbox.authorization == .denied {
                Hairline()
                feedback.padding(.horizontal, 16).padding(.vertical, 7)
            }
        }
        .font(size.bodyFont).foregroundStyle(InboxInk.ink).tint(InboxInk.accent)
        .background(InboxInk.paper)
        .onChange(of: inbox.showingProcessed) { _ in inbox.selectFirst() }
        .onChange(of: inbox.processedFilter) { _ in inbox.selectFirst() }
        .sheet(isPresented: $showingPullRequest) {
            PullRequestLookup(inbox: inbox, size: size)
        }
        .alert(item: $inbox.removal) { removal in
            let bytes = ByteCountFormatter.string(fromByteCount: removal.bytes, countStyle: .file)
            let number = removal.item.number
            let title: String, button: String, entry: String
            switch removal.command {
            case .ignore:
                title = "Mark #\(number) as ignored?"
                button = "Ignore and remove data"
                entry = "The summary and links move to Processed as Ignored. Slack and GitHub stay unchanged."
            case .delete:
                title = "Delete review #\(number)?"
                button = "Delete review and files"
                entry = "The inbox entry will also be deleted."
            default:
                title = "Remove data for review #\(number)?"
                button = "Remove review data"
                entry = "The summary and links stay in the inbox."
            }
            let files = "Close this review’s sessions and remove its worktrees, logs, and smoke evidence on \(inbox.location.host) (\(bytes))."
            return Alert(title: Text(title), message: Text(files + " " + entry),
                         primaryButton: .destructive(Text(button)) {
                             Task { await inbox.act(removal.command, on: removal.item) }
                         }, secondaryButton: .cancel())
        }
        .frame(minWidth: 710, minHeight: 420)
    }

    @ViewBuilder private var readingPane: some View {
        if let item = inbox.detail {
            ReviewDetail(inbox: inbox, item: item, size: size).id(item.id)
        } else {
            VStack(spacing: 14) {
                if inbox.cache.lastSync == nil && inbox.syncing {
                    ActivityLabel("Connecting to \(inbox.location.host)…").font(size.headingFont)
                } else {
                    Image(systemName: inbox.showingProcessed ? "archivebox" : "tray")
                        .font(size.titleFont).foregroundStyle(InboxInk.accent)
                    Text(inbox.cache.lastSync == nil ? "Inbox unavailable" :
                         (inbox.showingProcessed ? "No \(inbox.processedFilter == .all ? "processed" : inbox.processedFilter.rawValue.lowercased()) items" : "You’re all caught up"))
                        .font(size.headingFont)
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 4) {
                mailbox("Inbox", processed: false)
                mailbox("Processed", processed: true)
            }
            .padding(3)
            .background(InboxInk.rule.opacity(0.42), in: RoundedRectangle(cornerRadius: 9))
            .padding(.horizontal, 14).padding(.top, 16)
            Button {
                showingPullRequest = true
            } label: {
                Label("Open PR by URL…", systemImage: "link.badge.plus")
            }
            .buttonStyle(InboxButtonStyle())
            .font(size.controlFont)
            .keyboardShortcut("o", modifiers: .command)
            .padding(.horizontal, 14).padding(.top, 10)
            if inbox.showingProcessed {
                Picker("Show", selection: $inbox.processedFilter) {
                    ForEach(Inbox.ProcessedFilter.allCases, id: \.self) { filter in
                        Text(filter.rawValue).tag(filter)
                    }
                }
                .pickerStyle(.menu).font(size.controlFont)
                .padding(.horizontal, 14).padding(.top, 10)
            }
            let days = Dictionary(grouping: inbox.visible) { item in
                item.requestDate.map { Calendar.current.startOfDay(for: $0) }
            }.sorted { first, second in
                guard let firstDay = first.key else { return false }
                guard let secondDay = second.key else { return true }
                return inbox.showingProcessed ? firstDay > secondDay : firstDay < secondDay
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 0, pinnedViews: [.sectionHeaders]) {
                        ForEach(days, id: \.key) { group in
                            Section {
                                ForEach(group.value) { item in
                                    Button {
                                        inbox.selected = item.id
                                        queueFocused = true
                                    } label: {
                                        requestRow(item)
                                    }
                                    .buttonStyle(.plain)
                                    .contextMenu {
                                        if item.canIgnore {
                                            Button("Mark as ignored…") {
                                                Task { await inbox.prepareRemoval(of: item, command: .ignore) }
                                            }.disabled(inbox.busy)
                                        }
                                    }
                                    .simultaneousGesture(TapGesture(count: 2).onEnded {
                                        item.openRequest()
                                    })
                                    .accessibilityAction(named: Text(item.slack == nil ? "Open GitHub PR" : "Open Slack request")) {
                                        item.openRequest()
                                    }
                                    .onHover { inside in
                                        if inside { hovered = item.id }
                                        else if hovered == item.id { hovered = nil }
                                    }
                                    .accessibilityAddTraits(inbox.selected == item.id ? .isSelected : [])
                                    .id(item.id)
                                }
                            } header: {
                                HStack {
                                    if let day = group.key {
                                        Text(day, format: .dateTime.month(.abbreviated).day())
                                    } else {
                                        Text("Date unavailable")
                                    }
                                    Spacer()
                                    if group.key == days.first?.key {
                                        Text(inbox.showingProcessed ? "Newest first" : "Oldest first").fontWeight(.regular)
                                    }
                                }
                                .font(size.metaFont.weight(.semibold)).foregroundStyle(InboxInk.muted)
                                .padding(.horizontal, 18).padding(.top, 14).padding(.bottom, 5)
                                .background(InboxInk.sidebar)
                            }
                        }
                    }.padding(.bottom, 12)
                }
                .focusable().focused($queueFocused).modifier(QueueFocusEffect())
                .accessibilityLabel("Review requests")
                .onMoveCommand { direction in
                    guard direction == .up || direction == .down else { return }
                    let items = inbox.visible
                    guard !items.isEmpty else { return }
                    let next: Int
                    if let index = items.firstIndex(where: { $0.id == inbox.selected }) {
                        next = min(max(0, index + (direction == .up ? -1 : 1)), items.count - 1)
                    } else { next = 0 }
                    inbox.selected = items[next].id
                    queueFocused = true
                }
                .onChange(of: inbox.selected) { id in
                    if let id { proxy.scrollTo(id) }
                }
            }
        }.background(InboxInk.sidebar)
    }

    private func mailbox(_ title: String, processed: Bool) -> some View {
        let active = inbox.showingProcessed == processed
        let pending = inbox.cache.pendingCount
        let count = processed ? inbox.cache.reviews.count - pending : pending
        return Button {
            inbox.showingProcessed = processed
        } label: {
            HStack(spacing: 6) {
                Text(title)
                Text(String(count)).font(size.metaFont.monospacedDigit()).foregroundStyle(InboxInk.muted)
            }
            .font(size.controlFont).frame(maxWidth: .infinity).padding(.vertical, 6)
            .foregroundStyle(active ? InboxInk.ink : InboxInk.muted)
            .background(active ? InboxInk.surface : .clear, in: RoundedRectangle(cornerRadius: 6))
            .contentShape(Rectangle())
        }.buttonStyle(.plain)
            .accessibilityLabel("\(title), \(count) reviews")
            .accessibilityAddTraits(active ? .isSelected : [])
    }

    private func requestRow(_ item: Review) -> some View {
        let selected = inbox.selected == item.id
        let blocked = item.smoke.filter { $0.status == "blocked" }.count
        var metadata = Text("#\(String(item.number))")
        if item.processed {
            metadata = metadata + Text(item.reviewed ? " · Reviewed" : " · Ignored")
        }
        if let count = item.reportedFindings {
            metadata = metadata + Text(" · \(count) finding\(count == 1 ? "" : "s")")
        }
        if let label = item.processingLabel {
            metadata = Text("#\(String(item.number)) · \(label)")
        } else if inbox.statusLine(for: item) == nil && (blocked > 0 || item.incomplete || item.smoke.isEmpty) {
            let status = blocked > 0 ? "\(blocked) blocked" : (item.incomplete ? "Incomplete" : "No smoke results")
            metadata = metadata + Text(" · ") + Text(status).foregroundColor(InboxInk.warning)
        }
        if let author = item.author {
            metadata = metadata + Text(" · @\(author)")
        }
        return VStack(alignment: .leading, spacing: 4) {
            Text(item.title).font(size.rowFont).foregroundStyle(InboxInk.ink)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 5) {
                if item.showsProcessingSpinner {
                    ProgressView().controlSize(.mini).accessibilityHidden(true)
                }
                metadata.fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if let date = item.requestDate {
                    Text(date, format: .dateTime.hour().minute()).fixedSize()
                }
            }.font(size.metaFont.monospacedDigit()).foregroundStyle(InboxInk.muted)
            if let status = inbox.statusLine(for: item), !item.inProgress {
                Text(status).font(size.metaFont).foregroundStyle(item.processed ? InboxInk.muted : InboxInk.warning)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 9).padding(.vertical, 10)
        .background(selected ? InboxInk.selection : (hovered == item.id ? InboxInk.rule.opacity(0.36) : .clear),
                    in: RoundedRectangle(cornerRadius: 7))
        .overlay {
            if selected && queueFocused {
                RoundedRectangle(cornerRadius: 7).strokeBorder(InboxInk.accent.opacity(0.65))
            }
        }
        .padding(.horizontal, 9)
        .contentShape(Rectangle())
    }

    @ViewBuilder private var feedback: some View {
        VStack(alignment: .leading, spacing: 5) {
            if let activity = backgroundActivity { ActivityLabel(activity) }
            if let failure = inbox.cleanupFailure {
                cleanupFeedback(failure)
            }
            if let problem = inbox.error {
                HStack(alignment: .top, spacing: 8) {
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(InboxInk.warning)
                    Text(problem).lineLimit(4).textSelection(.enabled)
                    Spacer(minLength: 8)
                    Button("Refresh Inbox") { Task { await inbox.refresh() } }.disabled(inbox.busy)
                }
            }
            if let notice = inbox.notice { Text(notice) }
            if inbox.authorization == .denied {
                Button("Enable notifications…") {
                    if let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") { NSWorkspace.shared.open(url) }
                }
            }
        }.font(size.metaFont).frame(maxWidth: .infinity, alignment: .leading)
    }

    private func cleanupFeedback(_ failure: Inbox.CleanupFailure) -> some View {
        HStack(alignment: .top, spacing: 9) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(InboxInk.warning)
            VStack(alignment: .leading, spacing: 3) {
                Text(failure.markedReview
                     ? "#\(failure.item.number) is reviewed. Its data is still on \(inbox.location.host)."
                     : "Couldn’t remove review data for #\(failure.item.number)")
                    .fontWeight(.semibold)
                Text(failure.reason).foregroundStyle(InboxInk.muted).lineLimit(4).textSelection(.enabled)
            }
            Spacer(minLength: 8)
            Button("Retry Cleanup") {
                Task { await inbox.act(failure.command, on: failure.item) }
            }.disabled(inbox.busy)
            Button { inbox.cleanupFailure = nil } label: { Image(systemName: "xmark") }
                .buttonStyle(.plain).accessibilityLabel("Dismiss cleanup error")
        }
    }
}

private struct QueueFocusEffect: ViewModifier {
    @ViewBuilder func body(content: Content) -> some View {
        if #available(macOS 14, *) { content.focusEffectDisabled() }
        else { content }
    }
}
