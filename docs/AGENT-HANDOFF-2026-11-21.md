# reno 阶段交接与暂停记录（2026-11-21）

记录日期 2026-11-21，时区 UTC+08:00。用户要求第二十七批 scratch 预验证小节完成后暂停交接。长期 goal（"继续自主推进"）为持续型，本记录为暂停快照，完整目标保持 unit_complete=false。

## 当前入口

General 隔离工作包 `<GENERAL_WORKSPACE>/reno-owner-source-bridge-r1562`：
- 执行入口 `NEXT.md`（二十六章全绿 + 第二十七章"进行中"记录段，内含冻结 pin 与精确待办）、`STATUS.json`（state 77630 chars）、`HANDOFF-STATE-01.json`
- 绿色 runtime `build-bc-03`（PCbuild amd64 Release，Reno 注入 CPython 3.12.10）；stock 对照 `<STOCK_PYTHON> -I`（CPython 3.12.10）；probe 编译器 `<MSVC_COMPILER>`（MSVC 14.44.35207 x64）（INCLUDE/LIB 由 BUILD-INPUTS-BC-03.json 派生）
- 前一份完整交接：`docs/AGENT-HANDOFF-2026-11-15.md`（当时 EX 链尚未开始；其"恢复后的首项工作"BC-EX-ALLOCATION-FAILURE 批已于 2026-11-20 完成绿）

## 本轮已核实结果（2026-11-15 → 2026-11-21）

EX instrumented 真实回归链 **26 批全绿**（每批全链路：真值先行 Reno≡stock diff 空 → 设计01 → 独立设计复审 →（needs-rev 时设计02）→ probe+runner → scratch 预验证 → 双审（机械键差分前置，MAIN + 独立源复审均 passed）→ prepare 226 头/40 overlay 冻结 → run → 结果独立复审 → 登记 STATUS-BC-EX-*/ATTEMPT/NEXT.md/STATUS.json/记忆/scratch 清理）：

| # | 批次 | 机制定论（一句话） |
| --- | --- | --- |
| 1-12 | ALLOC→MULTIEV | 分配故障/监控事件族/DISABLE 三态/重注册/多事件独立（详见 NEXT.md 各章） |
| 13 | AUDHOOK-REJECT | audit hook -1 拒绝面七形（sys.addaudithook 假成功不追加等） |
| 14-16 | LINEDEOPT/CTRACE/INSTR | LINE 派发即去优化、c_tracefunc 特殊路径 tool-7、INSTRUCTION 同构+OPCODE 双门 |
| 17-19 | MISSING/JBDISABLE/PDESCR | MISSING 哨兵五站点、JUMP/BRANCH nargs==3+位级 DISABLE、profile 路线 MethodDescr 跳过 |
| 20-21 | LINEJUMP/SAMELINE | f_lineno setter 合同+prev_instr 重定向三消费站点、同行回跳直投+NONE 变体 |
| 22 | YIELDJUMP | PY_YIELD f_lineno 允许面：FRAME_SUSPENDED 先于派发、同/异栈形分野、清槽自卸载 |
| 23 | SEERRAT | SystemError-lasti 定论=落入收尾 handler+backfill 保护者+落点结构定理 |
| 24 | SENDTHR | send 非 None 值只改 CALL_INTRINSIC_1 弹掉什么；throw 走 resume_with_error 路由压栈干净传播（ve_is_input） |
| 25 | THRSI | stopiteration_error 三消息分支（PEP 479 锚）+同 handler 纯 co_flags 分野+agen PY_YIELD arg 是 wrapped value |
| 26 | YFCLS | yield-from 每值双事件流（外层 re-yield YIELD_VALUE@32 非 SEND 派发）+throw 递归绕过外层帧+close GeneratorExit 双形态 |

产品仓库 `<PROJECT_ROOT>` 未动（main=fbaebcf，批次期间零提交）。

## 第二十七批 GEYIELD（进行中——精确断点）

对象：except GeneratorExit 后 yield（RuntimeError "generator ignored GeneratorExit"）+ return 值对照 + raise-其它传播。已完成并验证：

1. **真值三面绿**：`diag-bc-ex-noninstr-01/py_geyield_truth_{geyield,geret,geraise}.py`，rb/stock diff 空 rc 0/0 stderr 0B。geyield COUNT 7（Y gey 10 1 / Y gey 38 2 / MSG generator ignored GeneratorExit / FROZEN False / SECOND None / FROZEN2 True）；geret COUNT 4（C None 静默）；geraise COUNT 4（VE boom 传播）。
2. **设计01 + 独立复审 round-1 passed**（0 major；1 minor R-GY-001 二次 close "无 handler 残留"措辞→实为 RERAISE-cleanup 区重抛+wrap 透传；2 info）。设计01 即权威（MULTIEV/SENDTHR 先例，无设计02）。
3. **probe `bc_ex_monitor_geyield_probe_01.c` 完成，scratch 三 worker 全绿**：geyield 40 / geret 38 / geraise 38 checks、seq_ok 1、compiler 34B 零 warning、stderr 全 0B。冻结 pin：geyield events [[0,10,1],[0,38,2]] + n1/re_msg_ok/frozen1/second_none/frozen2 全 1；geret [[1,10,1]] + n1/c_none/frozen1；geraise [[2,10,1]] + n1/ve_msg_ok/frozen1；共享 warn 0 / bitmap 16→0 / slot_low_intact 1 / children[1].mode 0。
4. 机制定论已闭：gen_close :412-421（retval 非 NULL→:419 DECREF 丢弃 yield 值→:420 RuntimeError）；geret 值 42 经 gen_send_ex :283 `_PyGen_SetStopIterationValue` → gen_close :423-425 clear 吞掉；geraise :428 同实例传播；二次 close :423-426 静默；**fast-path :397-407 行为级反证**（:399 读 op.code 恒 ≠1；若走早退则无注入无 except 无 Y@38 无 RuntimeError——实测全出现）。

**接续待办（从 runner 开始）**：`run_bc_ex_monitor_geyield_01.py`（镜像 `run_bc_ex_monitor_yfcls_01.py`：worker_modes=("geyield","geret","geraise")、executable `reno_bc_ex_monitor_geyield_probe_01.exe`、输出目录 `build-bc-03/bc-ex-monitor-geyield-01`、tools=runner+probe C+设计01+REVIEW-BC-EX-MONITOR-GEYIELD-DESIGN-01.json、字段名 run_gy_child/gy_mode、W1 frozen1 断言 ==1（语义"预期帧状态成立"：W1 挂起/W2W3 帧清）→ `make_main_review_gy_01.py` 生成 MAIN → 独立源复审（机械键差分权威重计）→ prepare/run → 结果独立复审 → 完整登记（STATUS/ATTEMPT/NEXT.md 本章扩全并移除"进行中"标记/append_state/记忆/scratch-gy-01 与 scratch_gy_probe_01.exe 清理/JSON 验证）。

本批坑（已修，勿重蹈）：①wmain memcpy `snapshot->imp` 笔误（非指针用 ->）；②W1 frozen1 断言方向反转（字段=f1==Py_False"帧仍挂起"）；③Edit 的 old_string 与多 worker 分支文本相似时会误插入错分支（本批 CDEBUG 曾误入 geraise 分支后还原）——改 probe 多分支文件时 old_string 须含分支独有锚文本；④多行 python -c 曾被 shell 包装器改写，续作时优先使用独立脚本并核对文件摘要。

## 剩余完整范围

NEXT.md 二十六章尾开放清单全量有效：委派内 close（gen_close_iter yf 分支+close_on_genexit）、coroutine/agen 的 ignored-GeneratorExit 消息变体、aclose/异步委派、非生成器 iterable 委派、多级链、gen_close depth==1 快速路径 :399 op.code 读（源码差异审计）、send 异常实例值、agen asend/athrow 全协议、__suppress_context__、RERAISE 0/2 模板族与 EXTENDED_ARG 落点、行首 branch 站点 LINE 层压制（无 fixture）、非 LINE/INSTRUCTION backward-jump de_instrument、EX C 面 !PyMethod_Check 分支、first/later、GC、COMPAT、物理预算；随后 D/native、owner/V2/selector、retirement/RESTORE、authority、六 toolchain/26cell、M/D/H、发行 ABI/许可及产品 H01-H06/H02/P06、条件 T15；P06 七项历史源身份仍缺（用户无备份）。

A/S1 既定选择继续作为接续背景。暂停期间以本交接 + General 工作包 NEXT.md/STATUS.json 为当前入口，用户明确恢复后从第二十七批 runner 断点接续。
