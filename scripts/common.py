"""Shared local configuration and non-destructive filesystem operations."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "local"
START = "# >>> agent-workspace managed pointer >>>"
END = "# <<< agent-workspace managed pointer <<<"


def run(argv, cwd=None, check=True):
    result = subprocess.run([str(x) for x in argv], cwd=cwd, capture_output=True)
    if check and result.returncode:
        raise RuntimeError(f"{argv[0]} failed ({result.returncode}): "
                           + result.stderr.decode(errors="replace")[:2000])
    return result


def git(repo, *args):
    return run(["git", "-C", repo, *args]).stdout


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def config():
    cfg = read_json(LOCAL / "config.json")
    if cfg.get("version") != 1:
        raise ValueError("local/config.json: unsupported version")
    if not cfg.get("clients") or not cfg.get("knowledge"):
        raise ValueError("clients and knowledge must be nonempty")
    mode = cfg.get("knowledge_mode", "dual")
    scopes = [x["scope"] for x in cfg["knowledge"]]
    if mode not in ("dual", "personal"):
        raise ValueError("knowledge_mode must be dual or personal")
    expected = {"personal", "work"} if mode == "dual" else {"personal"}
    if set(scopes) != expected or len(scopes) != len(expected):
        raise ValueError("dual mode requires one personal and one work repository; "
                         "personal mode requires only one personal repository")
    if any(not x.get("path") or not x.get("label") for x in cfg["knowledge"]):
        raise ValueError("Each knowledge repository needs a path and label")
    return cfg


def expand(value):
    variables = dict(os.environ)
    variables.setdefault("CODEX_HOME", str(Path.home() / ".codex"))
    variables["WORKSPACE_ROOT"] = str(ROOT)
    def replace(match):
        key = match.group(1)
        if key not in variables:
            raise ValueError(f"Undefined path variable: {key}")
        return variables[key]
    value = re.sub(r"\$\{([A-Z_][A-Z_0-9]*)\}", replace, value)
    path = Path(os.path.expanduser(value))
    return path if path.is_absolute() else ROOT / path


def portable(path):
    value = str(path)
    home = str(Path.home())
    if value.startswith(home + "/"):
        return "${HOME}" + value[len(home):]
    # macOS may spell one home via /var and the other via /private/var.
    resolved_home = str(Path.home().resolve())
    if value.startswith(resolved_home + "/"):
        return "${HOME}" + value[len(resolved_home):]
    return value


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as source:
        for data in iter(lambda: source.read(1024 * 1024), b""):
            h.update(data)
    return h.hexdigest()


def atomic_write(path, data, mode=None):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"Refusing to replace symlink: {path}")
    if isinstance(data, str):
        data = data.encode("utf-8")
    if path.exists() and path.read_bytes() == data:
        return
    old_mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".agent-workspace-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
        os.chmod(temp, old_mode if mode is None else mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def write_json(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def marked(text, block):
    """Preserve all bytes outside one well-formed managed block."""
    begins = list(re.finditer(r"(?m)^" + re.escape(START) + r"\r?$", text))
    ends = list(re.finditer(r"(?m)^" + re.escape(END) + r"\r?$", text))
    if not begins and not ends:
        return text + ("" if not text or text.endswith("\n\n") else "\n") + block
    if len(begins) != 1 or len(ends) != 1 or begins[0].start() >= ends[0].start():
        raise ValueError("Malformed or duplicate managed pointer markers")
    stop = ends[0].end()
    if text[stop:stop + 1] == "\n":
        stop += 1
    return text[:begins[0].start()] + block + text[stop:]


def update_pointer(path, block, dry_run=False):
    path = Path(path)
    text = path.read_bytes().decode("utf-8") if path.exists() else ""
    updated = marked(text, block)
    if not dry_run:
        atomic_write(path, updated)
    return updated != text
