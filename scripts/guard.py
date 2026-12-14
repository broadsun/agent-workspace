"""Scan index blobs, filenames and publication candidates; fail closed."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

from common import LOCAL, ROOT, git

MAX_BYTES = 64 * 1024 * 1024


def load_rules():
    path = LOCAL / "leak-patterns.txt"
    lines = path.read_text(encoding="utf-8").splitlines()
    rules = []
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            rules.append((number, re.compile(line, re.IGNORECASE)))
        except re.error as error:
            raise ValueError(f"Invalid rule at line {number}: {error.msg}") from error
    if not rules:
        raise ValueError("Leak policy is empty; configure local/leak-patterns.txt")
    return rules


def names(raw):
    return [os.fsdecode(x) for x in raw.split(b"\0") if x]


def inspect(name, data, rules, mode="100644"):
    # An ignored path can still be forced into the index.
    if "local" in Path(name).parts or ".git" in Path(name).parts:
        return "private-path"
    if mode not in ("100644", "100755"):
        return "symlink/submodule/unsupported-file"
    if len(data) > MAX_BYTES:
        return "too-large-to-inspect"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "non-UTF8-content"
    if "\0" in text:
        return "binary-content"
    for number, pattern in rules:
        if pattern.search(name) or pattern.search(text):
            return f"policy-line-{number}"
    return None


def scan(repo, mode="--staged", paths=()):
    rules = load_rules()
    repo = Path(repo).resolve()
    entries = []
    if mode in ("--staged", "--candidates"):
        selected = set(names(git(repo, "diff", "--cached", "--name-only", "-z",
                                 "--diff-filter=ACMRT")))
        for entry in git(repo, "ls-files", "--stage", "-z").split(b"\0"):
            if not entry:
                continue
            meta, rawname = entry.split(b"\t", 1)
            filemode, oid, stage = meta.decode("ascii").split()
            name = os.fsdecode(rawname)
            if stage != "0":
                raise ValueError("Unmerged index; resolve conflicts before scanning")
            if mode == "--staged" and name not in selected:
                continue
            size = int(git(repo, "cat-file", "-s", oid))
            data = git(repo, "cat-file", "blob", oid) if filemode != "160000" and size <= MAX_BYTES else b""
            entries.append((name, data, filemode, "index",
                            "too-large-to-inspect" if size > MAX_BYTES else None))
    if mode in ("--candidates", "--all-tracked"):
        args = ["ls-files", "-z", "--cached"]
        if mode == "--candidates":
            args += ["--others", "--exclude-standard"]
        paths = [repo / x for x in set(names(git(repo, *args)))]
    if mode != "--staged":
        files = []
        for value in paths:
            path = Path(value)
            if not path.is_absolute():
                path = Path.cwd() / path
            if path.is_dir() and not path.is_symlink():
                for base, directories, filenames in os.walk(path, followlinks=False):
                    # Explicit scans do not silently skip ignored/private directories.
                    for directory in list(directories):
                        linked = Path(base) / directory
                        if linked.is_symlink():
                            files.append(linked)
                            directories.remove(directory)
                    files.extend(Path(base) / name for name in filenames)
            else:
                files.append(path)
        for path in sorted(set(files)):
            name = os.path.relpath(path, repo)
            if path.is_symlink():
                entries.append((name, b"", "120000", "worktree", None))
            elif not path.exists():
                # Tracked worktree deletions have no publishable working bytes.
                if mode == "paths":
                    raise ValueError(f"Missing scan input: {path}")
            elif path.stat().st_size > MAX_BYTES:
                entries.append((name, b"", "100644", "worktree", "too-large-to-inspect"))
            else:
                entries.append((name, path.read_bytes(), "100644", "worktree", None))
    findings = []
    for name, data, filemode, origin, failure in entries:
        reason = failure or inspect(name, data, rules, filemode)
        if reason:
            findings.append({"path": name, "origin": origin, "reason": reason})
    return {"mode": mode, "scanned": len(entries), "findings": findings,
            "ok": not findings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    for flag in ("staged", "candidates", "all-tracked"):
        group.add_argument("--" + flag, action="store_true")
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args()
    mode = ("paths" if args.paths else "--candidates" if args.candidates
            else "--all-tracked" if args.all_tracked else "--staged")
    try:
        report = scan(os.environ.get("LEAK_GUARD_GIT_REPO", ROOT), mode, args.paths)
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 0 if report["ok"] else 1
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Scan blocked: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
