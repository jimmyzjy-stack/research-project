"""Custodian-side run archive. Detached pins must be kept separately."""
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from policy import (MODES, Invalid, baseline, check_report, day, decision_state,
                    digest, parse, require, review_status, schema, strings, text, words)

HERE = Path(__file__).resolve().parent
LIMIT = 8 * 1024 * 1024
MAX_EVENTS = 100
ARCHIVE_LIMIT = 64 * 1024 * 1024
VERSION = "irh-p0/1"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def outside(path):
    path = Path(os.path.abspath(path))
    require(path.resolve() == path, "symlink path rejected")
    for parent in (path, *path.parents):
        # /workspace/.git may be an empty mount, not a checkout.
        g = parent / ".git"
        require(not (g.is_file() or (g / "HEAD").exists()), "use a path outside Git")
    return path


def read(path, limit=LIMIT):
    path = outside(path)
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size <= limit,
            "need a regular unlinked file within allowed size")
    return path.read_bytes()


def create(path, data):
    """Exclusive new file. Never replace an existing receipt or result."""
    path = outside(path)
    require(len(data) <= ARCHIVE_LIMIT, "file too large")
    with path.open("xb") as f:
        os.chmod(path, 0o600)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def snapshot(data):
    return base64.b64encode(data).decode("ascii")


def original(encoded):
    return base64.b64decode(encoded, validate=True)


def check_objects(spec, private):
    if not spec["private"]:
        return
    require(private is not None, "private storage not provided")
    for key, obj in spec["private"].items():
        require(re.fullmatch(r"P[0-9]{3}", key), "opaque private id required")
        schema(obj, ("version", "sha256"), "private object")
        text(obj["version"], "private version")
        digest(obj["sha256"])
        file = outside(private) / (key + ".bin")
        try:
            st = file.lstat()
            require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "invalid private object")
            with file.open("rb") as f:
                require(hashlib.file_digest(f, "sha256").hexdigest() == obj["sha256"],
                        "private object changed")
        except FileNotFoundError as exc:
            raise Invalid("private object missing") from exc
        except PermissionError as exc:
            raise Invalid("private access denied") from exc


def make_plan(spec, sources, private):
    schema(spec, ("run_id", "mode", "as_of", "task", "model", "base_commit", "protocol",
                  "approved_by", "inputs", "private", "rubric", "canary", "state", "review"), "spec")
    words(spec, ("task", "model", "protocol", "approved_by", "rubric", "canary"))
    require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", spec["run_id"]), "invalid run_id")
    require(re.fullmatch(r"[a-f0-9]{40}", spec["base_commit"]), "invalid base commit")
    require(len(spec["canary"]) >= 16, "use an independent test marker")
    require(spec["mode"] in MODES, "unknown mode")
    cutoff = day(spec["as_of"])
    baseline(spec["state"])
    review_status(spec["review"])
    require(type(spec["private"]) is dict, "invalid private index")
    check_objects(spec, private)
    allowed = spec["inputs"]
    require(type(allowed) is dict and allowed, "approved source list required")
    sources = outside(sources)
    require(all(re.fullmatch(r"S[0-9]{3}\.txt", p) for p in allowed), "opaque .txt names only")
    require({p.name for p in sources.iterdir()} == set(allowed), "extra or missing input")
    packet = {key: spec[key] for key in ("as_of", "mode", "task")}
    packet.update(method=(HERE / "RUNNER.md").read_text("utf-8"), sources={})
    for name, meta in sorted(allowed.items()):
        schema(meta, ("sha256", "available_on"), "input metadata")
        require(day(meta["available_on"]) <= cutoff, "source after cutoff")
        raw = read(sources / name)
        require(sha(raw) == meta["sha256"], "source hash mismatch")
        content = raw.decode("utf-8")
        text(content, name)
        require("\0" not in content, "not a text source")
        packet["sources"][name] = {"text": content, **meta}
    require(spec["canary"] not in canonical(packet).decode("utf-8"), "input contamination")
    code = {p: sha((HERE / p).read_bytes()) for p in
            ("harness.py", "vault.py", "policy.py", "RUNNER.md")}
    return {"spec": spec, "code": code, "packet": packet}


def assess(plan, raw, state, first):
    """Keep the exact first bytes even if they fail assessment."""
    result = {"status": "invalid", "state": state}
    try:
        doc = parse(raw)
        schema(doc, ("access", "answer"), "submission")
        access = doc["access"]
        schema(access, ("packet_sha256", "model", "fresh", "exposed", "read", "tools"), "access")
        strings(access["read"], "read")
        strings(access["tools"], "tools")
        require(access["packet_sha256"] == sha(canonical(plan["packet"])), "wrong packet")
        require(access["model"] == plan["spec"]["model"], "model mismatch")
        require(access["read"] and set(access["read"]) <= set(plan["spec"]["inputs"]),
                "empty or unapproved read")
        if first:
            require(access["exposed"] is False and access["fresh"] is True, "wrong exposure status")
        else:
            require(access["exposed"] is True and type(access["fresh"]) is bool,
                    "revisions must declare exposure")
        require(not access["tools"], "closed-book channel requires no tools")
        require(plan["spec"]["canary"] not in canonical(doc).decode("utf-8"), "output contamination")
        check_report(doc["answer"], plan["spec"]["mode"])
        result["state"] = decision_state(state, doc["answer"]["delta"])
        result["status"] = "structural_pass" if first else "revision_non_blind"
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        result["reason"] = str(exc) if isinstance(exc, Invalid) else "invalid submission"
    return result


def transition(events, kind, data):
    if not events:
        require(kind == "plan", "missing frozen plan")
        return {"state": data["spec"]["state"], "status": "prepared",
                "review": review_status(data["spec"]["review"])}
    prev = events[-1]
    require(prev["result"]["status"] != "invalid", "invalid run is quarantined")
    plan = events[0]["data"]
    state = prev["result"]["state"]
    if kind == "invalidate":
        schema(data, ("reason",), "invalidation")
        text(data["reason"], "reason")
        return {"status": "invalid", "state": plan["spec"]["state"], "reason": data["reason"]}
    if kind == "review":
        require(prev["kind"] in ("first", "revision"), "seal before review")
        schema(data, ("custodian_ref",), "review release")
        text(data["custodian_ref"], "custodian_ref")
        return {"status": "review_open", "state": state}
    if kind == "first":
        require(prev["kind"] == "plan", "first answer already sealed")
        schema(data, ("raw",), "first answer")
    else:
        require(kind == "revision" and prev["kind"] == "review", "review before revision")
        schema(data, ("raw", "feedback"), "revision")
        text(data["feedback"], "feedback")
    return assess(plan, original(data["raw"]), state, kind == "first")


def event_name(n):
    return f"{n:04}.json"


def load(root, pin):
    root = outside(root)
    digest(pin)
    names = sorted(p.name for p in root.iterdir())
    require(1 <= len(names) <= MAX_EVENTS and names == [event_name(i) for i in range(len(names))],
            "missing, extra or unordered vault file")
    chain, previous, last, total = [], None, None, 0
    for i, name in enumerate(names):
        raw = read(root / name, ARCHIVE_LIMIT)
        total += len(raw)
        require(total <= ARCHIVE_LIMIT, "archive too large")
        e = parse(raw)
        schema(e, ("version", "kind", "index", "prev", "utc", "data", "result"), "event")
        require(e["version"] == VERSION and e["index"] == i and e["prev"] == previous,
                "broken event chain")
        stamp = datetime.fromisoformat(e["utc"])
        require(stamp.tzinfo == timezone.utc and (not last or stamp >= last), "invalid time sequence")
        last = stamp
        previous = sha(raw)
        chain.append(e)
    require(previous == pin, "untrusted head: changed, rolled back or wrong receipt")
    # The digest chain authenticates the recorded decisions. Never substitute a new model score.
    for i, e in enumerate(chain):
        require(e["result"] == transition(chain[:i], e["kind"], e["data"]),
                "replay differs; check rule version")
    return chain


def record(root, events, pin, kind, data):
    root = outside(root)
    n = len(events)
    require(n < MAX_EVENTS, "event limit")
    result = transition(events, kind, data)
    now = datetime.now(timezone.utc).isoformat()
    require(not events or now >= events[-1]["utc"], "clock moved backwards")
    event = dict(index=n, version=VERSION, utc=now, prev=pin,
                 kind=kind, data=data, result=result)
    raw = canonical(event)
    require(sum(p.stat().st_size for p in root.iterdir()) + len(raw) <= ARCHIVE_LIMIT,
            "archive limit, split inputs before beginning")
    create(root / event_name(n), raw)
    return {"run_id": (events or [event])[0]["data"]["spec"]["run_id"],
            "kind": kind, "index": n, "pin": sha(raw), "utc": now,
            "status": result["status"], "reason": result.get("reason")}


def prepare(root, spec, sources, private=None):
    root = outside(root)
    require(root.name == spec["run_id"], "vault directory must equal run_id")
    plan = make_plan(spec, sources, private)
    root.mkdir(mode=0o700, exist_ok=False)
    receipt = record(root, [], None, "plan", plan)
    receipt["packet_sha256"] = sha(canonical(plan["packet"]))
    receipt["independent_review"] = review_status(spec["review"])
    return receipt


def export_packet(root, pin, output):
    events = load(root, pin)
    require(len(events) == 1, "packet export must precede first answer")
    path = outside(output)
    require(not path.is_relative_to(outside(root)), "separate packet destination required")
    path.mkdir(mode=0o700, exist_ok=False)
    body = canonical(events[0]["data"]["packet"])
    create(path / "packet.json", body)
    return {"packet_sha256": sha(body)}


def append(root, pin, kind, **data):
    events = load(root, pin)
    for name, expected in events[0]["data"]["code"].items():
        require(sha((HERE / name).read_bytes()) == expected, "use the frozen harness version")
    return record(root, events, pin, kind, data)


def verify(root, pin, private=None):
    events = load(root, pin)
    spec = events[0]["data"]["spec"]
    check_objects(spec, private)
    return {"run_id": spec["run_id"], "events": len(events), "kind": events[-1]["kind"],
            "pin": pin, "independent_review": review_status(spec["review"]),
            "first_pin": sha(read(outside(root) / event_name(1), ARCHIVE_LIMIT))
            if len(events) > 1 and events[1]["kind"] == "first" else None,
            **events[-1]["result"]}


def backup(root, pin, output, private=None):
    outcome = verify(root, pin, private)
    require(not outside(output).is_relative_to(outside(root)), "separate archive path required")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in range(outcome["events"]):
            name = event_name(n)
            z.writestr(name, read(root / name, ARCHIVE_LIMIT))
    load(root, pin)
    create(output, buf.getvalue())
    return {"zip_sha256": sha(buf.getvalue()), "pin": pin, "private_objects_included": False}


def restore(archive, pin, output, private=None):
    """Reject path entries and extras. Write only verified, fixed-name records."""
    target = outside(output)
    require(not target.exists(), "restore needs a new directory")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        root = Path(tmp) / "run"
        root.mkdir(mode=0o700)
        with zipfile.ZipFile(io.BytesIO(read(archive, ARCHIVE_LIMIT))) as z:
            rows = z.infolist()
            require(1 <= len(rows) <= MAX_EVENTS and sum(r.file_size for r in rows) <= ARCHIVE_LIMIT,
                    "invalid backup size")
            for i, r in enumerate(rows):
                require(r.filename == event_name(i) and not stat.S_ISLNK(r.external_attr >> 16),
                        "unexpected backup entry")
                create(root / event_name(i), z.read(r))
        result = verify(root, pin, private)
        root.rename(target)
    return result
