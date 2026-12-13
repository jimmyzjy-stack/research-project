"""Create a detached checkpoint or restore it with the exact pinned runtime.

No code is executed from a transferred run. Bootstrap this tool from a
separately verified tools ZIP. Keep the receipt hash outside the backup.
"""
import argparse
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

import vault
from policy import Invalid, digest, parse, require, schema

FORMAT = "irh-transfer/1"
RUNTIME = ("RUNNER.md", "harness.py", "policy.py", "vault.py")
DISTRIBUTION = (*RUNTIME, "README.md", "isolation.py", "synthetic.py",
                "test_p0.py", "transfer.py")


def tool_bytes():
    # Never archive the working directory, hidden files or raw run data.
    files = {}
    for name in sorted(DISTRIBUTION):
        path = vault.HERE / name
        require(not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1,
                "missing or linked tool")
        files[name] = path.read_bytes()
    return files


def tools_archive():
    """Archive only named implementation files, with fixed timestamps."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in tool_bytes().items():
            info = zipfile.ZipInfo("scripts/p0/" + name)
            info.create_system = 3
            z.writestr(info, data)
    return buf.getvalue()


def runtime_hashes():
    files = tool_bytes()
    return {name: vault.sha(files[name]) for name in RUNTIME}


def check_plan(root, pin):
    events = vault.load(root, pin)
    data = events[0]["data"]
    require(data["code"] == runtime_hashes(), "frozen runtime mismatch; use original tools")
    return data["spec"]["base_commit"]


def receipt_fields(root, pin, private):
    info = vault.verify(root, pin, private)
    base = check_plan(root, pin)
    return {"format": FORMAT, "pin": pin, "first_pin": info["first_pin"],
            "run_id": info["run_id"], "base_commit": base, "events": info["events"],
            "state_sha256": vault.sha(vault.canonical(info["state"])),
            "status": info["status"], "runtime": runtime_hashes()}


def checkpoint(root, pin, output, private=None):
    """Publish all three files only after an independent temporary restore."""
    output = vault.outside(output)
    require(not output.exists() and not output.is_relative_to(vault.outside(root)),
            "checkpoint requires a new directory separate from the vault")
    fields = receipt_fields(root, pin, private)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "snapshot"
        stage.mkdir(mode=0o700)
        tools = tools_archive()
        tools_hash = vault.sha(tools)
        vault.create(stage / "tools.zip", tools)
        archive = stage / "history.zip"
        outcome = vault.backup(root, pin, archive, private)
        receipt = {**fields, "tools_sha256": tools_hash, "history_sha256": outcome["zip_sha256"]}
        raw = vault.canonical(receipt)
        vault.create(stage / "receipt.json", raw)
        anchor = vault.sha(raw)
        recover(archive, stage / "receipt.json", anchor, Path(tmp) / "check", private)
        stage.rename(output)
    return {"receipt_sha256": anchor, "tools_sha256": tools_hash, "status": fields["status"],
            "events": fields["events"], "private_objects_included": False}


def recover(archive, receipt, anchor, target, private=None):
    """Verify external trust anchor, bytes, rule version and replay before installing."""
    digest(anchor)
    raw = vault.read(receipt)
    require(vault.sha(raw) == anchor, "wrong external receipt hash")
    expected = parse(raw)
    schema(expected, ("format", "pin", "first_pin", "run_id", "base_commit", "events",
                      "state_sha256", "status", "runtime", "tools_sha256", "history_sha256"),
           "receipt")
    require(expected["format"] == FORMAT, "unknown receipt format")
    require(expected["runtime"] == runtime_hashes(), "wrong runtime; use pinned tools")
    require(expected["tools_sha256"] == vault.sha(tools_archive()), "wrong tools snapshot")
    payload = vault.read(archive, vault.ARCHIVE_LIMIT)
    require(vault.sha(payload) == expected["history_sha256"], "wrong history ZIP")
    target = vault.outside(target)
    require(not target.exists(), "restore requires a new directory")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        # Restore the exact verified bytes, even if the source changes mid-check.
        copy = Path(tmp) / "verified.zip"
        vault.create(copy, payload)
        stage = Path(tmp) / "state"
        result = vault.restore(copy, expected["pin"], stage, private)
        recovered = receipt_fields(stage, expected["pin"], private)
        for key, value in recovered.items():
            require(value == expected[key], "receipt mismatch: " + key)
        stage.rename(target)
    return result


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    save = commands.add_parser("checkpoint")
    save.add_argument("run", type=Path)
    save.add_argument("--pin", required=True)
    load = commands.add_parser("recover")
    load.add_argument("archive", type=Path)
    load.add_argument("--receipt", required=True, type=Path)
    load.add_argument("--anchor", required=True)
    for command in (save, load):
        command.add_argument("--output", type=Path, required=True)
        command.add_argument("--private", type=Path)
    args = parser.parse_args()
    try:
        if args.cmd == "checkpoint":
            result = checkpoint(args.run, args.pin, args.output, args.private)
        else:
            result = recover(args.archive, args.receipt, args.anchor, args.output, args.private)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 2 if result["status"] == "invalid" else 0
    except (Invalid, ValueError, OSError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile) as exc:
        print("BLOCKED:", str(exc) if isinstance(exc, Invalid) else type(exc).__name__,
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
