# reno 阶段交接与暂停记录

记录日期为2026-11-15，时区UTC+08:00。用户要求完成本轮后暂停推进，更新交接文档并提供接续提示词。长期goal“按照方案推进执行”已返回paused，完整目标保持unit_complete=false。

## 当前入口

本轮原生源码、构建与运行证据位于General的`reno-owner-source-bridge-r1562`隔离工作包。完整本机交接为该包的`HANDOFF-2026-11-15.md`，当前执行入口为`NEXT.md`、`STATUS.json`和`HANDOFF-STATE-01.json`。

当前累计候选为`working-bc-ex-replacement-01`，共53份源码，runtime40份、native13份。累计25个阶段、1289项after身份、268笔逆向编辑，相对保留A2加配对官方输入有21个文件存在差异。最新绿色runtime为`build-bc-03`。

收尾本机HEAD和本地origin/main引用均为`2410a21700c071dce9afc56ff9aa06667d1536d7`，核对范围为本地引用。General隔离候选的交付状态与产品仓库提交状态分别记录。

## 本轮已核实结果

| 批次 | 实际结果 | 证据入口 |
| --- | --- | --- |
| BC03构建 | freeze/core各返回0，351编译项、40 overlay、768静态Code零role、六输出、27 frozen通过 | `build-bc-03/BUILD-VERIFICATION.json` |
| 正常启动 | 主解释器加三个OWN_GIL child，external READY4、根24、install4、注册关闭4，Finalize0 | `build-bc-03/bc-startup-03/RESULT.json` |
| EX同值写回 | 187项CHECK通过，两目标组实际pc63/gen35。对照epoch0，真实LocalsToFast使epoch0到2，来源FAILED空六根，原初始化成功，健康后继READY | `build-bc-03/bc-ex-callback-02/RESULT.json` |
| EX迭代异常及恢复 | 112项CHECK通过，同一RuntimeError及traceback身份、实际frameobject ownership-transfer、原API删除失败child和后继健康恢复通过，Finalize0 | `build-bc-03/bc-ex-error-01/RESULT.json` |

上述源码、实际输入、运行结果及对应当前入口均已完成主核和独立复审。EX错误批次的实际外部初始化状态为`external importer setup failed`，原stderr337B保留两个冻结frame、RuntimeError与完整PyStatus。其失败child由原API删除，健康child经历一次显式End。

累计候选的两项源码修正为installer常量索引fromlist2/level1，以及EX list到tuple自写回改用既有OperandEffect。前者依据配对frozen字节，后者依据实际epoch失配诊断并由真实回调回归验证。

EX callback source01首编因漏掉cleanup头的前置typedef返回2，worker未进入。source02增加owned_resume头后通过，原始失败和后查完整保留。EX错误设计修订01的_InitCore状态假设已由修订02纠正，实际外部阶段状态已实测。

## 恢复后的首项工作

工作包中的`BC-EX-ALLOCATION-FAILURE-DESIGN-01.md`目前为草稿，涉及原list iterator和三元素tuple两站分配失败。当前x64字节数48/64为源码推导值。该批独立设计复审、probe C、runner、实际输入和执行均待开展。

用户明确恢复后，从该草稿和已绿BC03接续，完成GC/freelist、allocator一次NULL及恢复、原MemoryError、失败子和健康恢复的真实验证。各绿色构建和probe回执按已有范围继承。

## 剩余完整范围

完整B/C调用、getter、descriptor/finder选择、monitor/reentry、first/later、其他frame/generator、ClearCore/Finalize、引用死亡、GC、COMPAT和物理预算继续开放。随后仍需D/native、nonNULL class delegation、owner/V2/selector、retirement/RESTORE、authority、六toolchain/26cell、M/D/H、发行ABI和许可，以及产品H01—H06/H02/P06及条件T15。P06七项历史源身份仍缺，用户已明确没有备份。

实测frame120B、localsplus offset112、FRAME_SPECIALS_SIZE14、activation12368B、edge288B、frame slot992B、origin320B、import_state1040B。既有UCRT缺_ctypes、Git归档身份和第三方许可缺项仍保留。

A/S1既定选择继续作为接续背景。用户在浙江绍兴，工序、防水品牌和型号尚未确定。暂停期间以本交接及General暂停状态为当前入口，用户明确恢复后再继续开发。
