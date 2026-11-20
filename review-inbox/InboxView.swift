import SwiftUI

struct InboxView: View {
    @ObservedObject var inbox: Inbox
    @ObservedObject var display: DisplayPreferences
    @FocusState private var queueFocused: Bool
    @State private var hovered: Int?
    private var size: InboxTextSize { display.textSize }

    var body: some View {
        VStack(spacing: 0) {
            GeometryReader { bounds in
                let width = min(max(246, bounds.size.width * 0.32), 350)
                HSplitView {
                    sidebar.frame(minWidth: 246, idealWidth: width, maxWidth: width)
                    readingPane.frame(minWidth: 380, maxWidth: .infinity)
                        .background(InboxInk.paper)
                }
            }
            if inbox.error != nil || inbox.notice != nil || inbox.authorization == .denied {
                Hairline()
                feedback.padding(.horizontal, 16).padding(.vertical, 7)
            }
        }
        .font(size.bodyFont).foregroundStyle(InboxInk.ink).tint(InboxInk.accent)
        .background(InboxInk.paper)
        .onChange(of: inbox.reviewed) { _ in inbox.selectFirst() }
        .alert(item: $inbox.deletion) { deletion in
            let bytes = ByteCountFormatter.string(fromByteCount: deletion.bytes, countStyle: .file)
            return Alert(title: Text("Delete review #\(String(deletion.number))?"),
                         message: Text("This removes the inbox item and its worktrees, logs and smoke evidence on oai (\(bytes))."),
                         primaryButton: .destructive(Text("Delete review and files")) {
                             if let item = inbox.cache.reviews.first(where: { $0.id == deletion.id }) {
                                 Task { await inbox.act(.delete, on: item) }
                             }
                         }, secondaryButton: .cancel())
        }
        .frame(minWidth: 710, minHeight: 420)
    }

    @ViewBuilder private var readingPane: some View {
        if let item = inbox.detail {
            ReviewDetail(inbox: inbox, item: item, size: size).id(item.id)
        } else {
            VStack(spacing: 14) {
                Image(systemName: inbox.reviewed ? "checkmark.circle" : "tray")
                    .font(size.titleFont).foregroundStyle(InboxInk.accent)
                Text(inbox.cache.lastSync == nil ? "Connecting to oai…" :
                     (inbox.reviewed ? "No reviewed items" : "You’re all caught up"))
                    .font(size.headingFont)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 4) {
                mailbox("Inbox", reviewed: false)
                mailbox("Reviewed", reviewed: true)
            }
            .padding(3)
            .background(InboxInk.rule.opacity(0.42), in: RoundedRectangle(cornerRadius: 9))
            .padding(.horizontal, 14).padding(.top, 16)
            let days = Dictionary(grouping: inbox.visible) { item in
                item.requestDate.map { Calendar.current.startOfDay(for: $0) }
            }.sorted { ($0.key ?? .distantFuture) < ($1.key ?? .distantFuture) }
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
                                    .simultaneousGesture(TapGesture(count: 2).onEnded {
                                        item.openRequest()
                                    })
                                    .accessibilityAction(named: Text("Open Slack request")) {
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
                                        Text("Oldest first").fontWeight(.regular)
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

    private func mailbox(_ title: String, reviewed: Bool) -> some View {
        let active = inbox.reviewed == reviewed
        let count = inbox.cache.reviews.filter { $0.reviewed == reviewed }.count
        return Button {
            inbox.reviewed = reviewed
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
        let failed = item.smoke.filter { $0.status == "failed" }.count
        let blocked = item.smoke.filter { $0.status == "blocked" }.count
        var metadata = Text("#\(String(item.number))")
        if let count = item.reportedFindings {
            metadata = metadata + Text(" · \(count) finding\(count == 1 ? "" : "s")")
        }
        if failed > 0 {
            metadata = metadata + Text(" · ") + Text("\(failed) failed").foregroundColor(InboxInk.failure)
        }
        if blocked > 0 || item.incomplete || item.smoke.isEmpty {
            let status = blocked > 0 ? "\(blocked) blocked" : (item.incomplete ? "Incomplete" : "No smoke results")
            metadata = metadata + Text(" · ") + Text(status).foregroundColor(InboxInk.warning)
        }
        return VStack(alignment: .leading, spacing: 4) {
            Text(item.title).font(size.rowFont).foregroundStyle(InboxInk.ink)
                .fixedSize(horizontal: false, vertical: true)
            HStack(alignment: .firstTextBaseline, spacing: 5) {
                metadata.fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if let date = item.requestDate {
                    Text(date, format: .dateTime.hour().minute()).fixedSize()
                }
            }.font(size.metaFont.monospacedDigit()).foregroundStyle(InboxInk.muted)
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
            if let problem = inbox.error {
                HStack {
                    Image(systemName: "exclamationmark.triangle").foregroundStyle(InboxInk.warning)
                    ScrollView { Text(problem).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                        .frame(idealHeight: 32, maxHeight: 64)
                    Button("Retry") { Task { await inbox.refresh() } }.disabled(inbox.busy)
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
}

private extension Review {
    var requestDate: Date? {
        guard let seconds = Double(ts), seconds.isFinite else { return nil }
        return Date(timeIntervalSince1970: seconds)
    }
}

private struct QueueFocusEffect: ViewModifier {
    @ViewBuilder func body(content: Content) -> some View {
        if #available(macOS 14, *) { content.focusEffectDisabled() }
        else { content }
    }
}
