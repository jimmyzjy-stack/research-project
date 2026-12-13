#!/usr/bin/env python3
"""Local, offline custodian CLI. No commit, push, model or trading client."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

from policy import Invalid, parse, require
import vault

BASE = "098a1ad2688ce11a08f5c3719eba3c5aaef33736"
TOOLS = ("harness.py", "policy.py", "vault.py", "isolation.py", "RUNNER.md",
         "README.md", "synthetic.py", "test_p0.py", "transfer.py")


def git_guard(repo, base=BASE):
    """Path boundary only. This does not approve the contents for publication."""
    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", "-C", str(repo), *args])
    changed = set()
    for args in [("diff", "--no-renames", "--name-only", "-z", base),
                 ("diff", "--cached", "--no-renames", "--name-only", "-z", base),
                 ("ls-files", "-z", "--others")]:
        changed.update(map(os.fsdecode, filter(None, git(*args).split(b"\0"))))
    allow = {"scripts/p0/" + p for p in TOOLS}
    require(not changed - allow, "unexpected repository changes; inspect privately, do not publish")
    hashes = {}
    for name in sorted(allow):
        path = repo / name
        require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1,
                "missing or linked tool")
        hashes[name] = vault.sha(path.read_bytes())
    return {"path_guard": "expected_paths_only", "publish_authorized": False,
            "sha256": hashes}


def dispatch(a):
    if a.cmd == "git-guard":
        return git_guard(vault.HERE.parents[1])
    if a.cmd == "prepare":
        return vault.prepare(a.run, parse(vault.read(a.spec)), a.sources, a.private)
    if a.cmd == "restore":
        return vault.restore(a.archive, a.pin, a.run, a.private)
    if a.cmd == "packet":
        return vault.export_packet(a.run, a.pin, a.output)
    if a.cmd == "verify":
        return vault.verify(a.run, a.pin, a.private)
    if a.cmd == "backup":
        return vault.backup(a.run, a.pin, a.output, a.private)
    if a.cmd == "review":
        return vault.append(a.run, a.pin, "review", custodian_ref=a.custodian_ref)
    if a.cmd == "invalidate":
        return vault.append(a.run, a.pin, "invalidate", reason=a.reason)
    if a.cmd == "extract":
        history = vault.load(a.run, a.pin)
        require(history[-1]["kind"] == "review", "review not open")
        path = vault.outside(a.output)
        require(not path.is_relative_to(vault.outside(a.run)), "separate directory required")
        path.mkdir(mode=0o700)
        vault.create(path / "rubric.txt", history[0]["data"]["spec"]["rubric"].encode())
        for e in history:
            if e["kind"] in ("first", "revision"):
                vault.create(path / f"{e['index']:04}.json", vault.original(e["data"]["raw"]))
        return {"custodian_export_only": True}
    data = {"raw": vault.snapshot(vault.read(a.submission))}
    if a.cmd == "revision":
        data["feedback"] = vault.read(a.feedback).decode("utf-8")
    return vault.append(a.run, a.pin, a.cmd, **data)


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)
    sub.add_parser("git-guard")
    for cmd in ("prepare", "packet", "first", "review", "extract", "revision", "invalidate",
                "verify", "backup", "restore"):
        c = sub.add_parser(cmd)
        c.add_argument("run", type=Path)
        if cmd == "prepare":
            c.add_argument("--spec", type=Path, required=True)
            c.add_argument("--sources", type=Path, required=True)
        else:
            c.add_argument("--pin", required=True, help="latest separately kept SHA-256 receipt")
        if cmd in ("prepare", "verify", "backup", "restore"):
            c.add_argument("--private", type=Path)
        if cmd in ("packet", "backup", "extract"):
            c.add_argument("--output", type=Path, required=True)
        if cmd in ("first", "revision"):
            c.add_argument("--submission", type=Path, required=True)
        if cmd == "revision":
            c.add_argument("--feedback", type=Path, required=True)
        if cmd == "review":
            c.add_argument("--custodian-ref", required=True)
        if cmd == "invalidate":
            c.add_argument("--reason", required=True)
        if cmd == "restore":
            c.add_argument("--archive", type=Path, required=True)
    try:
        result = dispatch(cli.parse_args())
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if result.get("status") == "invalid" else 0
    except (Invalid, OSError, LookupError, ValueError, TypeError, RuntimeError,
            subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print("BLOCKED:", str(exc) if isinstance(exc, Invalid) else type(exc).__name__,
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
