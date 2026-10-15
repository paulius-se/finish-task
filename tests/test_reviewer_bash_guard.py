"""Tests for scripts/reviewer_bash_guard.py and its wiring in the reviewer agent.

Every DENIED case is a write, program run or expansion that reached the shell
before the guard was hardened, or one of the same family; most were reproduced
on macOS (zsh, BSD sed/sort/xargs, Apple git) when the guard was hardened.
ALLOWED cases are ordinary reviewer commands that must keep working.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import unittest

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD = os.path.join(SKILL_DIR, "scripts", "reviewer_bash_guard.py")
AGENT = os.path.join(os.path.dirname(os.path.dirname(SKILL_DIR)), "agents",
                     "finish-task-reviewer.md")

spec = importlib.util.spec_from_file_location("reviewer_bash_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

ALLOWED = [
    "git status --porcelain",
    "git -C BOL/BOL diff 1a2b3c4 --stat",
    "git diff 1a2b3c4 -- src/app.py",
    "git log --oneline 1a2b3c4..HEAD",
    "git log -S'Order' --oneline",
    "git log --format='%h %s' -n 5",
    "git show HEAD~1:src/app.py",
    "git show HEAD@{1} --stat",
    "git rev-parse --abbrev-ref @{upstream}",
    "git blame -L 10,20 src/app.py",
    "git grep -n 'def main' -- '*.py'",
    "git grep -e Owner",
    "git branch --show-current",
    "git branch -vv",
    "git branch -a --contains 1a2b3c4",
    "git branch --list 'BOL-*'",
    "git branch --format='%(refname:short)'",
    "git config --get remote.origin.url",
    "git config --global --get user.name",
    "git remote -v",
    "git stash list",
    "GIT_PAGER=cat git log -1",
    "git diff 1a2b3c4 | head -100",
    "cd BOL/BOL && git status",
    "grep -rn 'foo$' src",
    'grep -n "foo$" src/app.py',
    "grep -n '$ARGUMENTS' SKILL.md",
    "grep -n '`git diff`' SKILL.md",
    "rg -n TODO --glob '*.py'",
    "rg --pre-glob '*.gz' foo",
    "find . -name '*.py' -not -path './.venv/*'",
    "find src -name '*.py' -exec grep -l foo {} +",
    "find src -type f -exec wc -l {} \\;",
    "sed -n '10,40p' src/app.py",
    "sed -n '/^def /p' src/app.py",
    "sed -n '/start/,/end/p' src/app.py",
    "sed -n '$p' src/app.py",
    "sed -n '5,+3p' src/app.py",
    "sed -n '1,5{p;}' src/app.py",
    "sed -n -e 1p -e 3p src/app.py",
    "sed -n '/[0-9]/p' src/app.py",
    "sed 's/a/b/g' src/app.py",
    "sed -E 's/(foo|bar)/x/2' src/app.py",
    "sed 5q src/app.py",
    "sed 'y/abc/xyz/' src/app.py",
    "awk '{print $1}' src/app.py",
    "awk -F: 'NR>1 {print $2}' /etc/passwd",
    "awk -v n=3 'NR<=n && $1 != \"\" || NF' src/app.py",
    "head -50 src/app.py",
    "tail -n 20 src/app.py",
    "ls -la 2>/dev/null",
    "cat a b 2>&1 | head",
    "wc -l src/app.py",
    "jq '.scripts' package.json",
    "git ls-files '*.py' | xargs grep -n foo",
    "find . -name '*.md' -print0 | xargs -0 wc -l",
    "xargs -n 1 echo",
    "sort -rn -k2 counts.txt | uniq -c",
    "LC_ALL=C sort -u names.txt",
    "python3 -I -m json.tool package.json",
    "python3 -I -m json.tool --indent 2 package.json",
    "python3 -I -m pyflakes src/app.py",
    "python3 -IB -m pycodestyle src/app.py",
    "node --check src/index.js",
    "shellcheck scripts/run.sh",
    "yamllint .github/workflows/ci.yml",
    "timeout 10 git log --oneline",
    "diff -u a.txt b.txt",
    "tree -L 2 src",
    "file README.md",
    "test -f README.md && echo yes",
]

DENIED = {
    # Command-path spoofing: a repository script named like an allowed tool.
    "./cat README.md": "path-qualified",
    "/tmp/x/grep foo": "path-qualified",
    "node_modules/.bin/tsc --noEmit": "path-qualified",
    "find . -exec ./script.sh {} \\;": "path-qualified",
    "timeout 5 ./run": "path-qualified",
    # sed writes and executions (BSD -I, address + w, attached -e, s flags).
    "sed -i '' s/a/b/ f.txt": "-i",
    "sed -I '' s/a/b/ f.txt": "-I",
    "sed -i.bak s/a/b/ f.txt": "-i",
    "sed --in-place s/a/b/ f.txt": "--in-place",
    "sed --in-pl s/a/b/ f.txt": "--in-pl",
    "sed -n '1w out.txt' f.txt": "'w'",
    "sed -n '$w out.txt' f.txt": "'w'",
    "sed -n -e'1w out.txt' f.txt": "'w'",
    "sed --expression='1w out.txt' f.txt": "'w'",
    "sed 's/x/y/w out.txt' f.txt": "could not be checked",
    "sed 's/x/y/gw out.txt' f.txt": "could not be checked",
    "sed 's/x/y/ge' f.txt": "could not be checked",
    "sed 1e f.txt": "'e'",
    "sed '1r /etc/hosts' f.txt": "'r'",
    "sed -n '/x/{w out.txt' f.txt": "'w'",
    "sed -f script.sed f.txt": "-f",
    "sed -l -n '1w out.txt' f.txt": "-l",
    "sed 's/[/]/g;/w out/p' f.txt": "bracket",
    # sort and other tools with output-file or program options.
    "sort -o out.txt f.txt": "sort -o",
    "sort -ro out.txt f.txt": "sort -o",
    "sort --o=out.txt f.txt": "sort -o",
    "sort --compress-program=sh f.txt": "compress-program",
    "uniq in.txt out.txt": "output file",
    "file -C -m magic": "file -C",
    "file --compile -m magic": "file -C",
    "tree -o out.txt": "tree -o",
    "tree -ao out.txt": "tree -o",
    "tree -R -H . -L 1": "tree -o",
    # Claude Code's embedded bfs (find) and ugrep (grep).
    "find . -name x -rm": "find -rm",
    "grep --filter='*:sh' foo .": "grep --filter",
    "grep --pag=x foo .": "grep --filter",
    "grep --save-config": "grep --filter",
    "grep --config=evil foo .": "grep --filter",
    "rg --pre cat foo": "--pre",
    "rg --pre=cat foo": "--pre",
    "rg --hostname-bin=x --hyperlink-format=x foo": "--hostname-bin",
    # git writes and program runs, including abbreviated long options.
    "git diff --output=x.txt": "may write files",
    "git log -p --ext-diff": "may write files",
    "git grep -Ocat foo": "git grep -O",
    "git grep -iO'touch x' foo": "git grep -O",
    "git grep --open-files=cat foo": "git grep -O",
    "git branch --unset-up": "not a read-only listing option",
    "git branch --set-upstream-t=origin/x": "not a read-only listing option",
    "git branch -D old": "not a read-only listing option",
    "git branch --edit-desc": "not a read-only listing option",
    "git branch new-branch": "creates a branch",
    "git config user.name x": "only 'git config --get",
    "git config --get x --unset y": "--unset",
    "git config --list --edit": "--edit",
    "git -c core.pager=sh log": "global option",
    "git checkout main": "allowlist",
    "git stash": "allowlist",
    "git commit -m x": "allowlist",
    # Expansions that change the words after the check.
    "TERM=--output=out.txt; git diff $TERM": "expansion",
    "git diff $X": "expansion",
    'git diff "$X"': "expansion",
    "git diff ${X}": "expansion",
    "find . $'-delete'": "expansion",
    'git diff $"--output=x"': "expansion",
    "find . -name x {-delete,}": "brace expansion",
    "find . -name x {-del'ete',}": "brace expansion",
    "echo {1..3}": "brace expansion",
    "echo $(rm -rf x)": "expansion",
    "echo `id`": "command substitution",
    'echo "`id`"': "command substitution",
    "cat <(ls)": "process substitution",
    "(cd x && rm y)": "subshells",
    "ls *(e:'rm x':)": "subshells",
    "grep 'unbalanced": "unbalanced",
    # xargs: stdin becomes arguments, BSD -J, replacement in the command name.
    "echo --output=x | xargs git diff": "xargs",
    "echo -delete | xargs find .": "xargs",
    "echo f | xargs -J cat cp cat out.txt": "may only run",
    "echo rm | xargs -I cat cat -rf x": "replacement string",
    "xargs sh -c 'rm x'": "xargs",
    "xargs --max-args 1 cat": "=value",
    "xargs": "explicit command",
    # awk program runs and writes.
    "awk 'BEGIN { c = \"sh\"; print \"x\" | c }'": "awk program",
    "awk 'BEGIN { system(\"rm x\") }'": "awk program",
    "awk '{ print > \"out.txt\" }' f.txt": "awk program",
    "awk '{ printf \"%s\", $0 >> f }' f.txt": "awk program",
    "awk '@load \"x\"; {print}' f.txt": "awk program",
    "awk -f prog.awk f.txt": "-f",
    "gawk -i inplace '{print}' f.txt": "-i",
    # python and node: cwd shadowing, bytecode and output files, preloads.
    "python3 -m pyflakes src/app.py": "-I",
    "python3 -P -m pyflakes src/app.py": "-I",
    "python3 -I -m py_compile f.py": "python is only allowed",
    "python3 -I -m json.tool in.json out.json": "output file",
    "python3 -I -m json.tool --indent 2 in.json out.json": "output file",
    "python3 -I -m mypy .": "python is only allowed",
    "python3 -c 'print(1)'": "python is only allowed",
    "python3 script.py": "python is only allowed",
    "node --check --require=./evil.js": "node --check",
    "node -e 'x'": "node --check",
    # Linters that load repository code, write caches or have write modes.
    "flake8 --output-file=out.txt .": "allowlist",
    "mypy --install-types --non-interactive .": "allowlist",
    "pylint src": "allowlist",
    "eslint --init": "allowlist",
    "tsc --noEmit false": "allowlist",
    "ruff check --add-noqa .": "allowlist",
    # Redirections and assignments.
    "echo x > f.txt": "redirection",
    "echo x >> f.txt": "redirection",
    "cat a >| f.txt": "redirection",
    "cat <> f.txt": "operator",
    "echo x &> f.txt": "redirection",
    "ls 1>out.txt": "redirection",
    "PATH=. ls": "assignment",
    "GIT_PAGER='sh -c x' git log": "cat",
    # Plain writers and runners.
    "rm -rf x": "allowlist",
    "touch x": "allowlist",
    "tee x": "allowlist",
    "bash -c ls": "allowlist",
    "env ls": "allowlist",
    "make test": "allowlist",
    "npm test": "allowlist",
    "pytest": "allowlist",
    "curl https://example.org": "allowlist",
}


def denial(command):
    try:
        guard.check(command)
    except guard.Denied as exc:
        return str(exc)
    except Exception as exc:  # the hook fails closed on these too
        return "error: %s" % exc
    return None


class GuardDecisions(unittest.TestCase):
    def test_allowed(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertIsNone(denial(command))

    def test_denied_with_reason(self):
        for command, reason in DENIED.items():
            with self.subTest(command=command):
                got = denial(command)
                self.assertIsNotNone(got, "allowed")
                self.assertIn(reason, got)


def run_hook(argv, payload):
    return subprocess.run(argv, input=payload, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=True)


def bash_payload(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


class GuardProcess(unittest.TestCase):
    """The script as Claude Code runs it: JSON on stdin, exit 2 blocks."""

    def test_exit_codes(self):
        argv = [sys.executable, "-I", GUARD]
        self.assertEqual(run_hook(argv, bash_payload("git status")).returncode, 0)
        blocked = run_hook(argv, bash_payload("rm -rf x"))
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("BLOCKED", blocked.stderr)

    def test_fails_closed_on_bad_input(self):
        self.assertEqual(run_hook([sys.executable, "-I", GUARD], "not json").returncode, 2)


def agent_frontmatter():
    with open(AGENT) as fh:
        text = fh.read()
    return text.split("---", 2)[1]


@unittest.skipUnless(os.path.exists(AGENT), "reviewer agent not installed next to the skill")
class AgentWiring(unittest.TestCase):
    """The reviewer's real tool list and hook command, read from the agent file."""

    def test_tools_are_read_only_plus_guarded_bash(self):
        tools = re.search(r"^tools:\s*(.+)$", agent_frontmatter(), re.M).group(1)
        self.assertEqual([t.strip() for t in tools.split(",")], ["Read", "Grep", "Glob", "Bash"])

    def test_hook_command_blocks_and_fails_closed(self):
        front = agent_frontmatter()
        self.assertRegex(front, r'matcher:\s*"Bash"')
        command = re.search(r"command:\s*'(.+)'\s*$", front, re.M).group(1)
        sh = ["/bin/sh", "-c", command]
        self.assertEqual(run_hook(sh, bash_payload("git log -1")).returncode, 0)
        self.assertEqual(run_hook(sh, bash_payload("sed -i '' s/a/b/ f")).returncode, 2)
        self.assertEqual(run_hook(sh, "{").returncode, 2)


if __name__ == "__main__":
    unittest.main()
