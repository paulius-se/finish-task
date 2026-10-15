#!/usr/bin/env python3
"""PreToolUse guard for the finish-task-reviewer subagent.

Allows only read-only inspection commands in Bash; everything else is blocked
with exit code 2 (Claude Code then refuses the tool call and shows stderr to
the subagent). Unknown commands and options are denied: this is an allowlist,
fail-closed.

It is a backstop against accidental mutation by the reviewer, not a sandbox.
It checks the command text as written and trusts the environment the command
runs in:
- bare command names resolve through the user's shell (PATH, aliases,
  functions), so a PATH entry inside a repository is trusted like any other;
  in Claude Code's shell, grep, find and rg are functions that run the
  embedded ugrep, bfs and ripgrep, whose extra options are checked here too;
- git runs the programs its configuration names (fsmonitor, textconv, filters,
  external diff) and may update its own files under .git;
- glob patterns are not expanded before the check, so a file whose name looks
  like an option can still reach a command.
Stdlib only; compatible with Python 3.9+ (the macOS /usr/bin/python3).
"""
import json
import re
import shlex
import sys

SIMPLE_READONLY = {
    "ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "stat",
    "du", "diff", "cmp", "cut", "tr", "nl", "column", "comm", "jq", "pwd",
    "echo", "printf", "true", "false", "which", "type", "basename", "dirname",
    "realpath", "readlink", "date", "uname", "test", "[", "seq", "cd",
    "shasum", "sha256sum", "md5", "md5sum",
    # Static checkers that neither write files nor load code from the
    # repository. Linters that do either (ruff, mypy, pylint, flake8, eslint,
    # tsc) are left to the orchestrator's validation plan.
    "pyflakes", "pycodestyle", "shellcheck", "hadolint", "yamllint",
}
# xargs appends words from its input, which the guard cannot see, so it may
# only run commands for which no option writes a file or runs a program.
XARGS_TARGETS = {
    "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "ls", "stat", "du",
    "diff", "cmp", "cut", "nl", "comm", "jq", "echo", "printf", "basename",
    "dirname", "realpath", "readlink", "shasum", "sha256sum", "md5", "md5sum",
    "pyflakes", "pycodestyle", "shellcheck", "hadolint", "yamllint",
}
PYTHON_RE = re.compile(r"^python(3(\.\d+)?)?$")
PYTHON_MODULES = {"pyflakes", "pycodestyle", "json.tool"}

GIT_READONLY = {
    "diff", "log", "show", "status", "blame", "ls-files", "ls-tree", "grep",
    "rev-parse", "merge-base", "cat-file", "describe", "shortlog", "rev-list",
    "name-rev", "for-each-ref", "show-ref", "diff-tree", "diff-index",
    "diff-files", "annotate", "whatchanged", "range-diff", "check-ignore",
    "check-attr", "var",
}
GIT_BRANCH_FLAGS = {"-a", "--all", "-r", "--remotes", "-l", "--list", "-v", "-vv",
                    "--verbose", "-q", "--quiet", "--show-current", "-i",
                    "--ignore-case", "--color", "--no-color", "--column",
                    "--no-column", "--abbrev", "--no-abbrev", "--omit-empty"}
GIT_BRANCH_VALUE_FLAGS = {"--contains", "--no-contains", "--merged", "--no-merged",
                          "--points-at", "--sort", "--format"}
GIT_CONFIG_READ = {"--get", "--get-all", "--get-regexp", "--list", "-l"}
GIT_CONFIG_MODIFIERS = {"--show-origin", "--show-scope", "--name-only", "-z",
                        "--null", "--global", "--system", "--local", "--worktree",
                        "--includes", "--no-includes", "--bool", "--int", "--path",
                        "--type", "--default", "--file", "-f", "--blob"}

SED_SHORT_FLAGS = set("nrEsuz")
SED_LONG_FLAGS = {"--quiet", "--silent", "--regexp-extended", "--posix", "--debug",
                  "--sandbox", "--separate", "--unbuffered", "--null-data",
                  "--zero-terminated"}
SED_SIMPLE = set("pPdDnNgGhHxz=")
SED_NUMBER_ARG = set("qQl")
SED_LABEL = set("btT:")
SED_S_FLAGS = set("gpiImM0123456789")

XARGS_FLAGS = set("0oprtx")
XARGS_VALUE = set("EIJLnPRSsda")      # BSD and GNU, value attached or next word
XARGS_ATTACHED_ONLY = set("eil")      # GNU optional values, never the next word
XARGS_LONG_FLAGS = {"--null", "--no-run-if-empty", "--verbose", "--interactive",
                    "--exit", "--open-tty"}
XARGS_LONG_VALUE = {"--max-args", "--max-procs", "--max-lines", "--max-chars",
                    "--delimiter", "--arg-file", "--replace", "--eof",
                    "--process-slot-var"}

SEPARATORS = {";", "&&", "||", "|", "&", "|&", ";;"}
WRITE_REDIRECTS = {">", ">>", ">|", "&>", "&>>", ">&"}
SAFE_ASSIGN = {"GIT_PAGER", "PAGER", "LC_ALL", "LANG", "NO_COLOR", "TERM", "COLUMNS"}
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


class Denied(Exception):
    pass


def long_opt(arg, *names):
    """True if arg is one of the long options, or an abbreviation of one.

    GNU getopt_long and git's parse-options accept any unambiguous prefix, so
    '--o=x' can mean '--output=x'.
    """
    if not arg.startswith("--") or arg == "--":
        return False
    name = arg.split("=", 1)[0]
    return any(n.startswith(name) for n in names)


def scan_expansions(command):
    """Reject shell expansions that would change the words checked below.

    Walks the raw command with bash/zsh quoting rules. Outside single quotes,
    parameter expansion, command and process substitution and ANSI-C quoting
    produce words the token checks never see ('X=--output=f; git diff $X',
    "find . $'-delete'"); unquoted brace expansion does the same
    ('find . {-delete,}').
    """
    skeleton = []
    quote = None
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if quote == "'":
            if c == "'":
                quote = None
            skeleton.append("_")
            i += 1
            continue
        if c == "\\":
            skeleton.append("__")
            i += 2
            continue
        if c == "`":
            raise Denied("command substitution is not allowed")
        if c == "$":
            nxt = command[i + 1:i + 2]
            if not (nxt == "" or nxt in " \t\r\n" or (quote == '"' and nxt == '"')):
                raise Denied("shell expansion '$%s' is not allowed; put a literal $ in "
                             "single quotes" % nxt)
        elif c in "<>=" and quote is None and command[i + 1:i + 2] == "(":
            raise Denied("process substitution is not allowed")
        elif c in "'\"":
            if quote is None:
                quote = c
            elif quote == c:
                quote = None
            skeleton.append("_")
            i += 1
            continue
        skeleton.append(c if quote is None else "_")
        i += 1
    if quote:
        raise Denied("unbalanced quotes")
    if re.search(r"\{[^{}\s]*(,|\.\.)[^{}\s]*\}", "".join(skeleton)):
        raise Denied("brace expansion is not allowed")


def tokenize(command):
    # Newlines separate commands; turn them into explicit separators so that
    # "ls\nrm x" is not tokenised as a single "ls" command.
    command = command.replace("\r", " ").replace("\n", " ; ")
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def split_segments(tokens):
    segments, cur = [], []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in SEPARATORS:
            segments.append(cur)
            cur = []
        elif tok in WRITE_REDIRECTS:
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
            if target != "/dev/null" and not target.isdigit():
                raise Denied("output redirection to '%s' writes a file" % target)
            i += 1  # consume the redirect target
        elif tok in ("<", "<<", "<<<"):
            cur.append(tok)
        elif tok in ("(", ")"):
            raise Denied("subshells and grouping are not allowed; use 'git -C <dir>' or "
                         "'cd <dir> && ...'")
        elif re.fullmatch(r"[<>&|;()]+", tok):
            raise Denied("unsupported shell operator '%s'" % tok)
        else:
            cur.append(tok)
        i += 1
    segments.append(cur)
    return [s for s in segments if s]


def positional(args):
    return [a for a in args if not a.startswith("-")]


def short_bundle(arg):
    """The letters of a short-option word such as '-rn', else ''."""
    return arg[1:] if re.fullmatch(r"-[A-Za-z0-9]+", arg) else ""


def check_git(args):
    i = 0
    while i < len(args):  # global options
        a = args[i]
        if a in ("--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs"):
            i += 1
        elif a == "-C":
            i += 2
        elif a.startswith("-"):
            raise Denied("git global option '%s' is not allowed" % a)
        else:
            break
    if i >= len(args):
        raise Denied("bare 'git' is not allowed")
    sub, rest = args[i], args[i + 1:]
    # git's diff and log options take no abbreviations (checked with git 2.54),
    # so a plain prefix test is enough for them.
    for a in rest:
        if a.startswith("--output") or a in ("-O", "--open-files-in-pager", "--ext-diff"):
            raise Denied("git option '%s' may write files or run programs" % a)
    if sub == "grep":
        for a in rest:
            # '-O<pager>' may be bundled ('-iOcmd'); the value can hold spaces.
            if long_opt(a, "--open-files-in-pager") or \
                    (a.startswith("-") and not a.startswith("--") and "O" in a):
                raise Denied("'git grep -O' runs a program on the matching files")
    if sub in GIT_READONLY:
        return
    if sub == "branch":
        return check_git_branch(rest)
    if sub == "remote" and all(a in ("-v", "--verbose") for a in rest):
        return
    if sub == "remote" and rest[:1] == ["get-url"]:
        return
    if sub == "stash" and rest[:1] in (["list"], ["show"]):
        return
    if sub == "worktree" and rest[:1] == ["list"]:
        return
    if sub == "reflog" and (not rest or rest[0] == "show" or rest[0].startswith("-")):
        return
    if sub == "tag" and all(a.startswith("-") and a not in ("-d", "--delete", "-f", "--force", "-a", "-s", "-m", "-F") for a in rest):
        return
    if sub == "config":
        return check_git_config(rest)
    raise Denied("'git %s' is not in the reviewer's read-only git allowlist" % sub)


def check_git_branch(rest):
    # Allowlist: git accepts abbreviations such as '--unset-up', so a denylist
    # of write options cannot be complete.
    listing = any(a in ("-l", "--list") or "l" in short_bundle(a) for a in rest)
    i = 0
    while i < len(rest):
        a = rest[i]
        name, eq, _ = a.partition("=")
        if a in GIT_BRANCH_VALUE_FLAGS:
            i += 1  # its value
        elif eq and (name in GIT_BRANCH_VALUE_FLAGS or name in GIT_BRANCH_FLAGS):
            pass
        elif a in GIT_BRANCH_FLAGS or re.fullmatch(r"-[arlvqi]+", a):
            pass
        elif a.startswith("-"):
            raise Denied("'git branch %s' is not a read-only listing option" % a)
        elif not listing:
            raise Denied("'git branch <name>' creates a branch; filter with "
                         "'git branch --list <pattern>'")
        i += 1


def check_git_config(rest):
    if not any(a in GIT_CONFIG_READ for a in rest):
        raise Denied("only 'git config --get/--get-all/--get-regexp/--list' is allowed")
    for a in rest:
        if a.startswith("-") and a not in GIT_CONFIG_READ \
                and a.partition("=")[0] not in GIT_CONFIG_MODIFIERS:
            raise Denied("'git config %s' is not allowed" % a)


def check_find(args):
    # In Claude Code's shell, find is the embedded bfs, where -rm means -delete.
    for bad in ("-delete", "-rm", "-fprint", "-fprint0", "-fprintf", "-fls"):
        if bad in args:
            raise Denied("find %s writes or deletes files" % bad)
    i = 0
    while i < len(args):
        if args[i] in ("-exec", "-execdir", "-ok", "-okdir"):
            j = i + 1
            while j < len(args) and args[j] not in (";", "+"):
                j += 1
            check_command(args[i + 1:j])
            i = j
        i += 1


def check_sed(args):
    scripts, operands = [], []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            operands.extend(args[i + 1:])
            break
        if a.startswith("--"):
            name, eq, value = a.partition("=")
            if name == "--expression":
                if not eq:
                    i += 1
                    value = args[i] if i < len(args) else ""
                scripts.append(value)
            elif name not in SED_LONG_FLAGS or eq:
                raise Denied("sed option '%s' is not allowed" % a)
        elif a.startswith("-") and len(a) > 1:
            for j, c in enumerate(a[1:], 1):
                if c in SED_SHORT_FLAGS:
                    continue
                if c == "e":
                    value = a[j + 1:]
                    if not value:
                        i += 1
                        value = args[i] if i < len(args) else ""
                    scripts.append(value)
                    break
                raise Denied("sed option '-%s' is not allowed: in-place editing (-i, -I), "
                             "script files (-f) and -l are blocked" % c)
        else:
            operands.append(a)
        i += 1
    if not scripts:
        if not operands:
            raise Denied("sed without a script")
        scripts.append(operands[0])
    for script in scripts:
        check_sed_script(script)


def check_sed_script(s):
    """Accept only scripts made of known commands that neither write nor execute.

    Parses addresses, s///, y/// and labels so that a w, W, e, r or R command,
    or a w or e flag on s, cannot hide behind an address ('1w f') or a flag
    ('s/a/b/gw f'). Anything not understood is denied.
    """
    i, n = 0, len(s)
    while True:
        while i < n and s[i] in " \t\n;":
            i += 1
        if i >= n:
            return
        i = _sed_address(s, i)
        if i < n and s[i] == ",":
            i = _sed_address(s, i + 1, second=True)
        while i < n and s[i] in " \t":
            i += 1
        if i < n and s[i] == "!":
            i += 1
            while i < n and s[i] in " \t":
                i += 1
        if i >= n:
            raise Denied("sed address without a command")
        c = s[i]
        i += 1
        if c == "{":
            continue
        if c == "}" or c in SED_SIMPLE:
            pass
        elif c in SED_NUMBER_ARG:
            while i < n and s[i] in " \t":
                i += 1
            while i < n and s[i].isdigit():
                i += 1
        elif c in SED_LABEL:
            while i < n and s[i] not in ";\n}":
                i += 1
        elif c == "s":
            i = _sed_delimited(s, i, (True, False))
            while i < n and s[i] in SED_S_FLAGS:
                i += 1
        elif c == "y":
            i = _sed_delimited(s, i, (False, False))
        else:
            raise Denied("sed command '%s' is not allowed (w, W, e, r, R, a, i and c are "
                         "blocked)" % c)
        while i < n and s[i] in " \t":
            i += 1
        if i < n and s[i] not in ";\n}":
            raise Denied("sed script could not be checked at '%s' (w and e flags are "
                         "blocked)" % s[i:i + 10])


def _sed_address(s, i, second=False):
    n = len(s)
    if i < n and s[i] == "$":
        return i + 1
    if second and i < n and s[i] in "+~":
        j = i + 1
        while j < n and s[j].isdigit():
            j += 1
        if j == i + 1:
            raise Denied("sed address could not be checked")
        return j
    if i < n and s[i].isdigit():
        while i < n and s[i].isdigit():
            i += 1
        if i < n and s[i] == "~":
            i += 1
            while i < n and s[i].isdigit():
                i += 1
        return i
    if i < n and s[i] in "/\\":
        if s[i] == "\\":
            i += 1
        i = _sed_delimited(s, i, (True,))
        while i < n and s[i] in "IM":
            i += 1
    return i


def _sed_delimited(s, i, fields):
    """Skip a delimiter and the delimited fields; True marks a regex field.

    BSD sed skips bracket expressions when it looks for the closing delimiter
    and GNU sed does not, so 's/[/]/g;/w f/p' writes a file on macOS. A
    bracket expression holding the delimiter or a backslash is rejected.
    """
    n = len(s)
    if i >= n or s[i] in "\\\n ":
        raise Denied("sed expression could not be checked")
    delim = s[i]
    i += 1
    for regex in fields:
        while True:
            if i >= n:
                raise Denied("unterminated sed expression")
            c = s[i]
            if c == "\\":
                i += 2
            elif c == delim:
                i += 1
                break
            elif regex and c == "[":
                end = _bracket_end(s, i)
                if end is None or delim in s[i + 1:end] or "\\" in s[i + 1:end]:
                    raise Denied("sed bracket expression containing the delimiter is "
                                 "read differently by BSD and GNU sed")
                i = end + 1
            else:
                i += 1
    return i


def _bracket_end(s, i):
    """Index of the ']' closing the POSIX bracket expression opened at s[i]."""
    j = i + 1
    if j < len(s) and s[j] == "^":
        j += 1
    if j < len(s) and s[j] == "]":
        j += 1
    while j < len(s):
        if s[j] == "[" and s[j + 1:j + 2] in (":", "=", "."):
            close = s.find(s[j + 1] + "]", j + 2)
            if close < 0:
                return None
            j = close + 2
        elif s[j] == "]":
            return j
        else:
            j += 1
    return None


def check_awk(args):
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if a in ("-F", "-v"):
            i += 2
        elif a.startswith(("-F", "-v")):
            i += 1
        elif a.startswith("-") and a != "-":
            raise Denied("awk option '%s' is not allowed: program files (-f), includes, "
                         "extensions and profiling are blocked" % a)
        else:
            break
    if i >= len(args):
        raise Denied("awk needs an inline program")
    if re.search(r"\bsystem\b|@|(?<!\|)\|(?!\|)|\bprintf?\b[^;}]*>", args[i]):
        raise Denied("awk program may run commands or write files (system(), '|', "
                     "print >, @load and @include are blocked; use grep -E for alternation)")


def check_xargs(args):
    i, repl = 0, []
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        a = args[i]
        if a == "--":
            i += 1
            break
        if a.startswith("--"):
            name, eq, value = a.partition("=")
            if name == "--replace":
                repl.append(value or "{}")
            elif not ((name in XARGS_LONG_FLAGS and not eq) or (name in XARGS_LONG_VALUE and eq)):
                raise Denied("xargs option '%s' is not allowed (write long options with "
                             "=value)" % a)
            i += 1
            continue
        for j, c in enumerate(a[1:], 1):
            if c in XARGS_FLAGS:
                continue
            if c in XARGS_VALUE:
                value = a[j + 1:]
                if not value:
                    i += 1
                    if i >= len(args):
                        raise Denied("xargs -%s needs a value" % c)
                    value = args[i]
                if c in "IJ":
                    repl.append(value)
                break
            if c in XARGS_ATTACHED_ONLY:
                if c == "i":
                    repl.append(a[j + 1:] or "{}")
                break
            raise Denied("xargs option '-%s' is not allowed" % c)
        i += 1
    words = args[i:]
    if not words:
        raise Denied("xargs needs an explicit command")
    if words[0] not in XARGS_TARGETS:
        raise Denied("xargs turns its input into arguments the guard cannot see, so it may "
                     "only run: %s" % ", ".join(sorted(XARGS_TARGETS)))
    if any(r and r in words[0] for r in repl):
        raise Denied("xargs replacement string inside the command name")
    check_command(words)


def check_python(args):
    i, isolated = 0, False
    while i < len(args) and re.fullmatch(r"-[IPBEsqu]+", args[i]):
        isolated = isolated or "I" in args[i]  # -P alone still honours PYTHONPATH
        i += 1
    if args[i:i + 1] != ["-m"] or len(args) < i + 2 or args[i + 1] not in PYTHON_MODULES:
        raise Denied("python is only allowed as 'python3 -I -m <module>' with module %s"
                     % ", ".join(sorted(PYTHON_MODULES)))
    if not isolated:
        raise Denied("run python with -I ('python3 -I -m ...'), so that files in the "
                     "current directory cannot replace the module")
    if args[i + 1] == "json.tool":
        files, skip = [], False
        for a in args[i + 2:]:
            if skip:
                skip = False
            elif a == "--indent":
                skip = True
            elif not a.startswith("-") or a == "-":
                files.append(a)
        if len(files) > 1:
            raise Denied("json.tool with an output file argument writes a file")


def check_command(words):
    if not words:
        return
    # Leading VAR=value assignments.
    while words and ASSIGN_RE.match(words[0]):
        name, value = words[0].split("=", 1)
        if name not in SAFE_ASSIGN:
            raise Denied("environment assignment '%s=' is not allowed" % name)
        if name in ("GIT_PAGER", "PAGER") and value not in ("", "cat"):
            raise Denied("%s may only be set to cat" % name)
        words = words[1:]
    if not words:
        return
    cmd, args = words[0], words[1:]
    if "/" in cmd:
        raise Denied("path-qualified command '%s' is not allowed; use the bare command "
                     "name" % cmd)

    if cmd in ("grep", "egrep", "fgrep"):
        # In Claude Code's shell, grep is the embedded ugrep. Its wrapper already sends
        # these options to the system grep; deny them here too, abbreviations included.
        if any(long_opt(a, "--filter", "--pager", "--view", "--config", "--save-config")
               for a in args):
            raise Denied("grep --filter, --pager, --view and --config run programs or read "
                         "a config that can; --save-config writes a file")
        return
    if cmd in SIMPLE_READONLY:
        return
    if cmd == "git":
        return check_git(args)
    if cmd == "find":
        return check_find(args)
    if cmd == "sed":
        return check_sed(args)
    if cmd in ("awk", "gawk", "mawk", "nawk"):
        return check_awk(args)
    if cmd == "xargs":
        return check_xargs(args)
    if cmd == "timeout":
        i = 0
        while i < len(args) and args[i].startswith("-"):
            i += 2 if args[i] in ("-s", "--signal", "-k", "--kill-after") else 1
        return check_command(args[i + 1:])  # skip the duration, keep the rest intact
    if cmd == "rg":
        if any(long_opt(a, "--pre", "--hostname-bin") for a in args):
            raise Denied("rg --pre and --hostname-bin run a program")
        return
    if cmd == "sort":
        if any(long_opt(a, "--output", "--compress-program") or re.match(r"^-[a-zA-Z]*o", a)
               for a in args):
            raise Denied("sort -o writes a file and --compress-program runs one")
        return
    if cmd == "uniq":
        if len(positional(args)) > 1:
            raise Denied("uniq with an output file argument writes a file")
        return
    if cmd == "tree":
        if any("o" in short_bundle(a) or "R" in short_bundle(a) for a in args):
            raise Denied("tree -o and -R write files")
        return
    if cmd == "file":
        if any(long_opt(a, "--compile") or "C" in short_bundle(a) for a in args):
            raise Denied("file -C writes a compiled magic file")
        return
    if cmd == "node":
        if len(args) == 2 and args[0] in ("--check", "-c") and not args[1].startswith("-"):
            return
        raise Denied("only 'node --check <file>' is allowed")
    if PYTHON_RE.match(cmd):
        return check_python(args)
    raise Denied("'%s' is not in the reviewer's read-only command allowlist" % cmd)


def check(command):
    """Raise Denied unless every part of the command is read-only."""
    scan_expansions(command)
    for segment in split_segments(tokenize(command)):
        check_command(segment)


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") not in ("Bash", None):
        return 0
    command = (data.get("tool_input") or {}).get("command") or ""
    if command.strip():
        check(command)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Denied as exc:
        reason = str(exc)
    except Exception as exc:  # fail closed on anything unexpected
        reason = "guard could not parse the command (%s: %s)" % (type(exc).__name__, exc)
    sys.stderr.write(
        "BLOCKED by finish-task-reviewer read-only guard: %s. The reviewer must not "
        "modify files or run tests, builds or scripts. Use the Read or Grep tool or a simple "
        "read-only command (git diff/log/show, grep, rg, find, cat, sed -n) instead, and "
        "propose any check that needs execution under 'Verification possible'; do not try "
        "to work around this guard.\n" % reason
    )
    sys.exit(2)
