"""Slack through the user's existing Codex app server, over newline-delimited JSON-RPC."""
import json
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import selection

CHANNEL = "codex-pr-review"
USERNAME = "felipe.coury"
CHECKMARK_REACTIONS = {
    "white_check_mark", "heavy_check_mark", "ballot_box_with_check", "checkmark", "check_mark",
    "✅", "✔", "☑",
}
REPO = r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+"
PR = re.compile(
    rf"https://(?:github\.com/({REPO})/pull/|flow\.apps\.openai\.org/prs/({REPO})/)"
    r"([1-9][0-9]*)(?=$|[/?#>|)\s.,\]])"
)
TS = r"[0-9]{10}\.[0-9]{6}"


@dataclass(frozen=True)
class Message:
    channel: str
    ts: str
    body: str
    author: str = ""
    parent_ts: str = ""


class SlackRejected(RuntimeError):
    """Slack returned a definite rejection for the requested action."""


class Slack:
    def __init__(self):
        self.proc = subprocess.Popen(["codex", "app-server", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.responses = queue.Queue()
        self.seq = 0
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.rpc("initialize", {"clientInfo": {"name": "pr_review_watch", "version": "1"},
                                    "capabilities": {"experimentalApi": True, "explicitGatewayOauth": True}})
            self.write({"method": "initialized"})
            thread = self.rpc("thread/start", {"ephemeral": True, "cwd": str(Path(__file__).resolve().parent),
                                               "sandbox": "read-only", "approvalPolicy": "never"})
            self.thread = thread["thread"]["id"]
            params = {"threadId": self.thread, "serverName": "codex_apps"}
            inventory = self.rpc("mcpServerStatus/list", params)["data"]
            self.names = {k.rsplit("__", 1)[-1].rsplit(".", 1)[-1]: k for server in inventory if server["name"] == "codex_apps"
                          for k in server["tools"]}
            for op in ("read_user_profile", "search_channels", "search_public_and_private",
                       "get_reactions"):
                if "slack_" + op not in self.names:
                    raise RuntimeError(f"Existing Slack connection lacks slack_{op}")
            profile = self.call("read_user_profile", {})["result"]
            if not re.search(r"^Username: " + re.escape(USERNAME) + r"\s*$", profile, re.M):
                raise RuntimeError("Connected Slack account is not @" + USERNAME)
            self.user = field(profile, r"^User ID: ([UW][A-Z0-9]+)$")
            channels = self.call("search_channels", {"keywords": [CHANNEL], "natural_language_query": "",
                                 "channel_types": "public_channel,private_channel"})["results"]
            block = next((b for b in blocks(channels) if f"Name: #{CHANNEL}" in b.splitlines()), "")
            self.channel = field(block, r"^Permalink: .*?/archives/([CG][A-Z0-9]+)\)")
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.proc.stdout:
                self.responses.put(json.loads(line))
        finally:
            self.responses.put(None)

    def close(self):
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()

    def write(self, msg):
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def rpc(self, method, params):
        self.seq += 1
        self.write({"id": self.seq, "method": method, "params": params})
        deadline = time.monotonic() + 90
        while True:
            try:
                msg = self.responses.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise RuntimeError(f"{method} timed out") from None
            if msg is None:
                raise RuntimeError("Codex app server exited during " + method)
            if "method" in msg:
                if "id" in msg:
                    self.write({"id": msg["id"], "error": {"code": -32601, "message": "Unattended client"}})
                continue
            if msg.get("id") == self.seq:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']['message']}")
                return msg["result"]

    def call(self, op, args):
        result = self.rpc("mcpServer/tool/call", {"threadId": self.thread, "server": "codex_apps",
                          "tool": self.names["slack_" + op], "arguments": args})
        data = result.get("structuredContent")
        if isinstance(data, dict) and data.get("ok") is False:
            raise SlackRejected(f"Slack {op} rejected: {data.get('error', 'unknown error')}")
        if result.get("isError"):
            raise RuntimeError("Slack " + op + " failed: " + str(result["content"])[:350])
        if data:
            return data
        return json.loads(result["content"][0]["text"])

    def messages(self, start, end):
        opts = {"filters": f"in:<#{self.channel}>", "natural_language_query": "", "after": start,
                "before": end, "limit": 20, "sort": "timestamp", "sort_dir": "asc",
                "include_context": False, "include_bots": True}
        seen = set()
        while True:
            page = self.call("search_public_and_private", opts)
            for message in messages(page["results"]):
                if message.channel == self.channel and start <= message.ts <= end:
                    yield message
            cursor = next_cursor(page, seen)
            if not cursor:
                return
            opts["cursor"] = cursor

    def find_dm(self, marker, since):
        opts = {"channel_id": self.user, "oldest": f"{since:.6f}", "limit": 100}
        seen = set()
        while True:
            page = self.call("read_channel", opts)
            history = page["messages"]
            if not history.startswith("Channel:"):
                raise RuntimeError("Unable to confirm Slack DM history")
            for msg in re.split(r"(?m)^=== Message from ", history)[1:]:
                if marker in msg.splitlines():
                    return "message_ts:" + field(msg, rf"^Message TS: ({TS})$")
            cursor = next_cursor(page, seen)
            if not cursor:
                return None
            opts["cursor"] = cursor

    def thread_parent(self, ts):
        if "slack_read_thread" not in self.names:
            raise RuntimeError("Existing Slack connection lacks slack_read_thread")
        try:
            result = self.call("read_thread", {"channel_id": self.channel, "message_ts": ts,
                                               "limit": 1, "include_structured_content": True})
        except SlackRejected as exc:
            if re.search(r"\b(?:thread_not_found|message_not_found)\b", str(exc)):
                return None
            raise
        data = result.get("slack_data", {})
        if data.get("channel_id") != self.channel or not isinstance(data.get("messages"), list):
            raise RuntimeError("Unexpected structured Slack thread response")
        for item in data["messages"]:
            if item.get("ts") == ts and isinstance(item.get("text"), str):
                return Message(self.channel, ts, item["text"], item.get("user") or "")
        return None

    selection_db = None

    def still_requested(self, ts, repo, number):
        # Search bounds are rounded by Slack. Match the original fractional TS
        # locally, including when the request is a thread reply.
        second = int(ts.split(".")[0])
        for message in self.messages(f"{second-1:.6f}", f"{second+2:.6f}"):
            if message.ts == ts:
                links, _, uncertain = request_decision(self, message, {}, self.selection_db, [0])
                if (repo, number) in uncertain:
                    return None
                return (repo, number) in links
        return False

    def has_checkmark(self, ts):
        result = self.call("get_reactions", {"channel_id": self.channel, "message_ts": ts})["result"]
        if result.strip().lower() == "no reactions found on this message.":
            return False
        if result.startswith("Reactions on message:"):
            names = re.findall(r":([^:\s]+): × [1-9]\d*", result)
            if names:
                return any(name.lower().replace("-", "_").removesuffix("\ufe0f") in CHECKMARK_REACTIONS
                           for name in names)
        raise RuntimeError("Unrecognized Slack reaction response")

    def checkmark(self, ts):
        # Duplicate adds succeed, so a lost transport response can be retried.
        name = self.names.get("slack_add_reaction")
        if not name:
            raise RuntimeError("Existing Slack connection lacks slack_add_reaction")
        reply = self.rpc("mcpServer/tool/call", {"threadId": self.thread, "server": "codex_apps",
                         "tool": name, "arguments": {"channel_id": self.channel, "message_ts": ts,
                                                     "emoji": "white_check_mark"}})
        data = reply.get("structuredContent") or {}
        if reply.get("isError") or data.get("ok") is False:
            raise SlackRejected("Slack did not add the checkmark: " + str(data.get("error") or reply.get("content"))[:350])
        if "content" not in reply and "structuredContent" not in reply:
            raise RuntimeError("Missing Slack reaction acknowledgement")

    def notify(self, message):
        receipt = self.call("send_message", {"channel_id": self.user, "message": message})
        link = re.search(r"https://[\w.-]+\.slack\.com/archives/[A-Z0-9]+/p\d+", json.dumps(receipt))
        if not link:
            raise RuntimeError("Slack DM did not return a message permalink")
        return link[0]


def next_cursor(page, seen):
    info = page.get("pagination_info")
    if not info or "no more" in info.lower():
        return None
    match = re.search(r"cursor:? `([^`]+)`", info)
    if not match or match[1] in seen:
        raise RuntimeError("Unknown or repeated Slack pagination cursor")
    seen.add(match[1])
    return match[1]


def field(text, pattern):
    match = re.search(pattern, text, re.M)
    if not match:
        raise RuntimeError("Unexpected Slack response (missing " + pattern + ")")
    return match[1]


def blocks(text):
    return re.split(r"(?m)^### Result \d+ of \d+[ \t]*$", text)[1:]


def messages(text):
    parts = blocks(text)
    if not parts and not re.search(r"(?i)no (?:search )?results|0 results|no messages", text):
        raise RuntimeError("Unrecognized Slack search results")
    for part in parts:
        headers, sep, body = part.partition("\nText:")
        if not sep:
            raise RuntimeError("Slack result has no message body")
        permalink = re.search(r"^Permalink: ([^\n]+)$", headers, re.M)
        parent = re.search(rf"[?&]thread_ts=({TS})(?=[&)#]|$)", permalink[1]) if permalink else None
        author = re.search(r"^From: [^\n]* \(ID: ([UW][A-Z0-9]+)\)[ \t]*$", headers, re.M)
        yield Message(field(headers, r"^Channel: [^\n]+ \(ID: ([A-Z0-9]+)\)$"),
                      field(headers, rf"^Message_ts: ({TS})$"), body,
                      author[1] if author else "", parent[1] if parent else "")


def pr_links(body):
    return list(dict.fromkeys(
        ((github_repo or flow_repo).lower(), int(number))
        for github_repo, flow_repo, number in PR.findall(body)
    ))


def requests(body, user):
    candidates = pr_links(body)
    return [pr for pr in candidates if selection.classify(body, user, candidates, pr_links).get(pr)]


def request_decision(slack, message, parents, db=None, budget=None):
    links = pr_links(message.body)
    if not links:
        return [], None, []
    mentions = selection.MENTION.findall(message.body)
    if mentions:
        selected, uncertain = selection.resolve(message, slack.user, links, pr_links, db, budget)
        return selected, message.parent_ts or None, uncertain
    if not message.author or not message.parent_ts or message.parent_ts >= message.ts:
        return [], None, []
    if message.parent_ts not in parents:
        parents[message.parent_ts] = slack.thread_parent(message.parent_ts)
    parent = parents[message.parent_ts]
    if parent is None or parent.author != message.author:
        return [], None, []
    original, _ = selection.resolve(parent, slack.user, pr_links(parent.body), pr_links, db, budget)
    repos = {repo for repo, _ in original}
    all_original = set(pr_links(parent.body))
    return [link for link in links if link[0] in repos and link not in all_original], parent.ts, []


def request_links(slack, message, parents):
    selected, parent, _ = request_decision(slack, message, parents, budget=[0])
    return selected, parent
