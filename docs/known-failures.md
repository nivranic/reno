# 已知失败与豁免

本文件登记"在特定机器条件下会失败、但已确认不是产品缺陷"的用例。登记不等于隐藏：
默认运行行为不变，失败仍然红。只有明确需要在一台慢机器上跑全量时，才按下面的命令排除单项。

## 1. `tests/test_sync_source_control_scheduler2.py::test_three_actual_negative_predecessors_then_readmit_reopens_current_view[admitted_resume_double]`

- **现象**：Windows 上偶发 `SYNC_SOURCE_AUTHORITY_DEADLINE_LIMIT`。首次失败阶段不固定：出现过 controls 创建的第二次生产者核验、`budget_defer` 的 `observe_readonly` 入口、readmit 发布的核验、捕获 `verify_source`、以及写事务提交回调；耗时随主机负载在 180～440 秒之间浮动。
- **判定为环境敏感的实测依据**（详见 `data/t16-admitted-resume-double-20261130/CURRENT-STATUS-01.md` 与 `data/qa-retrieval-20261130/CURRENT-STATUS-01.md`）：
  - 同一源码在安静主机上连续跑过整文件 3 passed（439.47 s / 437.10 s），换到另一时段即失败；
  - 方向 D（降低单次核验常数成本）实测只省 0.76～1.24 秒，与 6.96～10.67 秒的窗口方差同量级，无法让用例稳定通过；
  - 单一稳定触发点不存在：失败位置随负载迁移，说明是共享 `publish` 的绝对耗时超限，而不是某条固定分支的逻辑错误。
- **未改动**：10 秒期限 `DEADLINE_SECONDS`、两处物理锁核验、测试正文，均保持原样。
- **判定**：登记为 **Windows 记录增长/负载敏感** 的已知失败。它仍然是一张待办，不是豁免通过的绿。
- **推荐跑法**（安静窗口、独立临时库、独立目录）：

  ```powershell
  $root = Join-Path ([IO.Path]::GetTempPath()) ("reno-t16-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
  New-Item -ItemType Directory -Force -Path $root | Out-Null
  .\.venv\Scripts\python.exe -m pytest -q --basetemp $root `
    'tests/test_sync_source_control_scheduler2.py::test_three_actual_negative_predecessors_then_readmit_reopens_current_view[admitted_resume_double]'
  ```

- **慢机器上跑全量时的排除方式**（显式、逐次、不写进配置）：

  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q --deselect 'tests/test_sync_source_control_scheduler2.py::test_three_actual_negative_predecessors_then_readmit_reopens_current_view[admitted_resume_double]'
  ```

- **关闭条件**：把单次 `publish` 的核验成本降到与记录数增长无关（例如按批次压缩核验次数并给出不变量证明），并在安静与有负载两种窗口下各自跑通；届时删除本条。
