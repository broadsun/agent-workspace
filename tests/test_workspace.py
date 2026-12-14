"""Regression tests use synthetic assets and isolated homes, without network."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1]


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        for name in ("scripts", "templates"):
            shutil.copytree(SOURCE / name, self.repo / name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1",
                        CODEX_HOME=str(self.home / "custom-codex"))
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LEAK_GUARD_GIT_REPO"):
            self.env.pop(key, None)
        self.cmd("git", "init", "-q")
        self.write(self.repo / ".gitignore", "/local/\n")
        self.write(self.repo / "local/leak-patterns.txt", "RESTRICTED_EXAMPLE\n")
        self.cfg = json.loads((SOURCE / "templates/clients.example.json").read_text())
        self.cfg["required_clis"] = ["git", "python3"]
        self.cfg["cli_inventory_dirs"] = []
        self.save_config()
        for scope in ("personal", "work"):
            dest = self.home / "knowledge" / scope
            dest.mkdir(parents=True)
            self.cmd("git", "init", "-q", str(dest))
            self.write(dest / "AGENTS.md", "# Example knowledge\n")
        self.write(self.home / ".agents/skills/sample/SKILL.md",
                   "---\nname: sample\ndescription: Synthetic test\n---\nInstructions.\n")

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def save_config(self):
        self.write(self.repo / "local/config.json", json.dumps(self.cfg))

    def cmd(self, *argv, expected=0):
        result = subprocess.run(argv, cwd=self.repo, env=self.env,
                                capture_output=True, text=True)
        if expected is not None:
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def script(self, script, *args, expected=0):
        return self.cmd("/bin/bash", str(self.repo / "scripts" / script),
                        *args, expected=expected)

    def state(self):
        output = {}
        for path in self.base.rglob("*"):
            if ".git" in path.parts:
                continue
            if path.is_symlink():
                output[str(path)] = ("link", os.readlink(path))
            elif path.is_file():
                output[str(path)] = ("file", hashlib.sha256(path.read_bytes()).hexdigest())
            else:
                output[str(path)] = ("dir",)
        return output

    def test_index_bytes_and_untracked(self):
        path = self.repo / "sample.md"
        self.write(path, "RESTRICTED_EXAMPLE\n")
        self.cmd("git", "add", "sample.md")
        self.write(path, "clean\n")
        report = json.loads(self.script("leak-guard.sh", expected=1).stdout)
        self.assertEqual(report["findings"][0]["origin"], "index")
        self.cmd("git", "add", "sample.md")
        self.write(self.repo / "untracked\nname.md", "RESTRICTED_EXAMPLE\n")
        self.script("leak-guard.sh", "--candidates", expected=1)

    def test_large_binary_filename_and_symlink(self):
        path = self.repo / "large.md"
        self.write(path, "a" * 1048576 + "RESTRICTED_EXAMPLE")
        self.script("leak-guard.sh", str(path), expected=1)
        path.write_bytes(b"\xff\x00opaque")
        self.script("leak-guard.sh", str(path), expected=1)
        path.unlink()
        self.write(self.repo / "RESTRICTED_EXAMPLE.md", "clean")
        self.script("leak-guard.sh", "--candidates", expected=1)
        (self.repo / "RESTRICTED_EXAMPLE.md").unlink()
        path.symlink_to("/missing")
        self.cmd("git", "add", "large.md")
        self.script("leak-guard.sh", "--staged", expected=1)

    def test_missing_empty_invalid_policy(self):
        policy = self.repo / "local/leak-patterns.txt"
        policy.unlink()
        self.script("leak-guard.sh", expected=2)
        for text in ("# no rules\n", "[\n"):
            self.write(policy, text)
            self.script("leak-guard.sh", expected=2)

    def test_forced_private_file(self):
        self.write(self.repo / "local/innocent.txt", "clean")
        self.cmd("git", "add", "-f", "local/innocent.txt")
        self.script("leak-guard.sh", expected=1)

    def test_pointer_idempotence_privacy_and_corrupt_markers(self):
        project = self.base / "project"
        project.mkdir()
        self.write(project / "AGENTS.md", "user instructions\n")
        self.script("install-pointers.sh", "--project", str(project))
        text = (project / "AGENTS.md").read_text()
        self.assertIn("${HOME}/.config/agent-workspace/knowledge.md", text)
        self.assertNotIn(str(self.home), text)
        self.assertTrue(text.startswith("user instructions\n"))
        first = self.state()
        self.script("install-pointers.sh", "--project", str(project))
        self.assertEqual(first, self.state())
        registry = (self.home / ".config/agent-workspace/knowledge.md").read_text()
        self.assertIn("knowledge/personal/AGENTS.md", registry)
        self.assertIn("knowledge/work/AGENTS.md", registry)
        self.write(project / "AGENTS.md", "user\n# >>> agent-workspace managed pointer >>>\n")
        broken = self.state()
        self.script("install-pointers.sh", "--project", str(project), expected=2)
        self.assertEqual(broken, self.state())

    def test_symlink_source_and_conflict_preservation(self):
        root = self.home / ".agents/skills"
        actual = self.base / "real"
        shutil.move(root / "sample", actual)
        (root / "sample").symlink_to(actual)
        self.script("link-skills.sh", "--agent", "codex")
        dest = self.home / "custom-codex/skills/sample"
        self.assertEqual(dest.resolve(), actual.resolve())
        dest.unlink()
        dest.mkdir()
        self.write(dest / "SKILL.md", "user owned")
        self.script("link-skills.sh", "--agent", "codex", expected=1)
        self.assertEqual((dest / "SKILL.md").read_text(), "user owned")

    def test_snapshot_restores_unregistered_skill_and_preserves_lock(self):
        lock = self.home / ".agents/.skill-lock.json"
        self.write(lock, '{"version":3,"skills":{}}')
        self.script("inventory.sh")
        shutil.rmtree(self.home / ".agents/skills/sample")
        self.script("restore-skills.sh")
        self.assertIn("Instructions.", (self.home / ".agents/skills/sample/SKILL.md").read_text())
        self.assertEqual(lock.read_text(), '{"version":3,"skills":{}}')
        self.write(self.home / ".agents/skills/sample/SKILL.md", "changed")
        self.script("restore-skills.sh", expected=2)
        self.assertEqual((self.home / ".agents/skills/sample/SKILL.md").read_text(), "changed")

    def test_snapshot_tamper_and_dangling_link_block(self):
        self.script("inventory.sh")
        manifest = json.loads((self.repo / "local/manifests/assets.json").read_text())
        source = self.repo / "local" / manifest["entries"][0]["snapshot"]
        self.write(source / "SKILL.md", "tampered")
        shutil.rmtree(self.home / ".agents/skills/sample")
        self.script("restore-skills.sh", expected=2)
        self.assertFalse((self.home / ".agents/skills/sample").exists())
        (self.home / ".agents/skills/dangling").symlink_to("/missing")
        self.script("inventory.sh", expected=1)
        self.script("restore-skills.sh", expected=2)

    def test_restore_client_aliases_and_distinct_project_assets(self):
        client = self.home / ".trae-cn/skills"
        client.mkdir(parents=True)
        (client / "sample").symlink_to(self.home / ".agents/skills/sample")
        project = self.home / "project-skills"
        self.write(project / "sample/SKILL.md", "Different project variant")
        self.write(project / "catalog/manifest.json", '{"items":[]}')
        self.cfg["inventory_roots"] += [
            {"id": "client", "path": "${HOME}/.trae-cn/skills"},
            {"id": "project", "path": "${HOME}/project-skills",
             "metadata_entries": ["catalog"]}
        ]
        self.save_config()
        self.script("inventory.sh")
        for root in (client, project, self.home / ".agents/skills"):
            shutil.rmtree(root)
        self.script("restore-skills.sh")
        self.assertTrue((client / "sample").is_symlink())
        self.assertIn("Instructions.", (client / "sample/SKILL.md").read_text())
        self.assertEqual((project / "sample/SKILL.md").read_text(), "Different project variant")
        self.assertEqual((project / "catalog/manifest.json").read_text(), '{"items":[]}')

    def test_bootstrap_dry_run_has_no_writes(self):
        self.script("inventory.sh")
        before = self.state()
        self.script("bootstrap.sh", "--skip-cli", "--dry-run")
        self.assertEqual(before, self.state())
        self.script("install-pointers.sh", "--dry-run")
        self.assertEqual(before, self.state())

    def test_hook_preserves_prior_and_blocks_index(self):
        hook = self.repo / ".git/hooks/pre-commit"
        self.write(hook, "#!/bin/sh\nexit 19\n")
        hook.chmod(0o755)
        self.script("install-git-hooks.sh")
        self.cmd(str(hook), expected=19)
        before = hook.read_text()
        self.script("install-git-hooks.sh")
        self.assertEqual(before, hook.read_text())
        self.write(self.repo / "data.md", "RESTRICTED_EXAMPLE")
        self.cmd("git", "add", "data.md")
        self.cmd(str(hook), expected=1)

    def test_unknown_hooks_path_is_not_silently_ignored(self):
        external = self.base / "external-hooks"
        self.write(external / "pre-commit", "#!/bin/sh\nexit 0\n")
        self.cmd("git", "config", "core.hooksPath", str(external))
        before = self.state()
        self.script("install-git-hooks.sh", expected=2)
        self.assertEqual(before, self.state())

    def test_clean_home_restore_and_json_verification(self):
        self.script("inventory.sh")
        shutil.rmtree(self.home / ".agents/skills")
        before = self.state()
        self.script("bootstrap.sh", "--skip-cli", "--dry-run")
        self.assertEqual(before, self.state())
        self.script("bootstrap.sh", "--skip-cli")
        report = json.loads(self.script("verify-setup.sh", "--json").stdout)
        self.assertTrue(report["ok"])
        self.assertFalse(report["clients"]["workbuddy"]["runtime_verified"])
        self.write(self.home / "knowledge/personal/AGENTS.md", "")
        report = json.loads(self.script("verify-setup.sh", "--json", expected=1).stdout)
        self.assertTrue(any("missing/empty" in x for x in report["issues"]))

    def test_bootstrap_failed_install_is_nonzero_and_logged(self):
        self.script("inventory.sh")
        self.write(self.repo / "local/manifests/Brewfile", 'brew "node"\n')
        self.write(self.repo / "local/manifests/npm-global.txt", "example-cli@1.0.0\n")
        binpath = self.base / "bin"
        self.write(binpath / "brew", "#!/bin/sh\necho synthetic failure >&2\nexit 23\n")
        (binpath / "brew").chmod(0o755)
        self.env["PATH"] = str(binpath) + os.pathsep + self.env["PATH"]
        self.script("bootstrap.sh", expected=2)
        self.assertIn("synthetic failure", (self.repo / "local/logs/brew.log").read_text())

    def test_personal_computer_without_work_repository_or_asset_manifests(self):
        self.cfg = json.loads((SOURCE / "templates/clients.personal.example.json").read_text())
        self.save_config()
        shutil.rmtree(self.home / "knowledge/work")
        shutil.rmtree(self.home / ".agents")
        before = self.state()
        self.script("bootstrap.sh", "--knowledge-only", "--dry-run")
        self.assertEqual(before, self.state())
        self.script("bootstrap.sh", "--knowledge-only")
        report = json.loads(self.script("verify-setup.sh", "--knowledge-only", "--json").stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["scope"], "knowledge-only")
        self.assertEqual(report["knowledge_mode"], "personal")
        self.assertEqual(report["clis"], {})
        self.assertTrue(all(not x["skills_checked"] for x in report["clients"].values()))
        self.assertFalse((self.home / "knowledge/work").exists())
        self.assertFalse((self.home / ".agents").exists())
        self.assertFalse((self.repo / "local/manifests").exists())
        registry = (self.home / ".config/agent-workspace/knowledge.md").read_text()
        self.assertIn("个人模式，只启用个人知识库", registry)
        self.assertNotIn("/knowledge/work", registry)
        self.assertIn(str(self.home / "knowledge/personal/AGENTS.md"), registry)
        # The narrower result must not imply that a full asset restore was verified.
        full = json.loads(self.script("verify-setup.sh", "--json", expected=1).stdout)
        self.assertEqual(full["scope"], "full")
        self.assertIn("asset inventory absent", full["issues"])

    def test_default_dual_mode_still_requires_both_repositories(self):
        self.cfg.pop("knowledge_mode", None)
        self.save_config()
        shutil.rmtree(self.home / "knowledge/work")
        self.script("bootstrap.sh", "--knowledge-only", expected=2)
        self.assertFalse((self.home / ".config/agent-workspace/knowledge.md").exists())
        self.cfg["knowledge"] = self.cfg["knowledge"][:1]
        self.save_config()
        self.script("install-pointers.sh", expected=2)

    def test_personal_mode_rejects_work_entry_and_keeps_guard_required(self):
        self.cfg["knowledge_mode"] = "personal"
        self.save_config()
        self.script("install-pointers.sh", expected=2)
        self.cfg["knowledge"] = self.cfg["knowledge"][:1]
        self.save_config()
        self.write(self.repo / "local/leak-patterns.txt", "# no rules\n")
        self.script("bootstrap.sh", "--knowledge-only", expected=2)
        self.assertFalse((self.home / ".config/agent-workspace/knowledge.md").exists())

    def doubao_workspace(self, profile="Default"):
        root = self.home / "Library/Application Support/Doubao" / profile / ".doubao/agent_mode/workspace"
        (root / ".user_skills").mkdir(parents=True)
        (root / ".skills").mkdir()
        return root

    def test_doubao_setup_copies_resources_preserves_rules_and_detects_drift(self):
        workspace = self.doubao_workspace()
        project = self.home / "project with spaces"
        self.write(project / "AGENTS.md", "Existing user rules.\n")
        self.write(self.home / ".agents/skills/sample/references/detail.md", "Synthetic reference\n")
        native = workspace / ".skills/native/SKILL.md"
        self.write(native, "Native skill instructions")
        self.write(self.home / ".agents/skills/native/SKILL.md", "Shared variant must not replace native")
        before = self.state()
        self.script("bootstrap.sh", "--agent", "doubao", "--project", str(project), "--dry-run")
        self.assertEqual(before, self.state())
        self.script("bootstrap.sh", "--agent", "doubao", "--project", str(project))
        saved = json.loads((self.repo / "local/config.json").read_text())
        self.assertTrue(saved["clients"]["doubao"]["enabled"])
        self.assertFalse(saved["clients"]["doubao"]["runtime_verified"])
        self.assertEqual(saved["clients"]["doubao"]["skill_mode"], "copy")
        dest = workspace / ".user_skills/sample"
        self.assertFalse(dest.is_symlink())
        self.assertEqual((dest / "references/detail.md").read_text(), "Synthetic reference\n")
        self.assertTrue((project / "AGENTS.md").read_text().startswith("Existing user rules.\n"))
        self.assertNotIn(str(self.home), (project / "AGENTS.md").read_text())
        self.assertFalse((workspace / ".user_skills/native").exists())
        self.assertEqual(native.read_text(), "Native skill instructions")
        before = self.state()
        self.script("bootstrap.sh", "--agent", "doubao")
        self.assertEqual(before, self.state())
        self.script("inventory.sh")
        self.script("bootstrap.sh", "--skip-cli")
        report = json.loads(self.script("verify-setup.sh", "--json", "--agent", "doubao").stdout)
        self.assertEqual(list(report["clients"]), ["doubao"])
        adapter = report["clients"]["doubao"]
        self.assertEqual(adapter["native_skills"], ["native"])
        self.assertTrue(adapter["pointer_ok"])
        self.assertEqual(adapter["pointer_scope"], "project")
        self.assertEqual(adapter["missing_or_conflicting"], [])
        self.write(dest / "references/detail.md", "User edit")
        before = self.state()
        self.script("link-skills.sh", "--agent", "doubao", expected=1)
        self.assertEqual(before, self.state())
        report = json.loads(self.script("verify-setup.sh", "--json", "--agent", "doubao", expected=1).stdout)
        self.assertEqual(report["clients"]["doubao"]["missing_or_conflicting"], ["sample"])

    def test_doubao_preflight_preserves_conflicts_config_and_other_clients(self):
        workspace = self.doubao_workspace()
        project = self.home / "project"
        project.mkdir()
        self.write(workspace / ".user_skills/sample/SKILL.md", "User skill")
        before = self.state()
        self.script("bootstrap.sh", "--agent", "doubao", "--project", str(project), expected=1)
        self.assertEqual(before, self.state())
        shutil.rmtree(workspace / ".user_skills/sample")
        self.write(project / "AGENTS.md", "# >>> agent-workspace managed pointer >>>\nbroken")
        before = self.state()
        self.script("bootstrap.sh", "--agent", "doubao", "--project", str(project), expected=2)
        self.assertEqual(before, self.state())

    def test_doubao_requires_existing_unambiguous_workspace(self):
        project = self.home / "project"
        project.mkdir()
        before = self.state()
        self.script("bootstrap.sh", "--agent", "doubao", "--project", str(project), expected=2)
        self.assertEqual(before, self.state())
        root = self.doubao_workspace()
        other = self.doubao_workspace("Profile 1")
        before = self.state()
        self.script("bootstrap.sh", "--agent", "doubao", "--project", str(project), expected=2)
        self.assertEqual(before, self.state())
        self.script("bootstrap.sh", "--agent", "doubao", "--workspace", str(other), "--project", str(project))
        self.assertFalse((root / ".user_skills/sample").exists())
        self.assertTrue((other / ".user_skills/sample/SKILL.md").is_file())

    def test_doubao_personal_knowledge_only_registers_projects_without_skills(self):
        self.cfg["knowledge_mode"] = "personal"
        self.cfg["knowledge"] = self.cfg["knowledge"][:1]
        self.save_config()
        shutil.rmtree(self.home / "knowledge/work")
        shutil.rmtree(self.home / ".agents")
        root = self.doubao_workspace()
        for name in ("first project", "second project"):
            project = self.home / name
            project.mkdir()
            self.script("bootstrap.sh", "--agent", "doubao", "--project", str(project), "--knowledge-only")
        saved = json.loads((self.repo / "local/config.json").read_text())
        self.assertEqual(len(saved["clients"]["doubao"]["projects"]), 2)
        self.assertEqual(list((root / ".user_skills").iterdir()), [])
        self.script("bootstrap.sh", "--knowledge-only")
        self.assertFalse((self.home / "knowledge/work").exists())
        report = json.loads(self.script("verify-setup.sh", "--knowledge-only", "--agent", "doubao", "--json").stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["clients"]["doubao"]["pointer_files"]), 2)
        self.assertFalse(report["clients"]["doubao"]["skills_checked"])

    def test_doubao_bootstrap_requires_registered_project(self):
        root = self.doubao_workspace()
        self.cfg["clients"]["doubao"]["enabled"] = True
        self.save_config()
        self.script("inventory.sh")
        before = self.state()
        self.script("bootstrap.sh", "--skip-cli", expected=2)
        self.assertEqual(before, self.state())
        self.assertEqual(list((root / ".user_skills").iterdir()), [])

    def test_doubao_unbound_keeps_skills_without_creating_project_rules(self):
        root = self.doubao_workspace()
        self.cfg["clients"]["doubao"].update(
            enabled=True, pointer_scope="none", projects=[], pointer_files=[])
        self.save_config()
        self.script("link-skills.sh", "--agent", "doubao")
        self.assertTrue((root / ".user_skills/sample/SKILL.md").is_file())
        self.script("install-pointers.sh", "--agent", "doubao")
        self.assertFalse((root / "AGENTS.md").exists())
        self.assertFalse((self.repo / "AGENTS.md").exists())
        report = json.loads(self.script("verify-setup.sh", "--agent", "doubao",
                                       "--knowledge-only", "--json", expected=1).stdout)
        self.assertIsNone(report["clients"]["doubao"]["pointer_ok"])
        self.assertEqual(report["clients"]["doubao"]["pointer_files"], [])
        self.assertIn("doubao: knowledge pointer not configured; skills remain enabled",
                      report["issues"])

    def test_doubao_requires_user_choice_and_never_defaults_to_current_directory(self):
        root = self.doubao_workspace()
        before = self.state()
        for options in ([], ["--dry-run"], ["--knowledge-only"]):
            result = self.script("bootstrap.sh", "--agent", "doubao", *options, expected=2)
            self.assertIn("Specify your chosen folder with --project DIR", result.stderr)
            self.assertEqual(before, self.state())
        chosen = self.home / "my chosen working folder"
        chosen.mkdir()
        self.script("bootstrap.sh", "--agent", "doubao", "--project", str(chosen), "--knowledge-only")
        saved = json.loads((self.repo / "local/config.json").read_text())
        self.assertEqual(saved["clients"]["doubao"]["projects"],
                         ["${HOME}/my chosen working folder"])
        self.assertTrue((chosen / "AGENTS.md").is_file())
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertFalse((root / "AGENTS.md").exists())

    def test_bootstrap_selected_client_does_not_touch_others_or_install_dependencies(self):
        # Selected setup must work without snapshots, package manifests or hook delegation.
        existing = self.home / ".workbuddy-ai/rules/agent-workspace.md"
        self.write(existing, "Unrelated client rules")
        external = self.base / "external-hooks"
        self.write(external / "pre-commit", "#!/bin/sh\nexit 19\n")
        self.cmd("git", "config", "core.hooksPath", str(external))
        self.cfg["clients"]["trae"]["enabled"] = False
        self.cfg["legacy_pointer_files"] = [str(existing)]
        self.save_config()
        previous_config = json.loads((self.repo / "local/config.json").read_text())
        before = self.state()
        self.script("bootstrap.sh", "--agent", "trae", "--dry-run")
        self.assertEqual(before, self.state())
        output = self.script("bootstrap.sh", "--agent", "trae").stdout
        self.assertIn('"scope": "client-setup"', output)
        saved = json.loads((self.repo / "local/config.json").read_text())
        self.assertTrue(saved["clients"]["trae"]["enabled"])
        for name in ("codex", "workbuddy", "doubao"):
            self.assertEqual(saved["clients"][name], previous_config["clients"][name])
        self.assertTrue((self.home / ".trae-cn/skills/sample").is_symlink())
        self.assertTrue((self.home / ".trae-cn/user_rules/agent-workspace.md").is_file())
        self.assertFalse((self.home / "custom-codex").exists())
        self.assertFalse((self.home / ".workbuddy-ai/skills").exists())
        self.assertEqual(existing.read_text(), "Unrelated client rules")
        self.assertEqual((external / "pre-commit").read_text(), "#!/bin/sh\nexit 19\n")
        self.assertFalse((self.repo / ".git/hooks/pre-commit").exists())
        self.assertFalse((self.repo / "local/manifests").exists())
        self.assertFalse((self.repo / "local/logs").exists())
        before = self.state()
        self.script("bootstrap.sh", "--agent", "trae")
        self.assertEqual(before, self.state())

    def test_bootstrap_multiple_clients_knowledge_only_without_skill_source(self):
        shutil.rmtree(self.home / ".agents")
        self.script("bootstrap.sh", "--agent", "codex", "--agent", "trae", "--knowledge-only")
        self.assertTrue((self.home / "custom-codex/AGENTS.md").is_file())
        self.assertTrue((self.home / ".trae-cn/user_rules/agent-workspace.md").is_file())
        self.assertFalse((self.home / ".workbuddy-ai").exists())
        self.assertFalse((self.home / ".agents").exists())
        self.assertFalse((self.home / "custom-codex/skills").exists())
        self.assertFalse((self.repo / ".git/hooks/pre-commit").exists())

    def test_bootstrap_rejects_ambiguous_or_unsupported_client_arguments_before_writing(self):
        project = self.home / "chosen"
        project.mkdir()
        before = self.state()
        cases = [
            ["--agent", "unknown"],
            ["--project", str(project)],
            ["--workspace", str(project)],
            ["--agent", "doubao", "--agent", "trae", "--project", str(project)],
            ["--agent", "trae", "--project", str(project)],
            ["--agent", "codex", "--workspace", str(project)],
            ["--agent", "trae", "--all"],
            ["--agent", "trae", "--skip-cli"],
            ["--agent", "trae", "--skip-skills"],
        ]
        for options in cases:
            with self.subTest(options=options):
                self.script("bootstrap.sh", *options, expected=2)
                self.assertEqual(before, self.state())

    def test_bootstrap_selected_global_clients_preserve_conflicts_before_any_writes(self):
        self.write(self.home / ".trae-cn/skills/sample/SKILL.md", "Different user skill")
        before = self.state()
        self.script("bootstrap.sh", "--agent", "codex", "--agent", "trae", expected=1)
        self.assertEqual(before, self.state())


if __name__ == "__main__":
    unittest.main()
