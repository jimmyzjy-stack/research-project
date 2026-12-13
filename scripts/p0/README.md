# Phase 3A · P0 离线工具 v1.1

这是由研究助理操作的可选入口。适用于纯文本闭卷演练、直接授权的状态记录和私有归档核对。主工具仅使用 Python 3.11 及以上标准库。Linux 隔离探针另需 bubblewrap。无模型调用、网络采集、提交、推送、交易或环境发布。旧工作流和原有文件检查器未被替换。

## 快速自检

在仓库根目录运行下列命令。目录示例应换成新的空路径名。测试数据完全虚构。

~~~bash
python3 -B scripts/p0/test_p0.py
python3 -B scripts/p0/synthetic.py /tmp/irh-synthetic-01
python3 -B scripts/p0/harness.py git-guard
~~~

synthetic.py 通过多个独立 CLI 进程跑完准备、生成输入、封存首答、评审、反馈修订、备份、恢复和核对。可查看 plan.json、first.json 和 second.json 学习输入格式。合成示例不会调用模型，所有示例确认和回执只用于演练。

可选命令 python3 -B scripts/p0/isolation.py 用真正的合成输入包测试只读挂载、私有目录、进程环境和网络隔离。失败即停止，不自动降级。它证明受测子进程的权限范围，不能约束宿主 Codex 的其他工具或历史上下文。

## 使用边界

- 准备端、生成端、评分端应分别授权。准备端与评分端在可信私有环境工作。不要把本仓库、脚本目录、评测规范、旧研究、审计包、私有存储或运行档案挂给盲测生成端。
- 仅把新目录内的 packet.json、该包的 SHA-256 及可核实的模型标识交给无父历史、无其他资料、无网络与工具的生成端。先复核输入文字与时点，避免题名、引用、附件、命名和暗示泄漏。保持只读。可疑暴露应标失效，勿要求模型忘记。
- 主研究者从收到的第一份完整原文直接封存。不要预先润色、修复 JSON 或挑最好的一次。格式错的首答也有哈希，状态为 invalid，只能检查、备份或恢复。工具无法侦测操作者在提交前自行丢弃的稿件。
- 由记录保管人把每次输出的 pin、序号、时间与运行编号写入独立受控位置。评审开放前要取得首答回执，后续使用最新可信 pin。旧 pin 只用于还原明确标记的旧快照。不能从可疑 ZIP 本身重新生成信任依据。当前时间来自主机，未签名，无外部可信时间戳。
- 工作判断可更新，正式确认、解除待核、修改 Pool、真实持仓与交易均不在本工具的写入权限内。工作变动累计保存，不自动产生买卖建议。重大反证留在 pending，限制新增资本。授权记录由保管人复核。
- 重要首次持仓、核心持仓、明显加仓、核心判断重大变化或高确信度可触发 D4。触发不授予调用权限。没有明确授权则等待，不自行委派。先盲审再披露主张，分别保管原始报告与独立回执。two_receipts_declared 仅说明两份不同摘要已登记，人工核查授权、签发顺序和隔离日志后才能主张独立完成。

## 操作者流程

示例使用 Bash，路径均须位于 Git 之外。为每次运行指定唯一 run_id 与同名新目录。下例的 P0、P1、P2、P3 是连续回执摘要的占位变量，不是审计优先级。

~~~bash
run_p0() { python3 -B scripts/p0/harness.py "$@"; }
run_p0 prepare "$R" --spec "$SPEC" --sources "$CLEAN" --private "$OBJECTS"
run_p0 packet "$R" --pin "$P0" --output "$NEW_INPUT"
run_p0 first "$R" --pin "$P0" --submission "$FIRST"
run_p0 review "$R" --pin "$P1" --custodian-ref "$RECEIPT"
run_p0 extract "$R" --pin "$P2" --output "$NEW_REVIEW"
run_p0 revision "$R" --pin "$P2" --feedback "$FEEDBACK" --submission "$REVISION"
run_p0 verify "$R" --pin "$P3" --private "$OBJECTS"
run_p0 backup "$R" --pin "$P3" --output "$ARCHIVE" --private "$OBJECTS"
run_p0 restore "$NEW_RUN" --pin "$P3" --archive "$ARCHIVE" --private "$OBJECTS"
~~~

- prepare 的 SPEC 参考 synthetic.py 中的 fixture。填写真实 base_commit、规程版本、模型、截至日、批准来源、已核状态。模型无法核实时显式写 unknown，禁止虚构。inputs 仅允许 S001.txt 等获批 UTF-8 纯文本，逐份列 available_on 和 sha256。任何多余项、未来材料、链接文件或摘要差异都阻断。计划中加入独有的隔离探针字符串 canary，另列私有评分标准 rubric。探针仅能发现特定污染，不能保证语义无泄漏。
- 私有原件不放进 sources。private 使用 P001 等不透明 ID、版本与 SHA-256，受控对象目录对应 P001.bin 文件。空索引时可省略 --private。归档不含私有原件，必须另有可恢复的受限副本。归档本身含输入正文、评审要求、状态和回答，未加密，不能公开。真实使用前须有独立私有存储。
- review 会登记评审开放回执。extract 只向全新评分目录取出评分说明和已封存原文。每次 revision 均需先对上一版 review。改稿必须声明已暴露。晚发现污染时执行 run_p0 invalidate "$R" --pin "$LATEST" --reason "$REASON"，追加失效记录，保留旧稿并回到基线判断。不可继续开放评审。
- 结构通过不验证研究质量、事实、模型身份、访问自述和第三方回执真伪。人工仍需审查优先级、主张、利益冲突与决策边界。运行前自行复核工具版本，保留原版及其哈希。恢复使用配套代码，不能保证未来版本向后兼容。
- 文件上限每件 8 MiB，档案累计 64 MiB，最多 100 条事件。预留首答与修订空间，单写者运行。保管人应确认命令成功及回执写入。失败或中断保留现场，禁止覆盖、截短或自行修补历史。退出 0 表示该步骤完成，1 表示阻断，2 可能是记录无效或命令参数错误，应查看回执。
- git-guard 只检查原项目相对 098a1ad 的变更边界及九个工具文件，检查结果不代表内容安全或发布授权。新增路径必须另行复核。不要在盲测端运行全仓检查或 git-guard，也不要自动提交。

## 跨任务检查点 v1.1

建议在首答封存、评审、修订或失效登记后分别保存检查点。外部保管人留下最新事件摘要、回执哈希、工具包哈希以及归档位置，切勿覆盖旧版。每次使用新的目标目录。这里的 PIN 指可信的最新事件摘要，ANCHOR 指另行保存的 receipt.json 的 SHA-256。工具不会上传任何内容。

任务 A 在仓库外生成交接目录（没有私有依赖时省去 --private 参数）。

~~~bash
python3 -B scripts/p0/transfer.py checkpoint "$RUN" --pin "$PIN" --private "$OBJECTS" --output "$SNAPSHOT"
~~~

- tools.zip 只打包九个具名工具文件，供版本匹配。即使路径检查通过，公开前仍应审查内容并取得权限。
- history.zip 记录已批准的输入正文、首答、修订和内部评审信息，仅限受控存储。需要的私有原件必须按各自版本另存，不能通过公开 Git 传递。工具包、运行包、回执三者均未加密。
- receipt.json 固定运行编号、提交、文件版本、事件数、首答与最新摘要、状态摘要、工具及运行包哈希。该文件与档案同放时，仍需把输出的 receipt_sha256 与 tools_sha256 独立保管，恢复前先核对来源和真实性。回执不能替代可靠的独立时间记录。
- 检查点建立前会在临时位置试恢复并复核，只在成功后一次移入新目标。无权限、不完整或版本不符时保留原运行，不发布不完整目录。

任务 B 在 Git 仓库之外接收文件。先依据独立记录的 tools_sha256 校验 tools.zip，只有确认可信后才在新的空目录中解压并从该目录运行。不要用新版本重写旧档案。

~~~bash
python3 -B scripts/p0/transfer.py recover "$HISTORY_ZIP" --receipt "$RECEIPT_JSON" --anchor "$ANCHOR" --private "$OBJECTS" --output "$NEW_RUN"
python3 -B scripts/p0/harness.py verify "$NEW_RUN" --pin "$PIN" --private "$OBJECTS"
~~~

核对事件数、首答摘要、正式状态、未核反证和下一步。invalid 状态只供追溯，不能继续评审。检查点恢复成功也不会授权模型访问全部材料。真实独立生成端仍然只接收专门准备的 packet.json。不要在生成端部署整个恢复工具包。

旧版 v1 档案需要原来的四份冻结运行文件。新增工具改变了 harness.py 的路径允许清单，旧版的读取与续写请使用原先的工具包。若要迁移 v1，先在仓库外复原旧工具目录，仅另放 transfer.py，再从该目录运行 checkpoint，保留旧运行文件及其哈希不变。新旧版运行档案不要混用。
