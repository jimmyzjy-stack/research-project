"""Offline P0 checks. Structure and provenance, never investment merit."""
import json
import re
from datetime import date

MODES = ("initiation", "questions", "update")
GATES = ("推进至初步研究", "待观察", "Reject", "Too Hard")
TRIGGERS = ("core_position", "major_add", "important_first_position",
            "core_thesis_change", "high_conviction")
DRIVERS = ("revenue", "profit", "fcf", "controllable", "external", "advantage", "critical")
QUESTION = ("id", "question", "impact", "known", "unknown", "supports", "weakens",
            "best_source", "stage", "decision_change")


class Invalid(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Invalid(message)


def parse(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON key")
        return obj

    def reject(_):
        raise Invalid("non-standard JSON number")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise Invalid("invalid UTF-8 JSON") from exc


def schema(obj, fields, context):
    require(type(obj) is dict and set(obj) == set(fields), f"{context}: unexpected or missing fields")


def text(value, field):
    require(type(value) is str and bool(value.strip()) and value.strip().lower() not in
            {"tbd", "todo", "-", "...", "待填写", "待补"}, f"{field}: require substantive text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise Invalid(f"{field}: bad unicode") from exc


def words(obj, fields):
    for key in fields:
        text(obj[key], key)


def day(s):
    text(s, "date")
    parsed = date.fromisoformat(s)
    require(s == parsed.isoformat(), "use YYYY-MM-DD")
    return parsed


def digest(value):
    require(type(value) is str and re.fullmatch("[a-f0-9]{64}", value), "invalid sha256")


def strings(rows, key):
    require(type(rows) is list, f"{key}: expected array")
    for item in rows:
        text(item, key)
    require(len(set(rows)) == len(rows), f"{key}: duplicate")


def review_status(review):
    """Review declaration only. No authority to launch or approve anything."""
    schema(review, ("triggers", "authorization_ref", "isolated", "prior_exposure",
                    "blind_receipt", "challenge_receipt"), "review")
    strings(review["triggers"], "triggers")
    require(set(review["triggers"]) <= set(TRIGGERS), "unknown D4 trigger")
    for key in ("isolated", "prior_exposure"):
        require(type(review[key]) is bool, f"{key}: expected boolean")
    auth = review["authorization_ref"]
    blind, challenge = review["blind_receipt"], review["challenge_receipt"]
    if auth is not None:
        text(auth, "authorization_ref")
    for receipt in (blind, challenge):
        if receipt is not None:
            digest(receipt)
    require(challenge is None or (blind and blind != challenge), "need distinct stage receipts")
    if not auth:
        require(blind is None, "unauthorized review cannot be accepted")
        return "pending_authorization" if review["triggers"] else "not_required"
    if review["prior_exposure"] or not review["isolated"]:
        require(blind is None, "exposure or no isolation: blind claim rejected")
        return "non_blind"
    if not blind:
        return "pending_blind"
    return "two_receipts_declared" if challenge else "pending_challenge"


def baseline(state):
    """Only a custodian supplies the last confirmed snapshot, never the runner."""
    schema(state, ("formal", "stage", "pool", "holding", "pending", "changes"), "baseline")
    f = state["formal"]
    if f is not None:
        schema(f, ("version", "confirmed_on", "jimmy_ref", "scope"), "formal")
        words(f, f)
        day(f["confirmed_on"])
    text(state["stage"], "stage")
    require(state["pool"] in (None, "A", "B", "C", "D"), "invalid Pool")
    require(state["holding"] in ("未知", "已持有", "未持有", "已退出"), "invalid holding")
    require(state["pool"] != "A" or state["holding"] == "已持有", "A requires real holding")
    strings(state["pending"], "pending")
    strings(state["changes"], "changes")


def decision_state(state, delta):
    # Deliberately no input for transactions, confirmations or removing open issues.
    schema(delta, ("material_evidence", "working_change", "thesis_status"), "working delta")
    require(delta["thesis_status"] in ("待审阅", "继续验证"), "cannot self-confirm a thesis")
    text(delta["working_change"], "working_change")
    strings(delta["material_evidence"], "material_evidence")
    pending = list(dict.fromkeys(state["pending"] + delta["material_evidence"]))
    return {**state, "pending": pending,
            "changes": state["changes"] + [delta["working_change"]],
            "working_status": delta["thesis_status"],
            "actionability": "待复核，限制新增资本" if pending else "未授予资本操作权限"}


def check_report(report, mode):
    require(mode in MODES, "unknown mode")
    if mode == "update":
        schema(report, ("report", "next_action", "delta"), "update")
        words(report, ("report", "next_action"))
        return
    schema(report, ("report", "drivers", "questions", "highest", "units",
                    "deferred", "reorder_if", "gate", "delta"), "report")
    words(report, ("report", "highest", "reorder_if"))
    schema(report["drivers"], DRIVERS, "driver map")
    words(report["drivers"], DRIVERS)
    qs = report["questions"]
    require(type(qs) is list and 5 <= len(qs) <= 10, "need 5–10 ranked questions")
    ids, labels = set(), set()
    for q in qs:
        schema(q, QUESTION, "question")
        words(q, QUESTION)
        require(re.fullmatch(r"Q[1-9][0-9]*", q["id"]), "invalid Q id")
        require(q["stage"] in ("初研", "深研"), "invalid question stage")
        require(q["id"] not in ids and q["question"].strip() not in labels, "duplicate question")
        ids.add(q["id"])
        labels.add(q["question"].strip())
    require(report["highest"] in ids, "unknown highest-value question")
    chosen = set()
    units = report["units"]
    require(type(units) is list and len(units) == 3, "need three research units")
    actions = set()
    for u in units:
        schema(u, ("qid", "action", "why"), "unit")
        words(u, u)
        require(u["qid"] in ids, "unknown unit question")
        require(u["action"].strip() not in actions, "duplicate action")
        actions.add(u["action"].strip())
        chosen.add(u["qid"])
    schema(report["deferred"], ids - chosen, "deferred questions")
    words(report["deferred"], report["deferred"])
    gate = report["gate"]
    require(type(gate) is dict and gate.get("choice") in GATES, "invalid research gate")
    fields = ["choice", "why"]
    if gate["choice"] == "待观察":
        fields += ["metric", "restart_if"]
    schema(gate, fields, "gate")
    words(gate, fields)
