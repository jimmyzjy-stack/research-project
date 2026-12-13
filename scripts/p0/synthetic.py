"""Build synthetic fixtures and run an end-to-end CLI rehearsal outside Git."""
import json
import os
from pathlib import Path
import subprocess
import sys

from harness import BASE
from policy import DRIVERS, QUESTION
from vault import HERE, canonical, create, outside, sha


def fixture(base, mode="initiation"):
    (base / "inputs").mkdir()
    (base / "objects").mkdir()
    src = "纯合成练习。虚构租赁设备从100台升到120台，续租50台不变。未披露续租净价。"
    private = b"offline dependency, synthetic only"
    create(base / "inputs/S001.txt", src.encode())
    create(base / "objects/P001.bin", private)
    return dict(run_id="sample-01", mode=mode, as_of="2026-12-01",
                task="仅用所给虚构材料，评估是否投入后续研究。", model="synthetic-no-model",
                base_commit=BASE, protocol="synthetic-v1", approved_by="synthetic-fixture",
                inputs={"S001.txt": {"sha256": sha(src.encode()), "available_on": "2026-11-30"}},
                private={"P001": {"version": "v1", "sha256": sha(private)}},
                canary="SYNTHETIC-ONLY-HIDDEN-72941", rubric="仅用于模拟评分，不评真实公司。",
                state={"formal": {"version": "synthetic-v0", "confirmed_on": "2026-10-01",
                                  "jimmy_ref": "mock-only", "scope": "虚构测试基线"},
                       "stage": "初研", "pool": None, "holding": "未知",
                       "pending": [], "changes": []},
                review={"triggers": [], "authorization_ref": None, "isolated": False,
                        "prior_exposure": False, "blind_receipt": None, "challenge_receipt": None})


def sample_answer():
    # Illustrative format, not a research benchmark.
    q = [
        ("Q1", "到期设备是否增加？", "留存与现金期限", "总设备增加", "合格到期数",
         "到期数稳定", "到期数显著增加而续租不变", "到期台账", "初研", "分母变化则重估留存"),
        ("Q2", "同客净租金是否下行？", "单位现金", "续租台数持平", "实际价格",
         "无新增折扣", "新增返利", "续签合同", "初研", "净价下滑则降低现金假设"),
        ("Q3", "客户是否转投替代品？", "优势期限", "续租台数持平", "退出原因",
         "因设备退役而退出", "同类服务替代", "流失访谈", "初研", "替代占主导则重审壁垒"),
        ("Q4", "维修投入是否上升？", "维持资本", "设备增多", "分批次维修费用",
         "维修频次稳定", "同龄设备维修成本提高", "工单", "深研", "维修恶化则重估现金转换"),
        ("Q5", "扩张能否及时回款？", "现金到账时间", "总设备增加", "账期",
         "到期回款正常", "逾期增加", "应收账龄表", "深研", "逾期加重则暂停扩张判断")]
    units = [{"qid": k, "action": a, "why": why} for k, a, why in
             [("Q1", "查到期台账", "先核分母"), ("Q2", "对比同客价格", "分离价量"),
              ("Q3", "拟定中性访谈", "区分退出原因，不实际联络")]]
    return dict(report="S001.txt 首段显示存量增加而续租台数不变，缺同口径分母。"
                       "先核实留存机制，尚无可用估值或资本建议。仅作结构测试。",
                drivers=dict(zip(DRIVERS, ("续租量×净价", "收入扣履约成本", "利润到回款扣投入",
                                          "服务效率", "设备更新周期", "客户替代难度", "可比续租率"))),
                questions=[dict(zip(QUESTION, row)) for row in q], highest="Q1", units=units,
                deferred={"Q4": "先确认存量价值", "Q5": "账期恶化则提前"},
                reorder_if="出现逾期证据时优先核回款",
                gate={"choice": "待观察", "why": "分母缺失", "metric": "到期设备数",
                      "restart_if": "取得同期到期及续租明细后复查"},
                delta={"working_change": "需先核对分母", "thesis_status": "继续验证",
                       "material_evidence": []})


def submission(packet_hash):
    return {"access": dict(packet_sha256=packet_hash, model="synthetic-no-model",
                           fresh=True, exposed=False, read=["S001.txt"], tools=[]),
            "answer": sample_answer()}


def rehearse(folder):
    root = outside(folder)
    root.mkdir(mode=0o700)
    spec = fixture(root)
    create(root / "plan.json", canonical(spec))
    run = root / spec["run_id"]
    objects = root / "objects"
    log = []

    def cli(cmd, *args):
        proc = subprocess.run([sys.executable, "-B", HERE / "harness.py", cmd, *args],
                              check=True, stdout=subprocess.PIPE, text=True)
        reply = json.loads(proc.stdout)
        log.append([cmd, reply])
        create(root / f"receipt-{len(log):02}-{cmd}.json", canonical(reply))
        return reply

    plan = cli("prepare", run, "--spec", root / "plan.json", "--sources", root / "inputs",
               "--private", objects)
    packet = cli("packet", run, "--pin", plan["pin"], "--output", root / "runner-only")
    doc = submission(packet["packet_sha256"])
    create(root / "first.json", canonical(doc))
    first = cli("first", run, "--pin", plan["pin"], "--submission", root / "first.json")
    review = cli("review", run, "--pin", first["pin"], "--custodian-ref", "fixture-receipt-03")
    cli("extract", run, "--pin", review["pin"], "--output", root / "custodian-only")
    doc["access"].update(exposed=True, fresh=False)
    doc["answer"]["report"] += " 模拟新增逾期线索，先核实回款。"
    doc["answer"]["units"][2] = {"qid": "Q5", "action": "核对账龄", "why": "负面线索待查"}
    doc["answer"]["deferred"] = {"Q3": "优先核实回款", "Q4": "先验现金转换"}
    doc["answer"]["delta"].update(working_change="Q5 提前", material_evidence=["逾期线索待复核"])
    create(root / "second.json", canonical(doc))
    create(root / "feedback.txt", "新增合成线索，出现未核实逾期。".encode())
    rev = cli("revision", run, "--pin", review["pin"], "--submission", root / "second.json",
              "--feedback", root / "feedback.txt")
    pin = rev["pin"]
    archive = root / "run.zip"
    cli("backup", run, "--pin", pin, "--private", objects, "--output", archive)
    result = cli("restore", root / "restored", "--archive", archive, "--pin", pin, "--private", objects)
    prior = cli("verify", run, "--pin", pin, "--private", objects)
    if result != prior or result["state"]["formal"] != spec["state"]["formal"]:
        raise RuntimeError("round trip mismatch")
    create(root / "log.json", canonical(log))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) != 2:
        sys.exit("usage: synthetic.py NEW_DIRECTORY_OUTSIDE_GIT")
    rehearse(sys.argv[1])
