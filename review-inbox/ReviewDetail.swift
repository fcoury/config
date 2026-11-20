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
        GeometryReader { geometry in
            let margin = min(38, max(20, geometry.size.width * 0.05))
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    header.padding(.bottom, 24)
                    Hairline()
                    findings.padding(.vertical, 13)
                    Hairline()
                    smoke.padding(.top, 13)
                    if !item.note.isEmpty { runDetails.padding(.top, 18) }
                    Hairline().padding(.top, 20)
                    actions.padding(.top, 16)
                }
                .frame(maxWidth: 700, alignment: .leading)
                .padding(margin)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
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
            }.font(size.metaFont).foregroundStyle(InboxInk.muted)
            Text(item.title).font(size.titleFont).foregroundStyle(InboxInk.ink)
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 17) { links }.fixedSize()
                VStack(alignment: .leading, spacing: 8) { links }
            }.padding(.top, 4)
        }
    }

    @ViewBuilder private var links: some View {
        source("GitHub PR", symbol: "chevron.left.forwardslash.chevron.right", url: item.github)
        source("Flow", symbol: "square.2.layers.3d", url: item.flow)
        Button { item.openRequest() } label: {
            Label("Slack request", systemImage: "bubble.left")
        }
        .font(size.controlFont).buttonStyle(.plain).foregroundStyle(InboxInk.accent)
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
                    if !check.observed.isEmpty {
                        Text(check.observed).foregroundStyle(InboxInk.muted).textSelection(.enabled)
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
                    deleteButton
                }.fixedSize()
                VStack(alignment: .leading, spacing: 10) {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 12) { reviewButtons }.fixedSize()
                        VStack(alignment: .leading, spacing: 9) { reviewButtons }
                    }
                    deleteButton
                }
            }
            .font(size.controlFont).disabled(inbox.busy)
            if item.checked {
                Text("✅ on the original Slack request").font(size.metaFont).foregroundStyle(InboxInk.muted)
            }
        }
    }

    @ViewBuilder private var reviewButtons: some View {
        Button {
            Task { await inbox.act(item.reviewed ? .reopen : .markLocal, on: item) }
        } label: {
            Label(item.reviewed ? "Move to Inbox" : "Mark reviewed",
                  systemImage: item.reviewed ? "tray.and.arrow.down" : "checkmark")
        }
        .buttonStyle(InboxButtonStyle(prominent: true))
        .help(item.reviewed ? "Return this review to Inbox" : "Move this review to Reviewed in Review Inbox")

        if !item.checked {
            Button(item.reviewed ? "Add ✅ on Slack" : "Mark reviewed on Slack") {
                Task { await inbox.act(.mark, on: item) }
            }
            .buttonStyle(InboxButtonStyle())
            .help(item.reviewed ? "Add ✅ to the original Slack request" : "Add ✅ to the original Slack request and move this review to Reviewed")
        }
    }

    private var deleteButton: some View {
        Button("Delete review…", role: .destructive) {
            Task { await inbox.act(.size, on: item) }
        }
        .buttonStyle(.plain).foregroundStyle(InboxInk.muted)
        .help("Delete this review and its run files on oai…")
    }
}
