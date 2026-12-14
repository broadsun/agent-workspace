"""Filesystem adapters for clients with project rules and copied skills."""
import copy
from pathlib import Path
import shutil
import tempfile

from assets import tree_files
from common import expand, portable


def pointer_paths(item):
    if item.get("pointer_scope") == "none":
        if item.get("projects") or item.get("pointer_files"):
            raise ValueError("pointer_scope none requires empty projects and pointer_files")
        return []
    if item.get("pointer_scope", "global") == "project":
        projects = item.get("projects", [])
        if not projects:
            raise ValueError("Project-scoped client has no projects; "
                             "run bootstrap.sh --agent CLIENT --project DIR")
        targets = []
        for value in projects:
            project = expand(value)
            if not project.is_dir():
                raise ValueError(f"Configured project is missing: {project}")
            targets.append(project / "AGENTS.md")
        return targets
    return [expand(value) for value in item["pointer_files"]]


def check_skill_target(item, target):
    mode = item.get("skill_mode", "symlink")
    if mode not in ("symlink", "copy"):
        raise ValueError("skill_mode must be symlink or copy")
    if item.get("require_existing_skills_dir") and not target.is_dir():
        raise ValueError(f"Client skill directory absent; initialize client or configure its workspace: {target}")
    builtin = item.get("builtin_skills_dir")
    if builtin and not expand(builtin).is_dir():
        raise ValueError(f"Client built-in skill directory absent: {expand(builtin)}")
    return mode


def native_skill(item, name):
    return expand(item["builtin_skills_dir"]) / name if item.get("builtin_skills_dir") else None


def copy_skill(source, destination, files):
    """Stage the whole skill, dereference links and verify before exposing it."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".agent-workspace-", dir=destination.parent))
    try:
        for relative, metadata in files.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / relative, path)
            path.chmod(metadata["mode"])
        if tree_files(staging) != files:
            raise ValueError(f"Skill changed during copy: {source.name}")
        if destination.exists() or destination.is_symlink():
            raise ValueError(f"Destination appeared during copy: {destination}")
        staging.rename(destination)
        if tree_files(destination) != files:
            raise ValueError(f"Installed skill differs from source: {source.name}")
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def doubao_config(cfg, project, workspace=None):
    """Prepare a private adapter config without writing or guessing a profile."""
    updated = copy.deepcopy(cfg)
    item = updated["clients"].get("doubao", {})
    if not project and not item.get("projects"):
        raise ValueError("Specify your chosen folder with --project DIR; "
                         "bootstrap.sh --agent doubao never selects the current directory implicitly")
    if project:
        project = Path(project).expanduser().resolve()
        if not project.is_dir():
            raise ValueError(f"Project does not exist: {project}")
    if workspace:
        root = Path(workspace).expanduser().resolve()
    elif item.get("enabled") and item.get("skills_dir"):
        root = expand(item["skills_dir"]).parent
    else:
        base = Path.home() / "Library/Application Support/Doubao"
        candidates = sorted(p.parent for p in base.glob("*/.doubao/agent_mode/workspace/.user_skills")
                            if p.is_dir() and (p.parent / ".skills").is_dir())
        if len(candidates) != 1:
            raise ValueError("Cannot select one Doubao workspace; open Doubao Work, then supply --workspace DIR")
        root = candidates[0]
    if root.name != "workspace" or not (root / ".user_skills").is_dir() or not (root / ".skills").is_dir():
        raise ValueError("Doubao workspace must already contain .user_skills and .skills; no directories created")
    # Changing profile or project invalidates previous runtime observations.
    projects = list(item.get("projects", []))
    if project:
        value = portable(project)
        if value not in projects:
            projects.append(value)
    item.update({
        "enabled": True,
        "skills_dir": portable(root / ".user_skills"),
        "builtin_skills_dir": portable(root / ".skills"),
        "skill_mode": "copy",
        "require_existing_skills_dir": True,
        "pointer_scope": "project",
        "pointer_files": [],
        "projects": projects,
        "runtime_verified": False,
        "evidence": "Local client skill-authoring instructions specify workspace/.user_skills; "
                    "primary-folder loader reads AGENTS.md. Runtime loading is not tested by this installer."
    })
    updated["clients"]["doubao"] = item
    # An external path in a snapshot is not authorization to copy into this profile.
    check_skill_target(item, root / ".user_skills")
    pointer_paths(item)
    return updated


def prepare_clients(cfg, selected, project=None, workspace=None):
    """Enable explicit client selections, preserving all unselected configuration."""
    names = list(dict.fromkeys(selected))
    if not names or any(name not in cfg["clients"] for name in names):
        raise ValueError("Choose configured client names with --agent")
    if (project or workspace) and len(names) != 1:
        raise ValueError("--project and --workspace require exactly one --agent")
    updated = copy.deepcopy(cfg)
    for name in names:
        if name == "doubao":
            updated = doubao_config(updated, project, workspace)
        else:
            if project or workspace:
                raise ValueError(f"{name} uses configured global paths; "
                                 "--project/--workspace are only supported by the Doubao adapter")
            updated["clients"][name]["enabled"] = True
        pointer_paths(updated["clients"][name])
    return updated
