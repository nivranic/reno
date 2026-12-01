# 运行成本与配额实证(开发期记录)

## 实测:智谱 Coding Plan 配额特性(2026-09-19 晚实测)

- **批处理会打穿配额**:20 视频批量(VLM 22帧/视频 + atomize 重试)连续跑约 40 分钟后,API 进入 429 限流,**恢复窗口 > 15 分钟**(停止所有调用后仍持续),推测为小时级 token/请求窗口。
- **结论:coding plan 适合两类负载**
  1. 开发与调试(交互式、间歇);
  2. 日常增量采集(每天几个~十几个视频的节奏);
  **不适合**:一次性全量回填(几百视频)。全量回填应分日执行,或改用按量付费 key。
- **缓解措施(已进代码)**:
  - `thinking.type=disabled`(结构化抽取不需要深思考;大幅降 token 与时延);
  - 429 指数退避 6/18/54s + 请求重建;
  - VLM 帧循环 pacing(每 5 帧歇 1s);
  - read timeout 按 max_tokens 缩放(非流式下 read 超时=总生成时长,实测深思考长输入可 >8 分钟);
  - 看护脚本 `scripts/quota_guardian.sh`(探测恢复自动续跑,分日回填的无人值守形态)。

## 单视频成本量级(推导值,非官方报价)

- VLM:22 帧 × (~500 视觉 in + ~120 out) ≈ 11K in + 2.6K out /视频
- atomize:timeline(~3-8K in)+ 原子 JSON(~1.5-3K out)/视频
- judge:候选对批次 ~2-6K in / 全库重跑
- 量级:每视频约 1-2 万 token 级 —— coding plan 月配额支撑**日常增量**充裕,支撑**全量回填几百视频**紧张(与上面结论一致)。

## 2026-12-01 决定:本机开发全部走 Coding Plan 的 GLM-5.3-Flash

- 按量付费(paas)额度为空:任何 paas 模型(旧默认 `glm-4.6v` / `glm-4-flash` 之类)调用会立刻 `HTTP 429 / code 1113 余额不足或无可用资源包`。
- 因此默认模型统一为 `GLM-5.3-Flash`(视觉、原子化、judge、ask、summary 回退),由 `reno/llm.py` 的路由发往 `/api/anthropic` 编码计划通道:
  - `vision()` 对 `glm-5.3*` 使用 anthropic image block;其他模型仍走 paas;
  - 1113 这类错误不再指数退避重试(以前白等 6+18+54 秒)。
- 本机 `config.local.json` 的 `atomize_model` / `judge_models` 为 `GLM-5.3-FlashX`,`vlm_model` 为 `GLM-5.3-Flash`,`vlm_enabled` 仍为 `false`(要跑 VLM 需显式打开)。
- 这些不变量由 `tests/test_model_routing_policy.py` 守住:默认模型必须全部是 `glm-5.3*`。
- 复核过的真实调用:视觉 2.99 秒返回 JSON、atomize 7.9 秒产出 4 条原子、`/api/ask` 返回带分歧说明的结构化答案。
