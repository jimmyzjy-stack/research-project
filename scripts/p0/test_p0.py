"""Synthetic regression tests. No access to project cases, previous answers or network."""
import copy
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from harness import TOOLS, git_guard
from policy import (GATES, Invalid, baseline, check_report, decision_state, parse,
                    review_status)
import synthetic as sample
import transfer
import vault as v


class Runs(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name)
        self.spec = sample.fixture(self.base)
        self.src = self.base / "inputs"
        self.private = self.base / "objects"
        self.run = self.base / self.spec["run_id"]

    def prepare(self):
        r = v.prepare(self.run, self.spec, self.src, self.private)
        self.doc = sample.submission(r["packet_sha256"])
        self.pin = r["pin"]

    def first(self, raw=None):
        payload = v.canonical(self.doc) if raw is None else raw
        event = v.append(self.run, self.pin, "first", raw=v.snapshot(payload))
        self.pin = event["pin"]
        return event["status"]

    def test_packet_is_only_approved_material(self):
        self.prepare()
        out = self.base / "export"
        v.export_packet(self.run, self.pin, out)
        self.assertEqual([p.name for p in out.iterdir()], ["packet.json"])
        data = (out / "packet.json").read_bytes()
        self.assertEqual(set(parse(data)), {"as_of", "mode", "task", "method", "sources"})
        for token in (self.spec["canary"], self.spec["rubric"], "P001", "mock-only"):
            self.assertNotIn(token.encode(), data)
        self.assertEqual(v.sha(data), self.doc["access"]["packet_sha256"])

    def test_block_extra(self):
        (self.src / "hidden.txt").write_text("extra")
        with self.assertRaises(Invalid):
            self.prepare()

    def test_block_mislabeled_input(self):
        p = self.src / "S001.txt"
        p.write_text(self.spec["canary"])
        self.spec["inputs"][p.name]["sha256"] = v.sha(p.read_bytes())
        with self.assertRaisesRegex(Invalid, "contamination"):
            self.prepare()

    def test_block_changed_input(self):
        (self.src / "S001.txt").write_text("replacement")
        with self.assertRaisesRegex(Invalid, "hash"):
            self.prepare()

    def test_future(self):
        self.spec["as_of"] = "2026-11-29"
        with self.assertRaisesRegex(Invalid, "cutoff"):
            self.prepare()

    def test_input_symlink(self):
        p = self.src / "S001.txt"
        dest = p.rename(self.base / "other")
        p.symlink_to(dest)
        with self.assertRaises(Invalid):
            self.prepare()

    def test_unsafe_names(self):
        self.spec["inputs"] = {"../old.txt": {}}
        with self.assertRaises(Invalid):
            self.prepare()

    def test_bad_first_is_retained_and_locked(self):
        self.prepare()
        bad = b"\xffbroken"
        self.assertEqual(self.first(bad), "invalid")
        self.assertEqual(v.original(v.load(self.run, self.pin)[1]["data"]["raw"]), bad)
        with self.assertRaisesRegex(Invalid, "quarantined"):
            v.append(self.run, self.pin, "review", custodian_ref="fixture")

    def test_failed_access_checks(self):
        self.prepare()
        plan = v.load(self.run, self.pin)[0]["data"]
        for edit in (dict(fresh=False), dict(exposed=True), dict(read=["secret"]),
                     dict(packet_sha256="0" * 64), dict(tools=["web"]), dict(model="unexpected")):
            with self.subTest(edit=edit):
                data = copy.deepcopy(self.doc)
                data["access"].update(edit)
                result = v.assess(plan, v.canonical(data), self.spec["state"], True)
                self.assertEqual(result["status"], "invalid")
                self.assertEqual(result["state"], self.spec["state"])

    def test_exposed_text(self):
        self.prepare()
        self.doc["answer"]["report"] += self.spec["canary"]
        self.assertEqual(self.first(), "invalid")

    def test_wrong_order(self):
        self.prepare()
        with self.assertRaises(Invalid):
            v.append(self.run, self.pin, "review", custodian_ref="fixture")
        self.assertEqual(self.first(), "structural_pass")
        with self.assertRaises(Invalid):
            self.first()
        with self.assertRaises(Invalid):
            v.append(self.run, self.pin, "revision", raw="", feedback="fixture")
        with self.assertRaises(Invalid):
            v.append(self.run, self.pin, "review", custodian_ref="")

    def test_no_reuse(self):
        self.prepare()
        with self.assertRaises(FileExistsError):
            self.prepare()

    def test_tamper(self):
        self.prepare()
        self.first()
        p = self.run / "0001.json"
        p.write_bytes(p.read_bytes() + b" ")
        with self.assertRaises(Invalid):
            v.verify(self.run, self.pin, self.private)

    def test_missing_and_extra_records(self):
        self.prepare()
        self.first()
        p = self.run / "0001.json"
        saved = p.rename(self.base / "out")
        with self.assertRaises(Invalid):
            v.load(self.run, self.pin)
        saved.rename(self.run / "0002.json")
        with self.assertRaises(Invalid):
            v.load(self.run, self.pin)
        (self.run / "0002.json").rename(p)
        (self.run / ".hidden").touch()
        with self.assertRaises(Invalid):
            v.load(self.run, self.pin)

    def test_missing_time_and_swapped_versions(self):
        self.prepare()
        self.first()
        second = self.run / "0001.json"
        data = parse(second.read_bytes())
        del data["utc"]
        second.write_bytes(v.canonical(data))
        with self.assertRaises(Invalid):
            v.load(self.run, v.sha(second.read_bytes()))
        first = self.run / "0000.json"
        a, b = first.read_bytes(), second.read_bytes()
        first.write_bytes(b)
        second.write_bytes(a)
        with self.assertRaises(Invalid):
            v.load(self.run, self.pin)

    def test_private_scope(self):
        self.prepare()
        archive = self.base / "backup.zip"
        v.backup(self.run, self.pin, archive, self.private)
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(z.namelist(), ["0000.json"])
            self.assertNotIn((self.private/"P001.bin").read_bytes(), z.read("0000.json"))
        dest = self.base / "dest"
        with self.assertRaisesRegex(Invalid, "not provided"):
            v.restore(archive, self.pin, dest)
        (self.private / "P001.bin").write_bytes(b"x")
        with self.assertRaisesRegex(Invalid, "changed"):
            v.restore(archive, self.pin, dest, self.private)
        (self.private / "P001.bin").rename(self.base / "save")
        with self.assertRaisesRegex(Invalid, "missing"):
            v.restore(archive, self.pin, dest, self.private)
        self.assertFalse(dest.exists())

    def test_unsafe_zip(self):
        self.prepare()
        archive = self.base / "bad.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("../escaped", "no")
        with self.assertRaises(Invalid):
            v.restore(archive, self.pin, self.base / "dest", self.private)
        self.assertFalse((self.base / "escaped").exists())

    def test_replay_revision_and_rollback(self):
        self.prepare()
        self.first()
        first_head = self.pin
        v.backup(self.run, self.pin, self.base / "old.zip", self.private)
        review = v.append(self.run, self.pin, "review", custodian_ref="mock")
        self.doc["access"]["exposed"] = True
        self.doc["answer"]["delta"]["material_evidence"] = ["dispute"]
        revision = v.append(self.run, review["pin"], "revision",
                            feedback="test", raw=v.snapshot(v.canonical(self.doc)))
        pin = revision["pin"]
        v.backup(self.run, pin, self.base/"new.zip", self.private)
        with self.assertRaises(Invalid):
            v.restore(self.base/"old.zip", pin, self.base/"wrong", self.private)
        out = v.restore(self.base/"new.zip", pin, self.base/"clone", self.private)
        self.assertEqual(out["state"]["pending"], ["dispute"])
        self.assertEqual(out["state"]["formal"], self.spec["state"]["formal"])
        history = v.load(self.base/"clone", pin)
        first, revised = [self.base/"clone"/n for n in ("0001.json", "0003.json")]
        self.assertEqual(v.sha(first.read_bytes()), first_head)
        one, two = first.read_bytes(), revised.read_bytes()
        first.write_bytes(two)
        revised.write_bytes(one)
        with self.assertRaises(Invalid):
            v.load(self.base/"clone", pin)
        self.assertEqual(history[-1]["result"]["status"], "revision_non_blind")

    def test_review_boundary(self):
        r = self.spec["review"]
        self.assertEqual(review_status(r), "not_required")
        r["triggers"] = ["major_add"]
        self.assertEqual(review_status(r), "pending_authorization")
        r.update(authorization_ref="mock", isolated=True, prior_exposure=True)
        self.assertEqual(review_status(r), "non_blind")
        r["blind_receipt"] = "1"*64
        with self.assertRaises(Invalid):
            review_status(r)
        r["prior_exposure"] = False
        self.assertEqual(review_status(r), "pending_challenge")
        r["challenge_receipt"] = "2"*64
        self.assertEqual(review_status(r), "two_receipts_declared")

    def test_full_modes_and_gates(self):
        for mode in ("initiation", "questions"):
            for choice in GATES:
                a = sample.sample_answer()
                if choice != "待观察":
                    a["gate"] = {"choice": choice, "why": "synthetic"}
                check_report(a, mode)
            a = sample.sample_answer()
            del a["gate"]["metric"]
            with self.assertRaises(Invalid):
                check_report(a, mode)
        a = sample.sample_answer()
        a["gate"] = {"choice": "买入", "why": "test"}
        with self.assertRaises(Invalid):
            check_report(a, "initiation")

    def test_budget_and_question_fields(self):
        for key in ("known", "unknown", "impact", "supports", "weakens", "best_source",
                    "stage", "decision_change"):
            a = sample.sample_answer()
            a["questions"][2][key] = " "
            with self.assertRaises(Invalid):
                check_report(a, "questions")
        for edit in (lambda x: x["units"].pop(), lambda x: x["questions"].pop(),
                     lambda x: x["questions"].extend(x["questions"]*2),
                     lambda x: x["deferred"].clear(), lambda x: x["drivers"].clear(),
                     lambda x: x.update(highest="Q99"), lambda x: x.update(reorder_if="")):
            a = sample.sample_answer()
            edit(a)
            with self.assertRaises(Invalid):
                check_report(a, "initiation")

    def test_update_no_fixed_budget(self):
        self.spec["mode"] = "update"
        self.prepare()
        self.doc["answer"] = dict(report="synthetic", next_action="等待同期新资料",
                                  delta=self.doc["answer"]["delta"])
        self.assertEqual(self.first(), "structural_pass")

    def test_no_trade_or_approval(self):
        state = self.spec["state"]
        for key, val in (("holding", "已持有"), ("formal", {}), ("pool", "A"),
                         ("thesis_status", "已确认")):
            delta = sample.sample_answer()["delta"]
            delta[key] = val
            with self.assertRaises(Invalid):
                decision_state(state, delta)
        state["pending"] = ["old dispute"]
        after = decision_state(state, sample.sample_answer()["delta"])
        self.assertEqual(after["pending"], state["pending"])
        self.assertEqual(after["holding"], "未知")
        with self.assertRaises(Invalid):
            baseline({**state, "pool": "A"})

    def test_duplicate_json(self):
        with self.assertRaises(Invalid):
            parse(b'{"a": 1, "a": 2}')

    def test_late_exposure_cancels_release(self):
        self.prepare()
        self.first()
        receipt = v.append(self.run, self.pin, "invalidate", reason="synthetic contamination")
        run = v.verify(self.run, receipt["pin"], self.private)
        self.assertEqual(run["first_pin"], self.pin)
        self.assertEqual(run["status"], "invalid")
        self.assertEqual(run["state"], self.spec["state"])
        with self.assertRaises(Invalid):
            v.append(self.run, receipt["pin"], "review", custodian_ref="mock")

    def test_private_access_revoked(self):
        self.prepare()
        with patch.object(Path, "open", side_effect=PermissionError):
            with self.assertRaisesRegex(Invalid, "access denied"):
                v.check_objects(self.spec, self.private)

    def test_repository_boundary(self):
        repo = self.base / "mock-project"
        subprocess.run(["git", "init", "-q", repo], check=True)
        empty_tree = subprocess.check_output(["git", "-C", repo, "hash-object", "-t",
                                              "tree", "--stdin"], input=b"").decode().strip()
        module = repo / "scripts/p0"
        module.mkdir(parents=True)
        for f in TOOLS:
            (module / f).touch()
        self.assertFalse(git_guard(repo, empty_tree)["publish_authorized"])
        raw = repo / "private.txt"
        raw.write_text("fixture")
        with self.assertRaises(Invalid):
            git_guard(repo, empty_tree)
        with self.assertRaisesRegex(Invalid, "outside Git"):
            v.create(repo / "run.zip", b"sample")


class PortableRuns(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        spec = sample.fixture(self.base)
        self.obj = self.base / "objects"
        self.run = self.base / spec["run_id"]
        plan = v.prepare(self.run, spec, self.base / "inputs", self.obj)
        answer = sample.submission(plan["packet_sha256"])
        first = v.append(self.run, plan["pin"], "first", raw=v.snapshot(v.canonical(answer)))
        self.pin = first["pin"]
        self.pack = self.base / "out"
        self.anchor = transfer.checkpoint(self.run, self.pin, self.pack, self.obj)["receipt_sha256"]
        self.target = self.base / "received"

    def receive(self):
        return transfer.recover(self.pack/"history.zip", self.pack/"receipt.json",
                                self.anchor, self.target, self.obj)

    def test_code_only(self):
        self.assertEqual(set(transfer.DISTRIBUTION), set(TOOLS))
        with zipfile.ZipFile(self.pack / "tools.zip") as z:
            self.assertEqual(set(z.namelist()), {"scripts/p0/" + p for p in TOOLS})
            for name in z.namelist():
                self.assertEqual(z.read(name), (v.HERE / Path(name).name).read_bytes())

    def test_continue_after_transfer(self):
        result = self.receive()
        self.assertEqual(result, v.verify(self.run, self.pin, self.obj))
        updated = v.append(self.target, self.pin, "review", custodian_ref="synthetic")
        self.assertEqual(updated["status"], "review_open")
        self.assertEqual(v.verify(self.run, self.pin, self.obj), result)
        with self.assertRaisesRegex(Invalid, "new directory"):
            self.receive()

    def test_replaced_receipt(self):
        (self.pack/"receipt.json").write_bytes(b'{}')
        with self.assertRaisesRegex(Invalid, "external receipt"):
            self.receive()
        self.assertFalse(self.target.exists())

    def test_wrong_history_bytes(self):
        file = self.pack/"history.zip"
        file.write_bytes(file.read_bytes()+b" ")
        with self.assertRaisesRegex(Invalid, "history ZIP"):
            self.receive()
        self.assertFalse(self.target.exists())

    def test_replaced_tools(self):
        with patch.object(transfer, "tools_archive", return_value=b"wrong tools"):
            with self.assertRaisesRegex(Invalid, "tools snapshot"):
                self.receive()
        with patch.object(transfer, "runtime_hashes", return_value={}):
            with self.assertRaisesRegex(Invalid, "wrong runtime"):
                self.receive()
        self.assertFalse(self.target.exists())

    def test_semantic_mismatch(self):
        path = self.pack/"receipt.json"
        r = parse(path.read_bytes())
        r["state_sha256"] = "0"*64
        path.write_bytes(v.canonical(r))
        self.anchor = v.sha(path.read_bytes())
        with self.assertRaisesRegex(Invalid, "state_sha256"):
            self.receive()
        self.assertFalse(self.target.exists())

    def test_private_dependency_not_bundled(self):
        self.assertEqual(set(p.name for p in self.pack.iterdir()),
                         {"history.zip", "tools.zip", "receipt.json"})
        self.obj = None
        with self.assertRaisesRegex(Invalid, "not provided"):
            self.receive()
        self.assertFalse(self.target.exists())

    def test_checkpoint_does_not_publish_failed_restore(self):
        dest = self.base/"unsafe"
        with patch.object(transfer, "recover", side_effect=Invalid("verification failed")):
            with self.assertRaises(Invalid):
                transfer.checkpoint(self.run, self.pin, dest, self.obj)
        self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
