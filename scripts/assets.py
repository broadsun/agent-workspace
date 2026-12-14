"""Private, content-addressed snapshots. Never execute skill installers."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile

from common import (LOCAL, atomic_write, config, digest, expand, portable,
                    read_json, run, write_json)

IGNORED = {".git", "__pycache__", ".DS_Store"}
SENSITIVE = {".env", "auth.json", "credentials.json", "id_rsa", "id_ed25519",
             ".npmrc", ".pypirc", ".netrc", ".git-credentials"}


def tree_files(source):
    """Dereference links for migration, detect missing links and cycles."""
    files = {}
    def visit(path, relative, parents):
        resolved = path.resolve(strict=True)
        if resolved.is_dir():
            if resolved in parents:
                raise ValueError("Symlink cycle")
            for child in sorted(path.iterdir()):
                if child.name not in IGNORED:
                    visit(child, relative / child.name, parents | {resolved})
        elif resolved.is_file():
            if (path.name in SENSITIVE or resolved.name in SENSITIVE
                    or path.name.startswith(".env.") or resolved.name.startswith(".env.")
                    or path.suffix in {".key", ".pem", ".p12"}):
                raise ValueError(f"Credential-like asset excluded: {relative}")
            files[relative.as_posix()] = {
                "sha256": digest(path), "mode": path.stat().st_mode & 0o777
            }
        else:
            raise ValueError(f"Unsupported asset: {relative}")
    visit(source, Path("."), set())
    return files


def tree_hash(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def store_skill(source, files):
    folder = LOCAL / "snapshots/skills" / tree_hash(files)
    if folder.exists():
        if tree_files(folder) != files:
            raise ValueError("Existing snapshot hash mismatch")
        return str(folder.relative_to(LOCAL))
    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=folder.parent))
    try:
        for relative, meta in files.items():
            dest = staging / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / relative, dest)
            dest.chmod(meta["mode"])
        if tree_files(staging) != files:
            raise ValueError("Asset changed during snapshot")
        staging.rename(folder)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return str(folder.relative_to(LOCAL))


def inventory(dry_run=False):
    cfg = config()
    roots = cfg["inventory_roots"]
    if len({x["id"] for x in roots}) != len(roots):
        raise ValueError("Duplicate inventory root IDs")
    entries = []
    for root in roots:
        source = expand(root["path"])
        if not source.is_dir():
            entries.append({"kind": "skills", "id": root["id"], "status": "blocked",
                            "reason": "Source directory absent", "path": root["path"]})
            continue
        lock = source.parent / ".skill-lock.json"
        records = read_json(lock).get("skills", {}) if lock.is_file() else {}
        for skill in sorted(source.iterdir()):
            if skill.name.startswith("."):
                continue
            metadata_only = skill.name in root.get("metadata_entries", [])
            entry = {"kind": "metadata" if metadata_only else "skills",
                     "id": root["id"] + "/" + skill.name,
                     "path": portable(skill), "restore": root.get("restore", True),
                     "provenance": records.get(skill.name, {}),
                     "resolved_source": portable(skill.resolve())}
            if skill.is_symlink() and any(
                    expand(item["path"]).resolve() in skill.resolve().parents for item in roots):
                entry["link_to"] = portable(skill.resolve())
            try:
                if not metadata_only:
                    content = (skill / "SKILL.md").read_text(encoding="utf-8")
                    if not content.strip():
                        raise ValueError("Empty SKILL.md")
                files = tree_files(skill)
                if not files:
                    raise ValueError("Empty asset directory")
                entry.update(status="ready", files=files, sha256=tree_hash(files))
                entry["snapshot"] = (f"snapshots/skills/{entry['sha256']}" if dry_run
                                     else store_skill(skill, files))
            except (OSError, ValueError, RuntimeError) as error:
                entry.update(status="blocked", reason=str(error))
            entries.append(entry)
    for directory in cfg.get("cli_inventory_dirs", []):
        path = expand(directory)
        if not path.is_dir():
            entries.append({"kind": "cli", "id": directory, "path": directory,
                            "status": "blocked", "reason": "CLI directory absent"})
            continue
        for executable in sorted(path.iterdir()):
            if executable.name.startswith(".") or executable.is_dir():
                continue
            entry = {"kind": "cli", "id": executable.name, "path": portable(executable),
                     "platform": platform.system(), "machine": platform.machine(),
                     "resolved_source": portable(executable.resolve())}
            try:
                with executable.open("rb") as stream:
                    header = stream.read(2)
                entry.update(sha256=digest(executable), mode=executable.stat().st_mode & 0o777)
                entry["snapshot"] = "snapshots/cli/" + entry["sha256"]
                if not dry_run:
                    dest = LOCAL / entry["snapshot"]
                    if not dest.exists():
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        fd, temporary = tempfile.mkstemp(dir=dest.parent)
                        os.close(fd)
                        try:
                            shutil.copyfile(executable, temporary)
                            if digest(temporary) != entry["sha256"]:
                                raise ValueError("Executable changed during snapshot")
                            os.replace(temporary, dest)
                        finally:
                            if os.path.exists(temporary):
                                os.unlink(temporary)
                # Script launchers can depend on an unrecorded virtual environment.
                entry["status"] = "blocked" if header == b"#!" else "ready"
                if header == b"#!":
                    entry["reason"] = "Launcher saved; interpreter/packages or install recipe still required"
                elif platform.system() == "Darwin":
                    # Copying a binary alone is insufficient if it needs non-system dylibs.
                    result = run(["otool", "-L", executable], check=False)
                    libraries = [line.strip().split(" (", 1)[0]
                                 for line in result.stdout.decode(errors="replace").splitlines()[1:]
                                 if line.startswith("\t")]
                    entry["libraries"] = libraries
                    if result.returncode or not libraries or any(
                            not lib.startswith(("/usr/lib/", "/System/Library/")) for lib in libraries):
                        entry.update(status="blocked",
                                     reason="Binary dependency closure requires an install recipe")
                else:
                    entry.update(status="blocked",
                                 reason="Binary dependency closure not checked on this platform")
                if executable.name in cfg.get("cli_external_runtime", {}):
                    entry.update(status="blocked",
                                 reason=cfg["cli_external_runtime"][executable.name])
            except (OSError, ValueError) as error:
                entry.update(status="blocked", reason=str(error))
            entries.append(entry)
    report = {"version": 1, "entries": entries}
    if not dry_run:
        write_json(LOCAL / "manifests/assets.json", report)
    blocked = [{"id": x["id"], "reason": x["reason"]} for x in entries if x["status"] != "ready"]
    print(json.dumps({"total": len(entries), "ready": len(entries) - len(blocked),
                      "blocked": blocked, "dry_run": dry_run}, ensure_ascii=False, indent=2))
    return bool(blocked)


def snapshot_path(entry):
    path = (LOCAL / entry["snapshot"]).resolve()
    if LOCAL.resolve() not in path.parents:
        raise ValueError("Snapshot escapes private directory")
    return path


def verify_inventory(report):
    issues = []
    if report.get("version") != 1 or not report.get("entries"):
        return ["Empty/unsupported asset manifest"]
    for entry in report["entries"]:
        if entry["status"] != "ready":
            issues.append(f"asset blocked: {entry['id']}: {entry.get('reason', '')}")
            continue
        try:
            source = snapshot_path(entry)
            if entry["kind"] in ("skills", "metadata"):
                if tree_files(source) != entry["files"] or tree_hash(entry["files"]) != entry["sha256"]:
                    raise ValueError("Snapshot content mismatch")
            elif digest(source) != entry["sha256"]:
                raise ValueError("Snapshot content mismatch")
            dest = expand(entry["path"])
            if entry["kind"] in ("skills", "metadata"):
                if tree_files(dest) != entry["files"]:
                    raise ValueError("Installed skill differs from snapshot")
            elif digest(dest) != entry["sha256"]:
                raise ValueError("Installed executable differs from snapshot")
        except (ValueError, RuntimeError, OSError) as error:
            issues.append(f"asset {entry['id']}: {error}")
    return issues


def restore(kind, dry_run=False):
    report = read_json(LOCAL / "manifests/assets.json")
    if report.get("version") != 1 or not report.get("entries"):
        raise ValueError("Empty/unsupported asset manifest")
    actions, problems = [], []
    for entry in report["entries"]:
        selected_kinds = ("skills", "metadata") if kind == "skills" else ("cli",)
        if entry["kind"] not in selected_kinds or not entry.get("restore", True):
            continue
        if entry["status"] != "ready":
            problems.append(entry["id"] + ": " + entry.get("reason", "incomplete"))
            continue
        source, dest = snapshot_path(entry), expand(entry["path"])
        try:
            if kind == "skills":
                if tree_files(source) != entry["files"] or tree_hash(entry["files"]) != entry["sha256"]:
                    raise ValueError("Snapshot content mismatch")
            elif digest(source) != entry["sha256"]:
                raise ValueError("Snapshot content mismatch")
            if dest.exists() or dest.is_symlink():
                same = (tree_files(dest) == entry["files"] if kind == "skills"
                        else digest(dest) == entry["sha256"])
                if not same:
                    raise ValueError("Destination conflict; preserved")
                continue
            if kind == "cli" and (entry["platform"] != platform.system()
                                   or entry["machine"] != platform.machine()):
                raise ValueError("Executable platform differs; reinstall required")
            actions.append((entry, source, dest))
        except (ValueError, OSError, RuntimeError) as error:
            problems.append(entry["id"] + ": " + str(error))
    # Preflight every selected asset before restoring any of them.
    if problems:
        raise ValueError("Restore incomplete:\n" + "\n".join(problems))
    for entry, source, dest in actions:
        if dry_run:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        if kind == "skills":
            if entry.get("link_to"):
                dest.symlink_to(os.path.relpath(expand(entry["link_to"]).resolve(),
                                               dest.parent.resolve()),
                                target_is_directory=True)
                continue
            staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=dest.parent))
            try:
                shutil.copytree(source, staging, dirs_exist_ok=True)
                if tree_files(staging) != entry["files"]:
                    raise ValueError("Restored hash mismatch")
                if dest.exists() or dest.is_symlink():
                    raise ValueError("Destination appeared during restore")
                staging.rename(dest)
            finally:
                if staging.exists():
                    shutil.rmtree(staging)
        else:
            atomic_write(dest, source.read_bytes(), entry["mode"])
    if not dry_run:
        for entry, source, dest in actions:
            actual = tree_files(dest) if kind == "skills" else digest(dest)
            expected = entry["files"] if kind == "skills" else entry["sha256"]
            if actual != expected:
                raise ValueError(f"Restored content differs: {entry['id']}")
    print(json.dumps({"kind": kind, "restore_or_plan": len(actions), "dry_run": dry_run}))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["inventory", "restore"])
    parser.add_argument("--kind", choices=["skills", "cli"], default="skills")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        return int(inventory(args.dry_run)) if args.command == "inventory" else restore(args.kind, args.dry_run)
    except (ValueError, OSError, RuntimeError, KeyError) as error:
        print(f"Blocked: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
