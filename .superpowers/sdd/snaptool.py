"""Working-tree snapshots instead of commits (the owner commits manually).

python snaptool.py snap WORKSPACE NAME            copy tracked + untracked non-ignored files
python snaptool.py diff WORKSPACE BASE HEAD OUT [PATH ...]   unified diff (-U10) of two snapshots, with a stat,
                                                  limited to the given repo-relative paths when any are named
"""
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def snap(workspace: Path, name: str) -> None:
    files = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "-z"],
        cwd=REPO, capture_output=True, check=True,
    ).stdout.decode("utf-8").split("\0")
    dest = workspace / "snaps" / name
    if dest.exists():
        shutil.rmtree(dest)
    for rel in filter(None, files):
        if rel.startswith(".superpowers/"):
            continue
        src = REPO / rel
        if src.is_file():
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
    print(dest)


def diff(workspace: Path, base: str, head: str, out: Path, paths: list[str]) -> None:
    snaps = workspace / "snaps"
    pairs = [(base, head)] if not paths else [
        (f"{base}/{p}" if (snaps / base / p).exists() else "/dev/null",
         f"{head}/{p}" if (snaps / head / p).exists() else "/dev/null")
        for p in paths
    ]

    def run(*extra: str) -> str:
        return "".join(
            subprocess.run(
                ["git", "-c", "core.quotepath=false", "diff", "--no-index", *extra, a, b],
                cwd=snaps, capture_output=True,
            ).stdout.decode("utf-8", "replace")
            for a, b in pairs
        )

    stat, body = run("--stat=200"), run("-U10")
    for old, new in ((f"a/{base}/", "a/"), (f"b/{head}/", "b/"), (f"{base}/", ""), (f"{head}/", "")):
        body = body.replace(old, new)
    stat = stat.replace(f"{{{base} => {head}}}/", "").replace(f"{base}/", "").replace(f"{head}/", "")
    header = f"# Review package: snapshot {base}..{head}\n\n## Stat\n"
    out.write_text(header + stat + "\n## Diff\n" + body, encoding="utf-8")
    print(out)


if __name__ == "__main__":
    cmd, ws = sys.argv[1], Path(sys.argv[2])
    if cmd == "snap":
        snap(ws, sys.argv[3])
    elif cmd == "diff":
        diff(ws, sys.argv[3], sys.argv[4], Path(sys.argv[5]), sys.argv[6:])
    else:
        raise SystemExit(__doc__)
