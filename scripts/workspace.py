"""Client adapters, pointers, hooks and ordered recovery."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import sys

from common import (END, LOCAL, ROOT, START, atomic_write, config, digest, expand,
                    git, marked, portable, read_json, run, update_pointer, write_json)
from client_adapters import (check_skill_target, copy_skill, prepare_clients,
                             native_skill, pointer_paths)
from assets import tree_files
from guard import load_rules, scan


def clients(cfg, selected=()):
    result = {name: item for name, item in cfg["clients"].items()
              if item.get("enabled", True) and (not selected or name in selected)}
    if selected and set(selected) != set(result):
        raise ValueError("Unknown or disabled client")
    return result


def valid_skill(path):
    try:
        content = (path / "SKILL.md").read_text(encoding="utf-8")
        return bool(content.strip())
    except OSError:
        return False


def link(cfg, args, planned_skills=None):
    source = Path(args.source).expanduser() if args.source else expand(cfg["shared_skills"])
    planned_skills = planned_skills or {}
    if not source.is_dir() and not (args.dry_run and planned_skills):
        raise ValueError(f"Missing skill source: {source}")
    entries = ([p for p in sorted(source.iterdir()) if not p.name.startswith(".")]
               if source.is_dir() else sorted(planned_skills))
    if not entries:
        raise ValueError("Skill source is empty")
    errors, actions, native = [], [], []
    for name, item in clients(cfg, args.agent).items():
        target = Path(args.target_dir).expanduser() if args.target_dir else expand(item["skills_dir"])
        if args.target_dir and len(clients(cfg, args.agent)) != 1:
            raise ValueError("--target-dir requires one --agent")
        mode = check_skill_target(item, target)
        for skill in entries:
            if skill.name in item.get("protected", []):
                continue
            check_source = planned_skills.get(skill, skill) if args.dry_run else skill
            dest = target / skill.name
            builtin = native_skill(item, skill.name)
            if builtin is not None and (builtin.exists() or builtin.is_symlink()):
                if not valid_skill(builtin):
                    errors.append(f"{name}: invalid built-in skill: {skill.name}")
                elif dest.exists() or dest.is_symlink():
                    errors.append(f"{name}: duplicate built-in and user skill preserved: {skill.name}")
                else:
                    native.append(f"{name}/{skill.name}")
                continue
            if not valid_skill(check_source):
                errors.append(f"{name}: invalid SKILL.md: {skill.name}")
                continue
            if mode == "copy":
                try:
                    files = tree_files(check_source)
                    if dest.exists() or dest.is_symlink():
                        if dest.is_symlink() or tree_files(dest) != files:
                            raise ValueError("existing content differs; preserved")
                    else:
                        actions.append(("copy", check_source, dest, files))
                except (ValueError, OSError, RuntimeError) as error:
                    errors.append(f"{name}: {skill.name}: {error}")
                continue
            if dest.is_symlink() and dest.resolve() == skill.resolve():
                continue
            if dest.exists() or dest.is_symlink():
                errors.append(f"{name}: conflict preserved: {skill.name}")
                continue
            if target.is_dir() and any(p.is_symlink() and p.resolve() == skill.resolve()
                                       for p in target.iterdir()):
                continue
            actions.append(("symlink", skill, dest, None))
    # Resolve conflicts for every selected client before writing any of them.
    if not errors and not args.dry_run:
        for mode, source_path, dest, files in actions:
            if mode == "copy":
                copy_skill(source_path, dest, files)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.symlink_to(os.path.relpath(source_path.resolve(), dest.parent.resolve()),
                                target_is_directory=True)
    print(json.dumps({"linked_or_planned": sum(a[0] == "symlink" for a in actions),
                      "copied_or_planned": sum(a[0] == "copy" for a in actions),
                      "native_skills": native, "issues": errors}, ensure_ascii=False))
    return bool(errors)


def pointer_block(cfg):
    template = (ROOT / "templates/AGENTS.pointer.md").read_text(encoding="utf-8")
    template = template.replace("{{REGISTRY}}", portable(expand(cfg["registry"])))
    return START + "\n" + template.rstrip() + "\n" + END + "\n"


def registry_text(cfg):
    policy = cfg["writing_policy"]
    if policy.get("read_all_for_every_task") is not True:
        raise ValueError("Policy requires all configured knowledge repositories on every task")
    personal = cfg.get("knowledge_mode", "dual") == "personal"
    mode_note = ("本机为个人模式，只启用个人知识库；不要求下载、访问或创建工作知识库。"
                 if personal else
                 "本机为双库模式，任何任务都读取个人库和工作库；不要根据当前项目类型跳过其中一套。")
    result = ["# 本机知识库登记", "",
              "任何任务开始前，读取下面登记启用的全部知识库的 AGENTS.md；再按任务阅读相关内容。",
              mode_note, "已启用的入口不可访问时明确报告。", ""]
    for item in cfg["knowledge"]:
        result.append(f"- [{item['label']}] {expand(item['path']) / 'AGENTS.md'}")
    result += ["", "## 写入与发布", "",
               "读取范围不等于可发布范围。双库模式下，同一条通用知识可以同时保存到个人库和工作库；"
               "个人模式只写入本机启用的个人库。",
               "个人库只保存通用原理、抽象方法及去掉公司特征的经验；"
               "去掉公司名、业务/项目/服务标识、人员信息、私有域名、真实路径、源码、真实数据和文档链接。",
               "仅删公司名不够；内容仍能还原内部实现、业务事实或辨认来源时，继续抽象，不能写入个人库。",
               "具体工程证据、真实出处和内部细节只适合工作库；个人模式不为保存这些内容而下载或创建工作库。"
               "不要自动把工作内容复制到个人库。",
               "个人库提交前必须运行泄露扫描；关键词扫描不能代替语义检查。",
               policy.get("note", "")]
    if policy.get("restricted_sources"):
        result += ["", "当前按公司资料处理的来源：" + "、".join(policy["restricted_sources"])]
    return "\n".join(result) + "\n"


def pointers(cfg, args):
    registry = expand(cfg["registry"])
    block = pointer_block(cfg)
    text = registry_text(cfg)
    if args.project:
        project = Path(args.project).expanduser().resolve()
        if not project.is_dir():
            raise ValueError("Project directory does not exist")
        targets = [project / "AGENTS.md"]
    else:
        targets = [path for item in clients(cfg, getattr(args, "agent", [])).values()
                   for path in pointer_paths(item)]
    targets = list(dict.fromkeys(targets))
    # Validate all writes before modifying any file.
    for target in targets:
        if target.is_symlink():
            raise ValueError(f"Pointer is a symlink: {target}")
        update_pointer(target, block, True)
    if not args.dry_run:
        atomic_write(registry, text)
    for target in targets:
        update_pointer(target, block, args.dry_run)
    # Remove only our obsolete blocks; user text is retained byte for byte.
    legacy = (cfg.get("legacy_pointer_files", [])
              if not args.project and not getattr(args, "agent", []) else [])
    for value in legacy:
        target = expand(value)
        if target in targets or not target.exists():
            continue
        original = target.read_bytes().decode("utf-8")
        if START not in original:
            continue
        updated = marked(original, "")
        if not args.dry_run:
            backup = LOCAL / "backups" / (digest(target) + ".pointer")
            atomic_write(backup, original)
            atomic_write(target, updated)
    print(json.dumps({"pointers": len(targets), "registry": str(registry),
                      "dry_run": args.dry_run}, ensure_ascii=False))
    return 0


def hook_location(cfg, repo):
    repo = Path(git(repo, "rev-parse", "--show-toplevel").decode().strip())
    gitdir = Path(git(repo, "rev-parse", "--absolute-git-dir").decode().strip())
    own = gitdir / "hooks/pre-commit"
    active = Path(git(repo, "rev-parse", "--git-path", "hooks/pre-commit").decode().strip())
    if not active.is_absolute():
        active = repo / active
    if active.resolve() != own.resolve():
        known = cfg.get("hook_delegates", {})
        # A checked fingerprint is required: directory existence is not delegation evidence.
        expected = known.get(portable(active)) or known.get(str(active))
        if not active.is_file() or digest(active) != expected:
            raise ValueError("Active core.hooksPath is not a verified delegate; "
                             "record its checked pre-commit SHA256 in local/config.json")
        if gitdir.resolve() != (repo / ".git").resolve():
            raise ValueError("Verified delegate does not support this linked worktree")
    return own


def hook_body(previous=None):
    body = "#!/bin/sh\n# agent-workspace hook v2\nset -eu\n"
    body += 'repo="$(git rev-parse --show-toplevel)"\n'
    body += 'LEAK_GUARD_GIT_REPO="$repo" /bin/bash ' + shlex.quote(str(ROOT / "scripts/leak-guard.sh")) + " --staged\n"
    if previous:
        body += "exec " + shlex.quote(str(previous)) + ' "$@"\n'
    return body


def install_hooks(cfg, repo, dry_run=False):
    load_rules()
    hook = hook_location(cfg, repo)
    if hook.is_symlink():
        raise ValueError("Refusing to replace symlink hook")
    original = hook.read_bytes() if hook.exists() else b""
    if b"# agent-workspace hook v2\n" in original:
        # Keep chained predecessor, while refreshing a moved workspace's guard path.
        state = read_json(hook.parent / "agent-workspace.json")
        previous = state.get("previous")
    elif original and original.decode(errors="replace").strip().startswith(
            "#!/usr/bin/env bash\n\n# agent-workspace leak-guard\n"):
        lines = original.decode().strip().splitlines()
        if len(lines) != 4 or not lines[-1].endswith(' --staged || exit 1'):
            raise ValueError("Unexpected legacy hook content; preserved")
        previous = None
    else:
        previous = str(hook.with_name("pre-commit.before-agent-workspace-" + digest(hook)[:16])) if original else None
    if not dry_run:
        if previous and original and b"# agent-workspace hook v2\n" not in original:
            atomic_write(previous, original, hook.stat().st_mode & 0o777)
        atomic_write(hook, hook_body(previous), 0o755)
        from common import write_json
        write_json(hook.parent / "agent-workspace.json", {"previous": previous})
    print(f"Hook {'planned' if dry_run else 'installed'}: {repo}")
    return 0


def verify(cfg, knowledge_only=False, selected=()):
    issues, adapters = [], {}
    shared = expand(cfg["shared_skills"])
    expected = ([p for p in shared.iterdir() if not p.name.startswith(".")]
                if not knowledge_only and shared.is_dir() else [])
    if not knowledge_only and not expected:
        issues.append("shared skills missing or empty")
    for name, item in clients(cfg, selected).items():
        target = expand(item["skills_dir"])
        missing, invalid, native = [], [], []
        if not knowledge_only:
            try:
                check_skill_target(item, target)
            except ValueError as error:
                issues.append(f"{name}: {error}")
        for skill in expected:
            dest = target / skill.name
            builtin = native_skill(item, skill.name)
            if builtin is not None and (builtin.exists() or builtin.is_symlink()):
                if not valid_skill(builtin):
                    invalid.append(skill.name)
                elif dest.exists() or dest.is_symlink():
                    missing.append(skill.name)
                else:
                    native.append(skill.name)
                continue
            if not valid_skill(skill) or not valid_skill(dest):
                invalid.append(skill.name)
            elif item.get("skill_mode") == "copy":
                try:
                    if dest.is_symlink() or tree_files(dest) != tree_files(skill):
                        missing.append(skill.name)
                except (OSError, ValueError, RuntimeError):
                    invalid.append(skill.name)
            elif not dest.is_symlink() or dest.resolve() != skill.resolve():
                missing.append(skill.name)
        if not knowledge_only and (not target.is_dir() or missing or invalid):
            issues.append(f"{name}: skills incomplete")
        pointer_ok = True
        try:
            targets = pointer_paths(item)
        except ValueError as error:
            targets = []
            pointer_ok = False
            issues.append(f"{name}: {error}")
        for path in targets:
            if not path.is_file() or pointer_block(cfg) not in path.read_text():
                pointer_ok = False
        if item.get("pointer_scope") == "none":
            pointer_ok = None
            issues.append(f"{name}: knowledge pointer not configured; skills remain enabled")
        elif not pointer_ok:
            issues.append(f"{name}: pointer missing or stale")
        adapters[name] = {"skills_dir": str(target), "skills_checked": not knowledge_only,
                          "expected_skills": len(expected),
                          "invalid": invalid, "missing_or_conflicting": missing,
                          "skill_mode": item.get("skill_mode", "symlink"),
                          "native_skills": native,
                          "pointer_scope": item.get("pointer_scope", "global"),
                          "pointer_files": [str(p) for p in targets],
                          "pointer_ok": pointer_ok, "runtime_verified": item.get("runtime_verified", False),
                          "evidence": item.get("evidence", "")}
    registry = expand(cfg["registry"])
    if not registry.is_file() or registry.read_text() != registry_text(cfg):
        issues.append("knowledge registry missing or stale")
    for item in cfg["knowledge"]:
        path = expand(item["path"])
        entry = path / "AGENTS.md"
        if not entry.is_file() or not entry.read_text().strip():
            issues.append(f"knowledge {item['scope']}: missing/empty AGENTS.md")
        try:
            git(path, "rev-parse", "--show-toplevel")
        except RuntimeError:
            issues.append(f"knowledge {item['scope']}: not a git repository")
    cli_status = ({command: shutil.which(command) for command in cfg["required_clis"]}
                  if not knowledge_only else {})
    issues.extend(f"CLI missing: {key}" for key, value in cli_status.items() if not value)
    npm_manifest = LOCAL / "manifests/npm-global.txt"
    if not knowledge_only and npm_manifest.is_file():
        try:
            installed = json.loads(run(["npm", "ls", "-g", "--depth=0", "--json"]).stdout)
            for line in npm_manifest.read_text().splitlines():
                if line.strip() and not line.lstrip().startswith("#"):
                    name, version = line.strip().rsplit("@", 1)
                    if installed.get("dependencies", {}).get(name, {}).get("version") != version:
                        issues.append(f"npm version differs: {name}")
        except (OSError, ValueError, RuntimeError) as error:
            issues.append(f"npm verification: {error}")
    inventory_path = LOCAL / "manifests/assets.json"
    if knowledge_only:
        pass
    elif not inventory_path.is_file():
        issues.append("asset inventory absent")
    else:
        from assets import verify_inventory
        issues.extend(verify_inventory(read_json(inventory_path)))
    guards = []
    repos = [ROOT] + [expand(item["path"]) for item in cfg["knowledge"] if item["scope"] == "personal"]
    for repo in repos:
        try:
            hook = hook_location(cfg, repo)
            state = read_json(hook.parent / "agent-workspace.json")
            if hook.read_text() != hook_body(state.get("previous")) or not os.access(hook, os.X_OK):
                issues.append(f"hook missing or stale: {repo}")
            if state.get("previous") and not os.access(state["previous"], os.X_OK):
                issues.append(f"previous hook missing or not executable: {repo}")
            report = scan(repo, "--candidates")
            guards.append({"repo": str(repo), **report})
            if not report["ok"]:
                issues.append(f"publication scan failed: {repo}")
        except (ValueError, RuntimeError, OSError) as error:
            issues.append(f"guard: {error}")
    return {"ok": not issues, "issues": issues, "clients": adapters, "clis": cli_status,
            "scope": "knowledge-only" if knowledge_only else "full",
            "knowledge_mode": cfg.get("knowledge_mode", "dual"),
            "publication_scans": guards,
            "runtime_note": "Filesystem checks do not prove agent discovery or rule loading."}


def logged(argv, name):
    """Save complete install output, including failures, before reporting."""
    result = run(argv, check=False)
    atomic_write(LOCAL / "logs" / (name + ".log"), result.stdout + result.stderr)
    if result.returncode:
        raise RuntimeError(f"{name} failed ({result.returncode}); see local/logs/{name}.log")


def restore_cli(dry_run=False):
    brewfile = LOCAL / "manifests/Brewfile"
    npmfile = LOCAL / "manifests/npm-global.txt"
    if not brewfile.is_file() or not npmfile.is_file():
        raise ValueError("CLI manifests absent")
    packages = [x.strip() for x in npmfile.read_text().splitlines()
                if x.strip() and not x.lstrip().startswith("#")]
    import re
    if any(not re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+@\d+\.\d+\.\d+(?:-[\w.-]+)?", p)
           for p in packages):
        raise ValueError("npm manifests must pin exact package versions")
    if dry_run:
        print("Plan: Homebrew prerequisites -> pinned npm CLI -> local executable snapshots")
        return
    if not shutil.which("brew"):
        raise ValueError("Install Homebrew from https://brew.sh, then rerun bootstrap")
    logged(["brew", "bundle", "--file", brewfile, "--no-upgrade"], "brew")
    if not shutil.which("node") or not shutil.which("npm"):
        raise ValueError("Node/npm absent after Homebrew phase; check PATH and Brewfile")
    current = json.loads(run(["npm", "ls", "-g", "--depth=0", "--json"]).stdout)["dependencies"]
    for index, package in enumerate(packages):
        name, version = package.rsplit("@", 1)
        if current.get(name, {}).get("version") != version:
            logged(["npm", "install", "-g", package], f"npm-{index}")


def bootstrap(cfg, args):
    if args.agent:
        if args.all:
            raise ValueError("Choose --agent or --all, not both")
        if args.skip_cli or args.skip_skills:
            raise ValueError("--skip-cli/--skip-skills apply to full restore; "
                             "client setup uses --knowledge-only to skip skill distribution")
        return configure_clients(cfg, args)
    if args.project or args.workspace:
        raise ValueError("--project/--workspace require an explicit --agent")
    for command in ("git", "python3"):
        if not shutil.which(command):
            raise ValueError(f"Prerequisite missing: {command}")
    load_rules()
    # Preflight private pointers and hook delegation before installing anything.
    registry_text(cfg)
    # Validate project entries and client directories before package installation.
    for item in clients(cfg).values():
        pointer_paths(item)
        if not args.knowledge_only:
            check_skill_target(item, expand(item["skills_dir"]))
    repos = [ROOT] + [expand(x["path"]) for x in cfg["knowledge"] if x["scope"] == "personal"]
    for repo in repos:
        hook_location(cfg, repo)
    for item in cfg["knowledge"]:
        path = expand(item["path"]) / "AGENTS.md"
        if not path.is_file() or not path.read_text().strip():
            raise ValueError(f"Clone and initialize knowledge first: {item['scope']}")
    if args.knowledge_only:
        pointers(cfg, argparse.Namespace(project=None, dry_run=args.dry_run))
        for repo in repos:
            install_hooks(cfg, repo, args.dry_run)
        if args.dry_run:
            print("Knowledge-only dry run finished; nothing installed or written")
            return 0
        report = verify(cfg, knowledge_only=True)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    from assets import restore
    # Inspect every selected snapshot before invoking package managers.
    if not args.skip_cli:
        restore("cli", True)
    if not args.skip_skills:
        restore("skills", True)
    if not args.skip_cli:
        restore_cli(args.dry_run)
    if not args.skip_cli:
        restore("cli", args.dry_run)
    if not args.skip_skills:
        restore("skills", args.dry_run)
    planned = {}
    if args.dry_run and not args.skip_skills:
        from assets import snapshot_path
        for entry in read_json(LOCAL / "manifests/assets.json")["entries"]:
            if (entry["kind"] == "skills" and entry["status"] == "ready"
                    and expand(entry["path"]).parent == expand(cfg["shared_skills"])):
                planned[expand(entry["path"])] = snapshot_path(entry)
    if link(cfg, argparse.Namespace(source=None, agent=[], target_dir=None, dry_run=args.dry_run), planned):
        raise ValueError("Skill distribution incomplete")
    pointers(cfg, argparse.Namespace(project=None, dry_run=args.dry_run))
    for repo in repos:
        install_hooks(cfg, repo, args.dry_run)
    if args.dry_run:
        print("Dry run finished; nothing installed or written")
        return 0
    report = verify(cfg)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def configure_clients(cfg, args):
    updated = prepare_clients(cfg, args.agent, args.project, args.workspace)
    for item in updated["knowledge"]:
        entry = expand(item["path"]) / "AGENTS.md"
        if not entry.is_file() or not entry.read_text().strip():
            raise ValueError(f"Clone and initialize knowledge first: {item['scope']}")
    # Preflight pointer contents, registry and every selected skill without writes.
    registry = expand(updated["registry"])
    if registry.is_symlink():
        raise ValueError(f"Registry is a symlink: {registry}")
    pointers(updated, argparse.Namespace(project=None, agent=args.agent, dry_run=True))
    link_args = argparse.Namespace(source=None, agent=args.agent, target_dir=None, dry_run=True)
    if not args.knowledge_only and link(updated, link_args):
        return 1
    if args.dry_run:
        print("Client setup dry run finished; configuration and files unchanged")
        return 0
    if not args.knowledge_only:
        link_args.dry_run = False
        if link(updated, link_args):
            return 1
    pointers(updated, argparse.Namespace(project=None, agent=args.agent, dry_run=False))
    write_json(LOCAL / "config.json", updated)
    report = {"scope": "client-setup", "configured": True,
              "knowledge_only": args.knowledge_only,
              "clients": {name: {"projects": item.get("projects", []),
                                 "runtime_verified": item.get("runtime_verified", False)}
                          for name, item in clients(updated, args.agent).items()},
              "next": "Start a new client session and verify rule loading and knowledge access."}
    if "doubao" in args.agent:
        report["next"] += " In Doubao Work, select your configured folder as the primary folder."
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="bootstrap.sh: no --agent restores the full environment; "
               "--agent CLIENT configures only selected clients from local shared skills and knowledge. "
               "Client setup does not install CLI packages, restore snapshots or modify Git hooks.")
    parser.add_argument("command", choices=["link", "pointers", "hooks", "verify", "bootstrap"])
    parser.add_argument("repo", nargs="?")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--agent", action="append", default=[], metavar="CLIENT",
                        help="Select a client; repeat to select several. With bootstrap, configure only these clients.")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--source")
    parser.add_argument("--target-dir")
    parser.add_argument("--project", metavar="DIR",
                        help="User-selected folder for bootstrap --agent doubao; no implicit default")
    parser.add_argument("--workspace", help="Existing Doubao workspace containing .user_skills and .skills")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--skip-cli", action="store_true")
    parser.add_argument("--skip-skills", action="store_true")
    parser.add_argument("--knowledge-only", action="store_true",
                        help="Install/check knowledge pointers and hooks without CLI or skill assets")
    args = parser.parse_args()
    try:
        cfg = config()
        if args.knowledge_only and args.command not in ("bootstrap", "verify"):
            raise ValueError("--knowledge-only is supported by bootstrap and verify")
        if args.command == "link":
            if not args.all and not args.agent:
                raise ValueError("Choose --all or --agent")
            return int(link(cfg, args))
        if args.command == "pointers":
            return pointers(cfg, args)
        if args.command == "hooks":
            return install_hooks(cfg, Path(args.repo) if args.repo else ROOT, args.dry_run)
        if args.command == "verify":
            report = verify(cfg, knowledge_only=args.knowledge_only, selected=args.agent)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] else 1
        return bootstrap(cfg, args)
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        if args.command == "verify":
            print(json.dumps({"ok": False, "issues": [str(error)]}, ensure_ascii=False))
        else:
            print(f"Blocked: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
