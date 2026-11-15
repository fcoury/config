"""Read PR eligibility and prepare pending feedback anchored to the exact reviewed commit."""
import hashlib
import json
import re
import subprocess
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


def snapshot(repo, number):
    owner, name = repo.split("/")
    query = """query($owner:String!,$name:String!,$number:Int!){
      repository(owner:$owner,name:$name){pullRequest(number:$number){
        title state headRefOid baseRefOid baseRefName mergeStateStatus reviewDecision isInMergeQueue
      }}}"""
    data = json.loads(run("gh", "api", "--hostname", "github.com", "graphql", "-f", "query=" + query,
                          "-f", "owner=" + owner, "-f", "name=" + name, "-F", f"number={number}"))
    pr = data["data"]["repository"]["pullRequest"]
    if not pr:
        raise PullRequestMissing(f"Cannot read {repo}#{number}")
    return pr


def eligibility(repo, number):
    try:
        pr = snapshot(repo, number)
    except PullRequestMissing as exc:
        return None, str(exc)
    if pr["state"] != "OPEN":
        return pr, pr["state"].lower()
    ready = pr["mergeStateStatus"] in ("CLEAN", "HAS_HOOKS", "UNSTABLE")
    if pr["isInMergeQueue"] or (ready and pr["reviewDecision"] != "REVIEW_REQUIRED"):
        return pr, "ready to merge"
    decisions = {"APPROVED", "CHANGES_REQUESTED"}
    if pr["reviewDecision"] in decisions or any(
        review["state"] in decisions for review in api(f"repos/{repo}/pulls/{number}/reviews", pages=True)
    ):
        return pr, "already reviewed"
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


def inline_comments(sha, review, smoke, anchors):
    findings = list(review["findings"])
    for scenario in smoke["scenarios"]:
        if scenario["status"] == "failed":
            findings.append({**(scenario.get("anchor") or {}),
                             "body": (f"**Smoke failure: {scenario['name']}**\n\nExpected: {scenario['expected']}"
                                      f"\n\nObserved: {scenario['observed']}")})
    comments = {}
    unplaced = 0
    for item in findings:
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


def append_pending(node_id, comment):
    # A review ID is required here. This mutation only accepts a pending review.
    mutation = """mutation($review:ID!,$path:String!,$side:DiffSide!,$line:Int!,$body:String!){
      addPullRequestReviewThread(input:{pullRequestReviewId:$review,path:$path,side:$side,line:$line,body:$body}){
        thread{id}
      }}"""
    payload = {"query": mutation, "variables": {"review": node_id, **comment}}
    run("gh", "api", "--hostname", "github.com", "graphql", "--input", "-", data=json.dumps(payload))


def read_pending_comments(node_id, sha, login):
    query = """query($id:ID!,$endCursor:String){
      node(id:$id){... on PullRequestReview{state submittedAt commit{oid} author{login}
        comments(first:100,after:$endCursor){nodes{path line body state} pageInfo{hasNextPage endCursor}}
      }}}"""
    pages = json.loads(run("gh", "api", "--hostname", "github.com", "graphql", "--paginate", "--slurp",
                           "-f", "query=" + query, "-f", "id=" + node_id))
    result = set()
    for page in pages:
        r = page["data"]["node"]
        if not r or r["state"] != "PENDING" or r["submittedAt"] or r["commit"]["oid"] != sha or r["author"]["login"] != login:
            raise FeedbackRejected("The review is no longer pending at the reviewed commit")
        for c in r["comments"]["nodes"]:
            if c["state"] == "PENDING":
                result.add((c["path"], c["line"], c["body"].splitlines()[-1] if c["body"] else ""))
    if not pages:
        raise RuntimeError("GitHub returned no review data")
    return result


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
