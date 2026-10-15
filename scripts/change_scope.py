#!/usr/bin/env python3
"""Resolve the comparison base for /finish-task and list the commits in scope.

Usage: change_scope.py [-C <repo>] [--base <ref>]

Prints one JSON object. Exit 0 when a base was resolved, 1 when not (the
object then has an "error" key and says why).

Auto-detection never compares against the branch's own remote copy
(origin/<same name>): once the branch is pushed, that would put every commit
out of scope. The order is:
1. --base <ref>, if given;
2. the upstream, when it names a different branch (a branch created from
   another remote branch, or a stacked branch);
3. on an integration branch (main, master, develop, or the default branch):
   its own upstream, so only commits not yet pushed are in scope;
4. the default branch: <remote>/HEAD, then <remote>/main, master, develop,
   then local main, master, develop;
5. the branch's own upstream, with a warning that pushed commits are missed.
Every diff should use the returned merge_base SHA, not a branch name, so the
range stays fixed if someone fetches during the run.

Stdlib only; compatible with Python 3.9+.
"""
import argparse
import json
import os
import subprocess
import sys

INTEGRATION_BRANCHES = ("main", "master", "develop")
MAX_COMMITS = 200


class ScopeError(Exception):
    pass


def git(repo, *args):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    proc = subprocess.run(
        ["git", "-c", "color.ui=never", "-c", "log.showSignature=false", "-C", repo] + list(args),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, env=env)
    return proc.stdout.strip() if proc.returncode == 0 else None


def has_commit(repo, ref):
    return git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}") is not None


def default_branch(repo, remote, notes):
    """Return (short ref, how it was found) for the default branch, or (None, None)."""
    candidates = []
    if remote:
        target = git(repo, "symbolic-ref", "--quiet", "refs/remotes/%s/HEAD" % remote)
        if target and has_commit(repo, target):
            return target[len("refs/remotes/"):], "%s/HEAD" % remote
        if target:
            notes.append("%s/HEAD points at %s, which no longer exists; run 'git remote "
                         "set-head %s --auto'" % (remote, target[len("refs/remotes/"):], remote))
        candidates += ["refs/remotes/%s/%s" % (remote, b) for b in INTEGRATION_BRANCHES]
    candidates += ["refs/heads/%s" % b for b in INTEGRATION_BRANCHES]
    found = [c for c in candidates if has_commit(repo, c)]
    if not found:
        return None, None
    short = [c.split("/", 2)[2] for c in found]
    remote_found = [s for s, c in zip(short, found) if c.startswith("refs/remotes/")]
    if len(remote_found) > 1:
        notes.append("no %s/HEAD to decide between %s; chose %s, pass --base if that is wrong"
                     % (remote, ", ".join(remote_found), short[0]))
    return short[0], "fallback"


def resolve(repo, explicit=None):
    notes = []
    top = git(repo, "rev-parse", "--show-toplevel")
    if top is None:
        raise ScopeError("%s is not inside a git work tree" % repo)
    out = {"repo": top}
    head = git(top, "rev-parse", "--verify", "--quiet", "HEAD")
    if head is None:
        raise ScopeError("HEAD has no commits yet; only uncommitted changes can be reviewed")
    branch = git(top, "symbolic-ref", "--quiet", "--short", "HEAD")
    upstream = own_upstream = None
    remote = None
    if branch:
        upstream = git(top, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
        merge = git(top, "config", "--get", "branch.%s.merge" % branch)
        remote = git(top, "config", "--get", "branch.%s.remote" % branch)
        own_upstream = bool(upstream) and merge == "refs/heads/%s" % branch
    if not remote or remote == ".":
        remotes = (git(top, "remote") or "").split()
        remote = "origin" if "origin" in remotes else (remotes[0] if len(remotes) == 1 else None)
    default, default_source = default_branch(top, remote, notes)
    default_name = default
    if default and remote and default.startswith(remote + "/"):
        default_name = default[len(remote) + 1:]
    out.update(head=head, branch=branch, upstream=upstream,
               upstream_is_own_branch=own_upstream, default_branch=default)

    if explicit:
        if not has_commit(top, explicit):
            raise ScopeError("--base %s does not name a commit in %s" % (explicit, top))
        base, source = explicit, "explicit"
    elif upstream and not own_upstream:
        base, source = upstream, "upstream"
    elif branch and upstream and (branch in INTEGRATION_BRANCHES or branch == default_name):
        base, source = upstream, "upstream"
        notes.append("%s is an integration branch: only commits not yet on %s are in scope; "
                     "pass --base to review more" % (branch, upstream))
    elif default:
        base, source = default, default_source
    elif upstream:
        base, source = upstream, "upstream"
        notes.append("no default branch found, so the base is the branch's own upstream and "
                     "commits already pushed are NOT in scope; pass --base <ref>")
    else:
        raise ScopeError("no base found (no upstream, no remote default branch, no local "
                         "main/master/develop); pass --base <ref>")

    merge_base = git(top, "merge-base", "HEAD", base)
    if merge_base is None:
        shallow = git(top, "rev-parse", "--is-shallow-repository") == "true"
        raise ScopeError("HEAD and %s have no common ancestor%s" % (
            base, " in this shallow clone; fetch more history or pass --base" if shallow else ""))
    if explicit and merge_base != git(top, "rev-parse", explicit + "^{commit}"):
        notes.append("%s is not an ancestor of HEAD; using their merge base" % explicit)
    log = git(top, "log", "--no-decorate", "--format=%h %s", "%s..HEAD" % merge_base) or ""
    commits = log.splitlines()
    if not commits:
        notes.append("HEAD is already contained in %s: no committed changes in scope, only "
                     "uncommitted ones" % base)
    out.update(base_ref=base, base_source=source, merge_base=merge_base,
               commit_count=len(commits), commits=commits[:MAX_COMMITS], notes=notes)
    if len(commits) > MAX_COMMITS:
        notes.append("commit list truncated to %d of %d" % (MAX_COMMITS, len(commits)))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("-C", dest="repo", default=".", help="repository path (default: .)")
    parser.add_argument("--base", help="explicit comparison base (overrides auto-detection)")
    opts = parser.parse_args(argv)
    try:
        result = resolve(opts.repo, opts.base)
    except ScopeError as exc:
        print(json.dumps({"repo": os.path.abspath(opts.repo), "error": str(exc)}, indent=2))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
