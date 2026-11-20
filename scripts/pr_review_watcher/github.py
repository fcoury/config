"""Read PR eligibility and prepare pending feedback anchored to the exact reviewed commit."""
import hashlib
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


class FeedbackRejected(RuntimeError):
    """GitHub definitively rejected this POST. A transport error is retried separately."""


class PullRequestMissing(RuntimeError):
    """GitHub returned a not-found result for the requested repository or PR."""


def run(*args, data=None, cwd=None, timeout=120):
    result = subprocess.run(list(map(str, args)), input=data, capture_output=True, text=True,
                            cwd=cwd, timeout=timeout)
    if result.returncode:
        if "graphql" in args and args[0] == "gh":
            try:
                errors = json.loads(result.stdout).get("errors", [])
            except (ValueError, AttributeError):
                errors = []
            if errors and all(e.get("type") == "NOT_FOUND" and e.get("path") in
                              (["repository"], ["repository", "pullRequest"]) for e in errors):
                raise PullRequestMissing("PR unavailable on GitHub")
        if args[0] == "gh" and data is not None and "HTTP 422" in result.stderr:
            raise FeedbackRejected(result.stderr.strip()[:300])
        raise RuntimeError(f"{args[0]} {args[1]} failed ({result.returncode}): {result.stderr.strip()[:400]}")
    return result.stdout.strip()


def api(path, pages=False):
    args = ["gh", "api", "--hostname", "github.com", path]
    if pages:
        data = json.loads(run(*args, "--paginate", "--slurp"))
        return [entry for page in data for entry in page]
    return json.loads(run(*args))


def snapshot(repo, number, *, timeout=120):
    owner, name = repo.split("/")
    query = """query($owner:String!,$name:String!,$number:Int!){
      repository(owner:$owner,name:$name){pullRequest(number:$number){
        title state headRefOid baseRefOid baseRefName mergeStateStatus reviewDecision isInMergeQueue
        author{login}
      }}}"""
    data = json.loads(run("gh", "api", "--hostname", "github.com", "graphql", "-f", "query=" + query,
                          "-f", "owner=" + owner, "-f", "name=" + name, "-F", f"number={number}", timeout=timeout))
    pr = data["data"]["repository"]["pullRequest"]
    if not pr:
        raise PullRequestMissing(f"Cannot read {repo}#{number}")
    return pr


def eligibility(repo, number, *, allow_mergeable=False):
    try:
        pr = snapshot(repo, number)
    except PullRequestMissing as exc:
        return None, str(exc)
    if pr["state"] != "OPEN":
        return pr, pr["state"].lower()
    ready = pr["mergeStateStatus"] in ("CLEAN", "HAS_HOOKS", "UNSTABLE")
    if pr["isInMergeQueue"] or (not allow_mergeable and ready and pr["reviewDecision"] != "REVIEW_REQUIRED"):
        return pr, "ready to merge"
    decisions = {"APPROVED", "CHANGES_REQUESTED"}
    reviews = [r for r in api(f"repos/{repo}/pulls/{number}/reviews", pages=True) if r["state"] in decisions]
    if pr["reviewDecision"] in decisions or reviews:
        current = [r for r in reviews if r.get("commit_id") == pr["headRefOid"]]
        review = (current or reviews or [{}])[-1]
        return {**pr, "existing_review": {
            "url": review.get("html_url"), "reviewer": (review.get("user") or {}).get("login"),
            "commit": review.get("commit_id"),
        }}, "already reviewed"
    if pr["mergeStateStatus"] == "UNKNOWN":
        raise RuntimeError(f"{repo}#{number}: GitHub is calculating merge status")
    return pr, None


def same_diff(row, pr):
    if pr["headRefOid"] != row["head"]:
        return False
    if pr["baseRefOid"] == row["base"]:
        return True
    # A busy main branch advances during a smoke. Only its common ancestor with
    # the reviewed head affects GitHub's three-dot diff.
    reviewed_base = run("git", "-C", Path(row["folder"]) / "review-tree", "merge-base", row["head"], row["base"])
    current_base = run("gh", "api", "--hostname", "github.com",
                       f"repos/{row['repo']}/compare/{pr['baseRefOid']}...{row['head']}?per_page=1",
                       "--jq", ".merge_base_commit.sha")
    if not re.fullmatch("[a-f0-9]{40}", current_base):
        raise RuntimeError("GitHub did not return a comparison base")
    return current_base == reviewed_base


def checkout(root, code, repo, number, pr, target):
    name = repo.split("/")[1]
    store = root / "repos" / repo
    for candidate in [code / name, code / name.removesuffix("-internal")]:
        if (candidate / ".git").exists():
            origin = run("git", "-C", candidate, "remote", "get-url", "origin")
            if re.fullmatch(r"(?:git@github\.com:|https://github\.com/)" + re.escape(repo) + r"(?:\.git)?",
                            origin, flags=re.I):
                store = candidate
                break
    if not (store / ".git").exists() and not (store / "HEAD").exists():
        store.mkdir(parents=True, exist_ok=True)
        run("git", "init", "--bare", store)
    git = ["git", "-c", "core.hooksPath=/dev/null", "-C", store]
    if "origin" not in run(*git, "remote").splitlines():
        run(*git, "remote", "add", "origin", f"https://github.com/{repo}.git")
    for sha, ref in [(pr["headRefOid"], f"refs/pull/{number}/head"),
                     (pr["baseRefOid"], "refs/heads/" + pr["baseRefName"])]:
        if not re.fullmatch("[a-f0-9]{40}", sha):
            raise ValueError("Invalid GitHub commit")
        if subprocess.run([*git, "cat-file", "-e", sha + "^{commit}"], capture_output=True).returncode:
            run(*git, "-c", "credential.https://github.com.helper=!gh auth git-credential",
                "fetch", "--no-tags", "origin", ref, timeout=900)
            run(*git, "cat-file", "-e", sha + "^{commit}")
    if not (target / ".git").exists():
        run(*git, "worktree", "add", "--detach", target, pr["headRefOid"], timeout=300)
    if run("git", "-C", target, "rev-parse", "HEAD") != pr["headRefOid"]:
        raise RuntimeError("Worker checkout is at an unexpected commit")


def diff_lines(files):
    anchors = set()
    for file in files:
        path = file["filename"]
        old = new = None
        for line in file.get("patch", "").splitlines():
            hunk = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
            if hunk:
                old, new = map(int, hunk.groups())
            elif old is not None and line.startswith((" ", "-", "+")):
                if line[0] != "+":
                    if line[0] == "-":
                        anchors.add((path, "LEFT", old))
                    old += 1
                if line[0] != "-":
                    anchors.add((path, "RIGHT", new))
                    new += 1
    return anchors


def report_findings(review, smoke):
    findings = list(review.get("findings", []))
    for scenario in smoke.get("scenarios", []):
        if scenario["status"] == "failed":
            findings.append({**(scenario.get("anchor") or {}),
                             "body": (f"**Smoke failure: {scenario['name']}**\n\nExpected: {scenario['expected']}"
                                      f"\n\nObserved: {scenario['observed']}")})
    return findings


def inline_comments(sha, review, smoke, anchors):
    comments = {}
    unplaced = 0
    for item in report_findings(review, smoke):
        if (item.get("path"), item.get("side"), item.get("line")) not in anchors:
            unplaced += 1
            continue
        c = {key: item[key] for key in ("path", "side", "line", "body")}
        digest = hashlib.sha256(json.dumps(c, sort_keys=True).encode()).hexdigest()[:24]
        marker = f"<!-- pr-review-watch:{sha}:{digest} -->"
        c["body"] += "\n\n" + marker
        comments[marker] = c
    return comments, unplaced


def pending(review, sha, login):
    return (review["state"] == "PENDING" and not review.get("submitted_at")
            and review["commit_id"] == sha and review["user"]["login"] == login)


def create_pending(pull, sha, tag, comments):
    # GitHub creates an unsubmitted review when 'event' is omitted.
    payload = {"commit_id": sha, "body": tag, "comments": list(comments.values())}
    return json.loads(run("gh", "api", "--hostname", "github.com", pull + "/reviews",
                          "--input", "-", data=json.dumps(payload)))


def recent_review_examples(repo, limit):
    login = api("user")["login"]
    search = json.loads(run("gh", "api", "--hostname", "github.com", "search/issues", "--method", "GET",
                            "-f", f"q=repo:{repo} is:pr reviewed-by:{login}",
                            "-f", "sort=updated", "-F", "per_page=12", timeout=12))

    def examples_for(hit):
        destination = f"repos/{repo}/pulls/{int(hit['number'])}/reviews?per_page=100"
        try:
            reviews = json.loads(run("gh", "api", "--hostname", "github.com", destination, timeout=8))
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            return []
        examples = []
        for review in reviews:
            if review["user"]["login"] != login or review["state"] != "APPROVED":
                continue
            body = re.sub(r"<!--.*?-->", "", review["body"] or "", flags=re.S).strip()
            if body and review.get("submitted_at"):
                examples.append((review["submitted_at"], body[:400]))
        return examples

    with ThreadPoolExecutor(max_workers=4) as pool:
        examples = [example for group in pool.map(examples_for, search["items"]) for example in group]
    examples.sort(key=lambda example: example[0], reverse=True)
    return [body for _, body in examples[:limit]]


REVIEW_EVENTS = {"APPROVE": "APPROVED", "COMMENT": "COMMENTED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}


def submit_review(repo, number, sha, known_id, request_key, event, body):
    if event not in REVIEW_EVENTS:
        raise ValueError("Choose a GitHub review action")
    pull = f"repos/{repo}/pulls/{number}"
    login = api("user")["login"]
    mine = [r for r in api(pull + "/reviews", pages=True) if r["user"]["login"] == login]
    # Keep a stable marker so a second click can recover a lost response.
    marker = f"<!-- review-inbox:{request_key} -->"
    receipt = next((r for r in mine if r.get("submitted_at") and marker in (r["body"] or "")), None)
    pr = snapshot(repo, number) if not receipt else None
    if not receipt:
        if pr["state"] != "OPEN":
            raise ValueError(f"GitHub says this PR is {pr['state'].lower()}.")
        if not sha or pr["headRefOid"] != sha:
            raise ValueError("The PR head differs from this review. Open the PR on GitHub to review the current commit.")
        target = next((r for r in mine if str(r["id"]) == str(known_id)), None)
        if known_id and (not target or not pending(target, sha, login)):
            raise ValueError("The saved inline draft is no longer pending. Check the PR on GitHub.")
        if not target and any(r["state"] == "PENDING" for r in mine):
            raise ValueError("There is a pending review on GitHub that this run did not save. Open GitHub to submit it.")
        if not body and (event == "REQUEST_CHANGES" or (event == "COMMENT" and not target)):
            raise ValueError("Enter a review message first.")
        payload = {"event": event, "body": (body + "\n\n" if body else "") + marker}
        destination = pull + "/reviews"
        if target:
            destination += f"/{target['id']}/events"
        else:
            payload["commit_id"] = sha
        receipt = json.loads(run("gh", "api", "--hostname", "github.com", destination,
                                 "--input", "-", data=json.dumps(payload)))
    if receipt["state"] != REVIEW_EVENTS[event] or not receipt.get("submitted_at"):
        raise ValueError("GitHub has a different review result for this request. Check the PR before trying again.")
    return receipt["html_url"]


def append_pending(node_id, comment):
    # A review ID is required here. This mutation only accepts a pending review.
    mutation = """mutation($review:ID!,$path:String!,$side:DiffSide!,$line:Int!,$body:String!){
      addPullRequestReviewThread(input:{pullRequestReviewId:$review,path:$path,side:$side,line:$line,body:$body}){
        thread{id}
      }}"""
    payload = {"query": mutation, "variables": {"review": node_id, **comment}}
    run("gh", "api", "--hostname", "github.com", "graphql", "--input", "-", data=json.dumps(payload))


def read_pending_comments(node_id, sha, login):
    return {(c["path"], c["line"], c["body"].splitlines()[-1] if c["body"] else "")
            for c in pending_comments(node_id, sha, login)}


def pending_comments(node_id, sha, login):
    query = """query($id:ID!,$endCursor:String){
      node(id:$id){... on PullRequestReview{state submittedAt commit{oid} author{login}
        comments(first:100,after:$endCursor){nodes{path line originalLine body state} pageInfo{hasNextPage endCursor}}
      }}}"""
    pages = json.loads(run("gh", "api", "--hostname", "github.com", "graphql", "--paginate", "--slurp",
                           "-f", "query=" + query, "-f", "id=" + node_id))
    result = []
    for page in pages:
        r = page["data"]["node"]
        if not r or r["state"] != "PENDING" or r["submittedAt"] or r["commit"]["oid"] != sha or r["author"]["login"] != login:
            raise FeedbackRejected("The review is no longer pending at the reviewed commit")
        result.extend(c for c in r["comments"]["nodes"] if c["state"] == "PENDING")
    if not pages:
        raise RuntimeError("GitHub returned no review data")
    return result


def saved_draft_comments(repo, number, sha, review_id):
    login = api("user")["login"]
    review = api(f"repos/{repo}/pulls/{number}/reviews/{int(review_id)}")
    if not pending(review, sha, login):
        raise FeedbackRejected("The saved review is no longer pending on GitHub.")
    return pending_comments(review["node_id"], sha, login)


def draft(repo, number, sha, review, smoke, login, known_id, save):
    if not review["findings"] and not any(s["status"] == "failed" for s in smoke["scenarios"]):
        return 0, 0, []
    pull = f"repos/{repo}/pulls/{number}"
    comments, unplaced = inline_comments(sha, review, smoke, diff_lines(api(pull + "/files", pages=True)))
    if not comments:
        return 0, unplaced, []

    tag = f"<!-- pr-review-watch:{repo}:{number}:{sha}:draft -->"
    mine = [r for r in api(pull + "/reviews", pages=True) if r["user"]["login"] == login]
    prior = next((r for r in mine if str(r["id"]) == str(known_id) or tag in (r["body"] or "")), None)
    target = prior or next((r for r in mine if r["state"] == "PENDING"), None)
    node_id = None
    errors = []
    try:
        if known_id and prior is None:
            raise FeedbackRejected("The previously selected review is no longer available")
        created = target is None
        if created:
            target = create_pending(pull, sha, tag, comments)
        if not pending(target, sha, login):
            raise FeedbackRejected("The selected review is not pending at the reviewed commit")
        save("review_id", str(target["id"]))
        node_id = target["node_id"]
        verified = read_pending_comments(node_id, sha, login)
        if not created:
            seen = {marker for _, _, marker in verified}
            for marker, c in comments.items():
                if marker not in seen:
                    append_pending(node_id, c)
            verified = read_pending_comments(node_id, sha, login)
    except FeedbackRejected as exc:
        errors.append("Draft review needs attention: " + str(exc)[:180])
        verified = set()
        if node_id:
            try:
                verified = read_pending_comments(node_id, sha, login)
            except FeedbackRejected:
                pass
    count = sum((c["path"], c["line"], marker) in verified for marker, c in comments.items())
    if not errors and count != len(comments):
        raise RuntimeError("GitHub has not confirmed every pending inline draft")
    return count, unplaced + len(comments) - count, errors
