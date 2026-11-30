# 检索排序：阶段、不变量与验证方式

`reno/ask.py::retrieve()` 同时服务 `/api/search`（分页浏览）和 `/api/ask`（问答取材料）。排序改动会影响两者，所以下面这条流水线和它的不变量属于产品合同，不是实现细节。

## 流水线

| 阶段 | 代码 | 行为 |
|---|---|---|
| 1 | `_collect()` 的 `_match()` 短语分支 | 整句先按 FTS5 短语匹配；命中的前缀区 `hits[:phrase_count]` 保持精确优先 |
| 2 | `_collect()` 的 bigram 分支 | CJK 二元组 OR + ASCII 前缀，`ORDER BY rank`（bm25），最多 `k*2` 条 |
| 3 | `expand_synonyms()` | 命中不足 `k` 时用同义变体补，已在结果里的不重复添加 |
| 4 | `_subject_matches()` 精确主题 | `subject == 问题`（去尾问号、casefold）的原子插到短语区之后 |
| 5 | `_subject_matches()` 近似主题 | 只补 **一个** 原子：字集重合 ≥ `_MIN_SUBJECT_OVERLAP`（4）且位并行 LCS 通过 |
| 6 | `_rerank_by_subject()`（`RETRIEVAL_POLICY_VERSION` 5 起） | 短语区之后的原子按「自身 subject 与问题的 CJK bigram 重合数」稳定重排 |

最后 `selected = [atoms[aid] for aid in hits …][:k]`，不新增、不丢弃原子。

## 不变量（改排序时必须保持）

1. **`hits[0]` 永不被挤下去**：它是短语命中或 bm25 第一名，也是「精确回答」位置。`tests/test_product_retrieval.py::test_paraphrased_subject_can_add_a_missing_case_without_displacing_first_match` 守着原来那条近似主题补充的语义。
2. **短语区不参与重排**：`hits[:phrase_count]` 原样在前。
3. **已提升的原子保持在前**：第 4/5 阶段推上来的原子（`promoted`）排在其余原子之前，且彼此顺序不变。
4. **无 subject 不编造匹配**：`subject` 为空或非字符串的原子不加分，只按原次序排在后面。
5. **并列保持原序**：所有比较都以原索引收尾，排序稳定。

## 策略版本与缓存

`RETRIEVAL_POLICY_VERSION` 进答案缓存键（`ask.py` 的 `cache_key`）和执行标识；任何影响排序/取材料的改动都要 +1，否则旧答案会命中缓存。答案措辞变化才动 `ANSWER_POLICY_VERSION`。

## 验证方式

```powershell
# 相关套件（Windows 与 Ubuntu 都跑）
.venv\Scripts\python.exe -m pytest -q `
  tests/test_product_retrieval.py tests/test_product_question_evaluation.py `
  tests/test_enhancements.py tests/test_cloud_phase0.py tests/test_derivation_consumers.py

# 真实语料 A/B：只对副本跑，不打开原库
Copy-Item data\reno.db C:\rt\lib-copy\reno.db
$env:PYTHONPATH='E:\Mix\project\reno'
.venv\Scripts\python.exe data/qa-retrieval-20261130/probe_live_library.py C:\rt\lib-copy out.json

# 排序成本（合成库，自清理）
.venv\Scripts\python.exe data/qa-retrieval-20261130/measure_rerank_cost.py 6000
```

基准口径：2,000 原子 +1.0 ms、6,000 原子 +11.9 ms（k=全部原子；`/api/ask` 的 k=24 可忽略）。命中原子复用调用方传入的 `atoms_by_id` 里的 `subject`，只有映射外的 id 才回退查库。

## 已知边界

- 重排只认 **subject 的字面 bigram 重合**。`闭水试验怎么做` 这类问题在候选里没有 subject 与问题重合，重排无从下手，通用原子仍会留在第 3 位。
- 「无材料问题」靠 `_material_relevance()` 标 `weak`，不丢弃引用；词面阈值方案已被评测集否决（见 `data/qa-retrieval-20261130/CURRENT-STATUS-01.md` 第 7 节）。
- 再往前需要语义相似度或人工领域词表，不是再加一个词面阈值。
