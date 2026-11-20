import SwiftUI

struct ReviewDetail: View {
    @ObservedObject var inbox: Inbox
    let item: Review
    let size: InboxTextSize
    @State private var showsNote: Bool

    init(inbox: Inbox, item: Review, size: InboxTextSize) {
        self.inbox = inbox
        self.item = item
        self.size = size
        // When no smoke scenario explains the incomplete run, show the watcher's reason.
        _showsNote = State(initialValue: item.incomplete && item.smoke.allSatisfy { $0.status == "passed" })
    }

    var body: some View {
        ScrollViewReader { scroll in
            GeometryReader { geometry in
                let margin = min(38, max(20, geometry.size.width * 0.05))
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        header.padding(.bottom, 24)
                        Hairline()
                        if let selection = item.selection {
                            PRSelectionView(inbox: inbox, item: item, selection: selection, size: size)
                                .id(selection.revision)
                                .padding(.top, 16)
                        } else {
                            if let related = item.relatedRequests, !related.isEmpty {
                                sharedRequest(related).padding(.vertical, 12)
                                Hairline()
                            }
                            if let label = item.processingLabel {
                                processing(label).padding(.top, 16)
                            } else {
                                nextAction(scroll: scroll)
                                findings.padding(.vertical, 13)
                                Hairline()
                                smoke.padding(.top, 13).id("smoke-checks")
                                if let previous = item.previousFindings, !previous.isEmpty {
                                    previousFindings(previous).padding(.top, 20)
                                }
                                if !item.note.isEmpty { runDetails.padding(.top, 18) }
                                Hairline().padding(.top, 20)
                                if showsComposer {
                                    ReviewComposer(inbox: inbox, item: item, target: inbox.location, size: size)
                                        .id(item.draftKey)
                                        .padding(.top, 16)
                                }
                                actions.padding(.top, 16)
                            }
                        }
                    }
                    .frame(maxWidth: 700, alignment: .leading)
                    .padding(margin)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
    }

    private var showsComposer: Bool {
        !item.processed && !item.inProgress && (item.outcome == nil || item.outcome?.code == "worker_failed")
    }

    @ViewBuilder
    private func nextAction(scroll: ScrollViewProxy) -> some View {
        if !item.processed && item.cleanupError == nil, let head = inbox.headStatuses[item.draftKey],
           head.stale || head.state != "OPEN" {
            VStack(alignment: .leading, spacing: 8) {
                Label(head.state == "OPEN" ? "New commits" : "PR \(head.state.lowercased())",
                      systemImage: "arrow.triangle.branch").font(size.headingFont)
                if head.state == "OPEN" {
                    Text("Reviewed \(head.reviewedHead.prefix(12)) · Latest \(head.currentHead.prefix(12))")
                        .foregroundStyle(InboxInk.muted)
                    Button("Review latest commit") {
                        let target = inbox.location
                        Task {
                            do { try await inbox.reviewLatest(item, status: head, at: target) }
                            catch { inbox.error = error.localizedDescription }
                        }
                    }.buttonStyle(InboxButtonStyle(prominent: true))
                } else if item.canIgnore {
                    Button("Ignore & remove data…", role: .destructive) {
                        Task { await inbox.prepareRemoval(of: item, command: .ignore) }
                    }.buttonStyle(InboxButtonStyle(prominent: true))
                }
            }
            .disabled(inbox.busy).font(size.controlFont)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14).background(InboxInk.surface, in: RoundedRectangle(cornerRadius: 9))
            .padding(.top, 14)
        } else if let status = item.statusLine, !item.processed || item.cleanupError != nil {
            VStack(alignment: .leading, spacing: 8) {
                let failed = item.smoke.filter { $0.status == "failed" }
                let title = item.cleanupError != nil ? "Cleanup incomplete" : item.outcome?.title
                    ?? "\(failed.count) smoke \(failed.count == 1 ? "check" : "checks") failed"
                Label(title, systemImage: "exclamationmark.circle")
                    .font(size.headingFont).foregroundStyle(InboxInk.warning)
                Text(item.cleanupError?.detail ?? item.outcome?.message ?? failed.map(\.name).joined(separator: " · "))
                    .font(size.bodyFont).foregroundStyle(InboxInk.muted).textSelection(.enabled)
                if let cleanup = item.cleanupError, let command = Remote.Command(rawValue: cleanup.command) {
                    Button("Retry cleanup") { Task { await inbox.act(command, on: item) } }
                        .buttonStyle(InboxButtonStyle(prominent: true))
                } else if let outcome = item.outcome {
                    if outcome.suggestsIgnore && item.canIgnore {
                        Button("Ignore & remove data…", role: .destructive) {
                            Task { await inbox.prepareRemoval(of: item, command: .ignore) }
                        }.buttonStyle(InboxButtonStyle(prominent: true))
                    } else if outcome.code == "worker_failed" {
                        Button("Retry review") { Task { await inbox.act(.retry, on: item) } }
                            .buttonStyle(InboxButtonStyle(prominent: true))
                    } else if outcome.code == "request_changed" || outcome.code == "assignment_unclear" {
                        Button("Open Slack request") { item.openRequest() }.buttonStyle(InboxButtonStyle())
                    }
                    if let url = outcome.url ?? (outcome.code == "older_review" ? item.github : nil) {
                        Link("Inspect existing review ↗", destination: url)
                            .foregroundStyle(InboxInk.accent)
                    }
                } else {
                    Button("View failed checks") { withAnimation { scroll.scrollTo("smoke-checks", anchor: .top) } }
                        .buttonStyle(InboxButtonStyle())
                }
            }
            .disabled(inbox.busy)
            .font(size.controlFont)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14)
            .background(InboxInk.surface, in: RoundedRectangle(cornerRadius: 9))
            .padding(.top, 14)
            .accessibilityElement(children: .contain)
            .accessibilityLabel(status)
        }
    }

    private func previousFindings(_ previous: [Review.PreviousFinding]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Findings from the previous review").font(size.headingFont)
            if let head = item.previousHead {
                Text("Reassessed from \(head.prefix(12))").font(size.metaFont).foregroundStyle(InboxInk.muted)
            }
            ForEach(Array(previous.enumerated()), id: \.offset) { _, finding in
                DisclosureGroup {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(finding.body).textSelection(.enabled)
                        Text(finding.reason).foregroundStyle(InboxInk.muted).textSelection(.enabled)
                    }.font(size.bodyFont).padding(.top, 5)
                } label: {
                    HStack {
                        Text(finding.path + (finding.line.map { ":\($0)" } ?? "")).lineLimit(1)
                        Spacer()
                        Text(finding.verdict == "fixed" ? "Fixed" : finding.verdict == "still_applies" ? "Still applies" : "Needs checking")
                            .foregroundStyle(finding.verdict == "fixed" ? InboxInk.muted : InboxInk.warning)
                    }.font(size.metaFont)
                }
            }
        }
    }

    private func sharedRequest(_ related: [Review.RelatedRequest]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Other PRs in this Slack request").font(size.headingFont)
            ForEach(related) { request in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    let number = "#\(request.number)"
                    let title = request.repo == item.repo ? number : "\(request.repo) \(number)"
                    if inbox.cache.reviews.contains(where: { $0.id == request.id }) {
                        Button(title) { inbox.open(request.id) }
                            .buttonStyle(.plain).foregroundStyle(InboxInk.accent)
                    } else {
                        source(title, symbol: "arrow.up.right", url: request.github)
                    }
                    Spacer(minLength: 8)
                    Text(request.status).font(size.metaFont).foregroundStyle(InboxInk.muted)
                }
            }
        }
        .font(size.controlFont)
    }

    private func processing(_ label: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if item.showsProcessingSpinner {
                ActivityLabel(label).font(size.headingFont)
            } else {
                Label(label, systemImage: "clock").font(size.headingFont)
                Text("Waiting for the watcher on \(inbox.location.host).")
                    .foregroundStyle(InboxInk.muted)
            }
            if let finished = item.codeFinished {
                worker("Code review", finished: finished)
            }
            if let finished = item.smokeFinished {
                worker("Smoke checks", finished: finished)
            }
        }
        .font(size.controlFont)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(InboxInk.surface, in: RoundedRectangle(cornerRadius: 9))
        .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(InboxInk.rule).allowsHitTesting(false) }
    }

    private func worker(_ title: String, finished: Bool) -> some View {
        HStack {
            Text(title)
            Spacer()
            Text(finished ? "Finished" : "Pending").foregroundStyle(InboxInk.muted)
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Image(systemName: "point.topleft.down.curvedto.point.bottomright.up")
                    .accessibilityHidden(true)
                Text(item.repo)
                Text("·")
                Text("#\(String(item.number))").fontWeight(.semibold)
                if item.processed {
                    Text("·")
                    Text(item.reviewed ? "Reviewed" : "Ignored")
                }
                if let head = item.reviewedHead, !item.inProgress {
                    Text("·")
                    Text(String(head.prefix(12))).monospaced()
                        .help("Reviewed commit \(head)")
                        .accessibilityLabel("Reviewed commit \(head)")
                }
            }.font(size.metaFont).foregroundStyle(InboxInk.muted)
            Text(item.title).font(size.titleFont).foregroundStyle(InboxInk.ink)
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            if let author = item.author {
                Label("@\(author)", systemImage: "person")
                    .font(size.metaFont).foregroundStyle(InboxInk.muted)
                    .accessibilityLabel("PR author: \(author)")
            }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 17) { links }.fixedSize()
                VStack(alignment: .leading, spacing: 8) { links }
            }.padding(.top, 4)
            if !item.inProgress {
                HStack(spacing: 10) {
                    Button {
                        Task { await inbox.openCodex(for: item) }
                    } label: {
                        Label("Open in Codex", systemImage: "terminal")
                    }
                    .buttonStyle(InboxButtonStyle())
                    .disabled(inbox.busy || item.canOpenCodex != true)
                    .help(item.canOpenCodex == true ? "Open the reviewed checkout on \(inbox.location.host)"
                          : "The reviewed checkout is unavailable")
                    if case .review(let active, let activity) = inbox.operation,
                       active.id == item.id, activity == "Opening Codex…" {
                        ActivityLabel(activity).font(size.metaFont)
                    }
                }.font(size.controlFont)
            }
        }
    }

    @ViewBuilder private var links: some View {
        source("GitHub PR", symbol: "chevron.left.forwardslash.chevron.right", url: item.github)
        source("Flow", symbol: "square.2.layers.3d", url: item.flow)
        if item.slack != nil {
            Button { item.openRequest() } label: {
                Label("Slack request", systemImage: "bubble.left")
            }
            .font(size.controlFont).buttonStyle(.plain).foregroundStyle(InboxInk.accent)
        }
    }

    private func source(_ label: String, symbol: String, url: URL) -> some View {
        Link(destination: url) {
            HStack(spacing: 5) {
                Image(systemName: symbol).accessibilityHidden(true)
                Text(label)
            }
        }
        .font(size.controlFont).buttonStyle(.plain).foregroundStyle(InboxInk.accent)
    }

    private var findings: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text("Code findings").font(size.headingFont)
            Spacer(minLength: 0)
            if item.reportedFindings == nil {
                Text("Unavailable").font(size.metaFont).foregroundStyle(InboxInk.muted)
            }
            Link(destination: item.github.appendingPathComponent("files")) {
                HStack(spacing: 3) {
                    Text(item.reportedFindings.map { "\($0) finding\($0 == 1 ? "" : "s")" } ?? "View diff")
                    Image(systemName: "arrow.up.right").imageScale(.small).accessibilityHidden(true)
                }
            }
            .font(size.controlFont).buttonStyle(.plain).foregroundStyle(InboxInk.accent)
            .help("View the diff on GitHub").accessibilityHint("Opens the diff on GitHub")
        }
    }

    private var smoke: some View {
        let exceptions = item.smoke.filter { $0.status != "passed" }
        let checks = exceptions + item.smoke.filter { $0.status == "passed" }
        let summary: (String, Color)
        if checks.isEmpty {
            summary = item.incomplete ? ("Incomplete", InboxInk.warning) : ("No scenarios reported", InboxInk.muted)
        } else if exceptions.isEmpty {
            summary = ("\(checks.count) passed", InboxInk.success)
        } else {
            let groups = Dictionary(grouping: exceptions, by: \.status)
            let text = groups.sorted { $0.key < $1.key }
                .map { "\($0.value.count) \($0.key)" }.joined(separator: " · ")
            summary = (text, groups["failed"] == nil ? InboxInk.warning : InboxInk.failure)
        }

        return VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text("Smoke checks").font(size.headingFont)
                Spacer(minLength: 0)
                Text(summary.0).font(size.controlFont).foregroundStyle(summary.1)
            }
            ForEach(Array(checks.enumerated()), id: \.offset) { _, check in
                smokeRow(check)
            }
        }
    }

    private func smokeRow(_ check: Review.Smoke) -> some View {
        let passed = check.status == "passed"
        let failed = check.status == "failed"
        let color = passed ? InboxInk.success : (failed ? InboxInk.failure : InboxInk.warning)
        return HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: passed ? "checkmark.circle" : (failed ? "xmark.circle" : "exclamationmark.circle"))
                .font(size.controlFont).foregroundStyle(color)
                .accessibilityLabel("Passed").accessibilityHidden(!passed)
            VStack(alignment: .leading, spacing: 4) {
                if passed {
                    Text(check.name)
                } else {
                    (Text("\(check.status.capitalized) · ").fontWeight(.semibold).foregroundColor(color) + Text(check.name))
                    if let expected = check.expected, !expected.isEmpty {
                        Text("Expected: \(expected)").foregroundStyle(InboxInk.muted).textSelection(.enabled)
                    }
                    if !check.observed.isEmpty {
                        Text("Observed: \(check.observed)").foregroundStyle(InboxInk.muted).textSelection(.enabled)
                    }
                }
            }.font(size.bodyFont)
        }
    }

    private var runDetails: some View {
        DisclosureGroup(isExpanded: $showsNote) {
            Text(item.note).font(size.bodyFont).foregroundStyle(InboxInk.muted)
                .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                .padding(.top, 5)
        } label: {
            HStack(spacing: 5) {
                Text("Run details")
                if item.incomplete { Text("· Incomplete").foregroundStyle(InboxInk.warning) }
            }.font(size.controlFont).foregroundStyle(InboxInk.muted)
        }.tint(InboxInk.muted)
    }

    private var actions: some View {
        VStack(alignment: .leading, spacing: 8) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) {
                    reviewButtons
                    cleanupButtons
                }.fixedSize()
                VStack(alignment: .leading, spacing: 10) {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 12) { reviewButtons }.fixedSize()
                        VStack(alignment: .leading, spacing: 9) { reviewButtons }
                    }
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 12) { cleanupButtons }.fixedSize()
                        VStack(alignment: .leading, spacing: 9) { cleanupButtons }
                    }
                }
            }
            .font(size.controlFont).disabled(inbox.busy)
            if !showsComposer, case .review(let active, let activity) = inbox.operation, active.id == item.id {
                ActivityLabel(activity).font(size.metaFont)
            }
            if item.checked {
                Text("✅ on the original Slack request").font(size.metaFont).foregroundStyle(InboxInk.muted)
            }
            if let reviewURL = item.githubReview {
                Link("View submitted review on GitHub ↗", destination: reviewURL)
                    .font(size.metaFont).foregroundStyle(InboxInk.accent)
            }
            if item.dataRemoved == true {
                Text("Review data removed from \(inbox.location.host).").font(size.metaFont).foregroundStyle(InboxInk.muted)
            }
            if let reason = item.retryReason {
                Label("Retry skipped · \(reason)", systemImage: "exclamationmark.circle")
                    .font(size.metaFont).foregroundStyle(InboxInk.warning)
            }
        }
    }

    @ViewBuilder private var reviewButtons: some View {
        if item.processed {
            Button {
                Task { await inbox.act(.reopen, on: item) }
            } label: {
                Label("Move to Inbox", systemImage: "tray.and.arrow.down")
            }
            .buttonStyle(InboxButtonStyle(prominent: true))
            if item.reviewed && item.slack != nil && !item.checked {
                Button("Add ✅ on Slack") { Task { await inbox.act(.mark, on: item) } }
                    .buttonStyle(InboxButtonStyle())
                    .help("Add ✅ to the original Slack request")
            }
        } else {
            if item.canIgnore && item.outcome?.suggestsIgnore != true {
                removalButton("Mark as ignored…", command: .ignore)
            }
            if item.incomplete && item.outcome == nil && item.githubReview == nil {
                Button("Retry Review") { Task { await inbox.act(.retry, on: item) } }
                    .buttonStyle(InboxButtonStyle())
            }
        }
    }

    @ViewBuilder private var cleanupButtons: some View {
        if item.dataRemoved != true {
            removalButton("Remove review data…", command: .clean)
        }
        removalButton("Delete review…", command: .delete)
    }

    private func removalButton(_ title: String, command: Remote.Command) -> some View {
        Button(title, role: .destructive) {
            Task { await inbox.prepareRemoval(of: item, command: command) }
        }
        .buttonStyle(.plain).foregroundStyle(InboxInk.muted)
    }
}

private struct PRSelectionView: View {
    @ObservedObject var inbox: Inbox
    let item: Review
    let selection: Review.Selection
    let size: InboxTextSize
    @State private var choices: Set<Int> = []
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if selection.pending {
                ActivityLabel("Choices saved. Waiting for the watcher…")
            } else {
                Text("The Slack request doesn’t clearly say which of these PRs are yours.")
                    .foregroundStyle(InboxInk.muted)
                if let excerpt = selection.excerpt {
                    DisclosureGroup("Slack message") {
                        Text(excerpt).font(size.metaFont).textSelection(.enabled)
                    }
                }
                ForEach(selection.options) { option in
                    HStack {
                        Toggle(isOn: Binding(
                            get: { choices.contains(option.id) },
                            set: { if $0 { choices.insert(option.id) } else { choices.remove(option.id) } }
                        )) {
                            Text("PR #\(option.number)")
                        }
                        Link("Open on GitHub ↗", destination: option.github).foregroundStyle(InboxInk.accent)
                    }
                }
                if let error { Text(error).foregroundStyle(InboxInk.warning) }
                Button(choices.isEmpty ? "Skip these PRs" : "Review selected PRs") {
                    Task {
                        do { try await inbox.choosePRs(for: item, selection: selection, choices: choices) }
                        catch { self.error = error.localizedDescription }
                    }
                }
                .buttonStyle(InboxButtonStyle(prominent: !choices.isEmpty))
                .disabled(inbox.busy)
            }
        }.font(size.controlFont)
    }
}

private struct ReviewComposer: View {
    @ObservedObject var inbox: Inbox
    let item: Review
    let target: WatcherLocation
    let size: InboxTextSize
    @FocusState private var messageFocused: Bool
    @State private var bodyText = ""
    @State private var findings: ComposerFindings?
    @State private var findingsError: String?
    @State private var draftResult: DraftFindingsResult?
    @State private var draftError: String?
    @State private var savingDrafts = false
    @State private var notifySlack = true
    @State private var removeData = true
    @State private var submitting = false
    @State private var problem: String?
    @State private var headStatus: ReviewHeadStatus?
    @State private var headError: String?
    @State private var checkingHead = false
    @State private var confirmingReplacement = false
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 15) {
                Text(item.canSubmit == true ? "GitHub review" : "Finish review")
                    .font(size.headingFont).accessibilityAddTraits(.isHeader)
                if item.canSubmit == true {
                    versionStatus
                    findingsPane
                    editor
                }
                followUp
            }.padding(16)
            Hairline()
            footer.padding(.horizontal, 16).padding(.vertical, 12)
                .background(InboxInk.sidebar)
        }
        .font(size.controlFont)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(InboxInk.surface)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(InboxInk.rule).allowsHitTesting(false) }
        .disabled(submitting)
        .confirmationDialog("Replace the outdated GitHub draft?", isPresented: $confirmingReplacement, titleVisibility: .visible) {
            Button("Replace outdated draft", role: .destructive) { Task { await addInlineDrafts(replacing: true) } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("This removes the old pending GitHub review and prepares updated inline drafts. The previous findings remain in this review until you remove its data. Nothing is submitted.")
        }
        .task {
            let draft = inbox.reviewDrafts[item.draftKey] ?? .init()
            bodyText = draft.message ?? item.approvalText ?? ""
            notifySlack = draft.notifySlack
            removeData = draft.removeData
            if item.canSubmit == true { await loadFindings() }
        }
        .task(id: item.reviewedHead) { if item.canSubmit == true { await checkHead() } }
        .onChange(of: scenePhase) { phase in
            if phase == .active && item.canSubmit == true { Task { await checkHead() } }
        }
        .onChange(of: item.approvalText) { text in
            if inbox.reviewDrafts[item.draftKey]?.message == nil && !submitting { bodyText = text ?? "" }
        }
    }

    @ViewBuilder private var versionStatus: some View {
        if let status = headStatus, status.stale {
            VStack(alignment: .leading, spacing: 9) {
                Label("This PR has new commits. Your review may be outdated.", systemImage: "arrow.triangle.branch")
                    .font(size.headingFont)
                Text("Reviewed \(status.reviewedHead.prefix(12)) · Latest \(status.currentHead.prefix(12))")
                    .font(size.metaFont).foregroundStyle(InboxInk.muted).monospaced()
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) { versionActions(status) }
                    VStack(alignment: .leading, spacing: 8) { versionActions(status) }
                }
            }
            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(InboxInk.sidebar, in: RoundedRectangle(cornerRadius: 8))
        } else if let status = headStatus, status.state != "OPEN" {
            Label("This PR is \(status.state.lowercased()).", systemImage: "exclamationmark.triangle")
                .foregroundStyle(InboxInk.warning)
        } else if let headError {
            HStack {
                Text(headError).foregroundStyle(InboxInk.warning)
                Button("Check again") { Task { await checkHead() } }.buttonStyle(InboxButtonStyle(compact: true))
            }.font(size.metaFont)
        } else if checkingHead && headStatus == nil {
            ActivityLabel("Checking latest commit…").font(size.metaFont)
        }
    }

    @ViewBuilder private func versionActions(_ status: ReviewHeadStatus) -> some View {
        Button("Review latest version") {
            Task {
                do { try await inbox.reviewLatest(item, status: status, at: target) }
                catch { problem = error.localizedDescription; await checkHead() }
            }
        }
        .buttonStyle(InboxButtonStyle(prominent: true, compact: true))
        .disabled(inbox.busy || status.state != "OPEN")
        if let compare = URL(string: "https://github.com/\(item.repo)/compare/\(status.reviewedHead)...\(status.currentHead)") {
            Link("Compare changes", destination: compare).buttonStyle(InboxButtonStyle(compact: true))
        }
        Link("Open GitHub", destination: item.github).buttonStyle(InboxButtonStyle(compact: true))
    }

    private var followUp: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 18) { followUpOptions }.fixedSize()
            VStack(alignment: .leading, spacing: 8) { followUpOptions }
        }.toggleStyle(.checkbox)
    }

    @ViewBuilder private var followUpOptions: some View {
        if item.slack != nil && !item.checked {
            Toggle("Notify on Slack", isOn: Binding(get: { notifySlack }, set: { value in
                notifySlack = value
                inbox.reviewDrafts[item.draftKey, default: .init()].notifySlack = value
            }))
                .help("Add ✅ to the original Slack request")
        }
        if item.dataRemoved != true {
            Toggle("Remove data", isOn: Binding(get: { removeData }, set: { value in
                removeData = value
                inbox.reviewDrafts[item.draftKey, default: .init()].removeData = value
            }))
                .help("Close review sessions and remove worktrees, logs, and smoke evidence on \(target.host)")
        }
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            if item.canSubmit == true && item.incomplete {
                Label("The automated review is incomplete.", systemImage: "exclamationmark.triangle")
                    .font(size.metaFont).foregroundStyle(InboxInk.warning)
            }
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle")
                    .font(size.metaFont).foregroundStyle(InboxInk.warning).textSelection(.enabled)
            }
            if case .review(let active, let activity) = inbox.operation, active.id == item.id {
                ActivityLabel(activity).font(size.metaFont)
            }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) {
                    markButton.fixedSize()
                    Spacer(minLength: 8)
                    HStack(spacing: 8) { submitButtons }.fixedSize()
                }
                VStack(alignment: .trailing, spacing: 8) {
                    markButton.frame(maxWidth: .infinity, alignment: .leading)
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 8) { submitButtons }.fixedSize()
                        VStack(alignment: .trailing, spacing: 8) { submitButtons }
                    }
                }
            }.disabled(inbox.busy)
        }
    }

    private var markButton: some View {
        Button("Mark reviewed") { finish(nil) }
            .buttonStyle(InboxButtonStyle(prominent: item.canSubmit != true, compact: true))
            .help("Move to Processed as reviewed")
    }

    @ViewBuilder private var submitButtons: some View {
        if item.canSubmit == true {
            ForEach([GitHubReviewAction.comment, .requestChanges, .approve]) { action in
                Button(action.label) { finish(action) }
                    .buttonStyle(InboxButtonStyle(prominent: action == .approve && headStatus?.stale != true, compact: true))
                    .disabled(headStatus == nil || headStatus?.stale == true || headStatus?.state != "OPEN" ||
                              (requiresMessage(action) && message(for: action).isEmpty))
            }
        }
    }

    private var findingsPane: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let findings {
                if item.outdatedDraft == true {
                    Text("Your previous GitHub draft is still pending. Compare the reassessed findings before replacing it.")
                        .foregroundStyle(InboxInk.warning)
                    Button("Replace outdated draft…") { confirmingReplacement = true }
                        .buttonStyle(InboxButtonStyle(compact: true))
                        .disabled(inbox.busy || savingDrafts || headStatus?.stale != false || headStatus?.state != "OPEN")
                }
                if findings.draftUnavailable {
                    Text("Couldn’t verify the pending inline comments. Check the draft on GitHub.")
                        .foregroundStyle(InboxInk.warning)
                }
                if findings.findingsUnavailable {
                    Text("Some findings are unavailable in the inbox.").foregroundStyle(InboxInk.muted)
                }
                if !findings.local.isEmpty && item.outdatedDraft != true {
                    Button {
                        Task { await addInlineDrafts() }
                    } label: {
                        if savingDrafts { ActivityLabel("Saving inline drafts…") }
                        else { Label("Add all as inline drafts", systemImage: "square.and.pencil") }
                    }
                    .buttonStyle(InboxButtonStyle(prominent: false, compact: true))
                    .disabled(inbox.busy || savingDrafts || headStatus == nil || headStatus?.stale == true || headStatus?.state != "OPEN")
                    .help("Save the findings in a pending GitHub review. You can edit and submit them later.")
                }
                if !findings.pending.isEmpty {
                    let count = findings.pending.count
                    Link(destination: item.github.appendingPathComponent("files")) {
                        Label("View \(count) pending draft\(count == 1 ? "" : "s") on GitHub",
                              systemImage: "arrow.up.right.square")
                    }
                    .buttonStyle(InboxButtonStyle(prominent: false, compact: true))
                }
                if !findings.pending.isEmpty || !findings.local.isEmpty {
                    findingGroups(findings)
                } else if !findings.draftUnavailable && !findings.findingsUnavailable {
                    Text("No findings to show.").foregroundStyle(InboxInk.muted)
                }
            } else if let findingsError {
                Text(findingsError).foregroundStyle(InboxInk.warning)
            } else {
                ActivityLabel("Loading findings…")
            }
            if let draftError {
                Text(draftError).font(size.metaFont).foregroundStyle(InboxInk.warning).textSelection(.enabled)
            } else if let draftResult {
                Text(draftResult.summary).font(size.metaFont)
                    .foregroundStyle(draftResult.unplaced > 0 || !draftResult.errors.isEmpty ? InboxInk.warning : InboxInk.muted)
                    .textSelection(.enabled)
            }
        }
    }

    private func findingGroups(_ findings: ComposerFindings) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            findingGroup("Included when you submit", findings.pending)
            findingGroup("\(findings.local.count) saved locally", findings.local)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func findingGroup(_ heading: String, _ comments: [ComposerFindings.Finding]) -> some View {
        if !comments.isEmpty {
            Text(heading).font(size.metaFont).foregroundStyle(InboxInk.muted)
            ForEach(Array(comments.enumerated()), id: \.offset) { _, comment in
                VStack(alignment: .leading, spacing: 5) {
                    Text(comment.path + (comment.line.map { ":\($0)" } ?? ""))
                        .font(size.metaFont.monospaced()).foregroundStyle(InboxInk.muted)
                    Text((try? AttributedString(markdown: comment.body,
                                                options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
                         ?? AttributedString(comment.body))
                        .font(size.bodyFont)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
                .background(InboxInk.paper, in: RoundedRectangle(cornerRadius: 8))
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(InboxInk.rule).allowsHitTesting(false) }
            }
        }
    }

    private var editor: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Review message").font(size.headingFont)
            TextEditor(text: Binding(get: { bodyText }, set: { text in
                bodyText = text
                inbox.reviewDrafts[item.draftKey, default: .init()].message = text
            }))
                .font(size.bodyFont)
                .focused($messageFocused)
                .scrollContentBackground(.hidden)
                .padding(7).frame(height: 104)
                .background(InboxInk.paper, in: RoundedRectangle(cornerRadius: 7))
                .overlay {
                    RoundedRectangle(cornerRadius: 7)
                        .strokeBorder(messageFocused ? InboxInk.accent : InboxInk.rule)
                        .allowsHitTesting(false)
                }
                .accessibilityLabel("Review message")
            if let suggestion = item.approvalText, bodyText == suggestion {
                Text("Suggested text for Approve. Edit it to send a different message.")
                    .font(size.metaFont).foregroundStyle(InboxInk.muted)
            } else if item.approvalUnavailable == true {
                Text("Suggestion unavailable. You can write your own review.")
                    .font(size.metaFont).foregroundStyle(InboxInk.muted)
            } else if item.approvalText == nil {
                Text("Approval suggestion is being prepared. You can write your own review.")
                    .font(size.metaFont).foregroundStyle(InboxInk.muted)
            }
        }
    }

    private var trimmedBody: String { bodyText.trimmingCharacters(in: .whitespacesAndNewlines) }

    private func message(for action: GitHubReviewAction?) -> String {
        if action != .approve && bodyText == item.approvalText { return "" }
        return trimmedBody
    }

    private func requiresMessage(_ action: GitHubReviewAction) -> Bool {
        action == .requestChanges || (action == .comment && item.hasInlineDraft != true)
    }

    private func loadFindings() async {
        do {
            findings = try await inbox.composerFindings(for: item, at: target)
            findingsError = nil
        } catch {
            findings = nil
            findingsError = "Couldn’t load the findings. Open the diff on GitHub."
        }
    }

    private func checkHead() async {
        guard !checkingHead else { return }
        checkingHead = true
        defer { checkingHead = false }
        do {
            headStatus = try await inbox.headStatus(for: item, at: target)
            headError = nil
        } catch {
            headStatus = nil
            headError = "Couldn’t check the latest PR commit."
        }
    }

    private func addInlineDrafts(replacing: Bool = false) async {
        guard !savingDrafts else { return }
        savingDrafts = true
        defer { savingDrafts = false }
        draftError = nil
        draftResult = nil
        do { draftResult = try await inbox.addInlineDrafts(for: item, at: target, replacing: replacing) }
        catch { draftError = error.localizedDescription }
        await loadFindings()
    }

    private func finish(_ action: GitHubReviewAction?) {
        guard !submitting else { return }
        submitting = true
        problem = nil
        let body = message(for: action)
        Task {
            defer { submitting = false }
            do {
                try await inbox.finish(item, at: target, action: action, body: body,
                                       notifySlack: notifySlack, removeData: removeData)
                inbox.reviewDrafts.removeValue(forKey: item.draftKey)
            } catch {
                problem = error.localizedDescription
                if action != nil { await checkHead() }
            }
        }
    }
}
