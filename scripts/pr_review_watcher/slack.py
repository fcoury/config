"""Slack through the user's existing Codex app server, over newline-delimited JSON-RPC."""
import json
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

CHANNEL = "codex-pr-review"
USERNAME = "felipe.coury"
TECHNICAL_TEAM = "T0BQTNSUF"
PR = re.compile(r"https://github\.com/([A-Za-z0-9_-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)(?=$|[/?#>|)\s.,\]])")
TS = r"[0-9]{10}\.[0-9]{6}"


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
            for channel, ts, body in messages(page["results"]):
                if channel == self.channel and start <= ts <= end:
                    yield ts, body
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

    def still_requested(self, ts, repo, number):
        # Search bounds are rounded by Slack. Match the original fractional TS
        # locally, including when the request is a thread reply.
        second = int(ts.split(".")[0])
        for message_ts, body in self.messages(f"{second-1:.6f}", f"{second+2:.6f}"):
            if message_ts == ts:
                return (repo, number) in requests(body, self.user)
        return False

    def reacted(self, ts):
        result = self.call("get_reactions", {"channel_id": self.channel, "message_ts": ts})["result"]
        if result.strip().lower() == "no reactions found on this message.":
            return False
        if result.startswith("Reactions on message:") and re.search(r":[^:\n]+: × [1-9]\d*", result):
            return True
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

    def remind(self, message):
        reply = self.call("create_reminder", {"team_id": TECHNICAL_TEAM, "time": "in 1 minute",
                                               "text": message})
        if reply.get("ok") is False:
            raise SlackRejected(str(reply.get("error", "Reminder rejected")))
        reminder = reply.get("reminder", {})
        if not (reply.get("ok") and reminder.get("user") == self.user and reminder.get("id")):
            raise RuntimeError("Slack did not confirm the personal reminder")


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
        yield (field(headers, r"^Channel: [^\n]+ \(ID: ([A-Z0-9]+)\)$"),
               field(headers, rf"^Message_ts: ({TS})$"), body)


def requests(body, user):
    if re.search(r"<@" + re.escape(user) + r"(?:\|[^>\n]+)?>", body):
        return list(dict.fromkeys((repo.lower(), int(number)) for repo, number in PR.findall(body)))
    return []
