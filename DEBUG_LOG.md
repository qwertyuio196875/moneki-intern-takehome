# 第一轮调试记录

## 起点与结论

- 初始评测：`7.00 / 22.00`（metrics 2/6、retrieval 5/15、health 0/1）。
- 最终评测：`22.00 / 22.00`（metrics 6/6、retrieval 15/15、health 1/1）。
- 两轮报告都是本地产物，写到 `.eval-output/`，不提交；`eval/` 目录保持原样。
- 公共题库、数据、知识库和 `eval/` 全程未改。所有数字都来自重建后的 SQLite/索引，没有写死答案。
- 把 `starter/HANDOVER.md` 的可信说法当作待验证假设：它的「95% 命中率、测试全绿、三种格式都支持、缓存可直接用」四项里只有「测试全绿」字面成立——因为测试夹具把检索整个替换掉了。
- 红测试先提交：`902fdd2` 引入 6 条；中文检索再补 2 条于 `d4ea3c7`。每个修复都单独 commit。

## 问题 1：清洗把共用 order_id 的多商品行误删

- **现象**：重建后 `valid_sales_rows=17839`，健康检查期望 `18168`；`6_duplicate_row=429`，比应有剔除数多出 91 行。
- **关键输出**（基线重建）：

  ```text
  removed {1_unparseable_date:8, 2_empty_amount:150, 3_qty_le_zero:30,
           4_store_not_in_stores:10, 5_product_not_in_products:40, 6_duplicate_row:429}
  kept_rows 17839、kept_sales_rows 17802、kept_refund_rows 37
  ```

- **假设**：去重键写错了，不是按 KB-001 §3.6 的七个规范化字段。
- **猜错并排除**：先怀疑源数据真有 429 条重复、或退款行被口径剔除。看 `cleaning_report.removed` 分项后排除：前五类剔除数都很小且稳定，异常集中在 `6_duplicate_row`；`18506 - 18168 = 338` 才是应有剔除总数，429 明显偏大，说明是代码多删。
- **验证实验**：读 `starter/kbqa/cleaning.py:142-147`，原代码 `if order_id in seen` / `seen.add(order_id)`；构造同订单 P01/P02/重复 P01 三行，只有前两行应保留。
- **根因**：用 `order_id` 当唯一键，没用已经算好的 `key`（order_id、日期、门店、商品、数量、金额、支付方式）。位置：`starter/kbqa/cleaning.py:142-147`（修复前）。
- **修复 commit**：`d32adc9`。
- **回归测试（修复前是红的）**：`starter/tests/test_regression.py::test_duplicate_key_uses_all_seven_fields`。在 `902fdd2` 上断言 `len(kept) == 2` 失败，实际只剩 1 行（`assert len(kept) == 2, kept`）。修复后 `6_duplicate_row` 从 429 降到 100，`kept_rows=18168`。

## 问题 2：summary 指标仍按已废止的 v2 口径算

- **现象**：M01 六月 `net=156082`（期望 157717）、`refund=0`（期望 711）、`orders=4279`（期望 4286）、`qty=6500`（期望 6572）、`aov=36.48`（期望 36.8）；M02/M03 同向偏差。
- **关键输出**（基线评测报告）：

  ```text
  M01 六月 net 156082 / 157717, refund 0 / 711, orders 4279 / 4286,
       qty 6500 / 6572, aov 36.48 / 36.8
  M02 S02 七月 refund 0 / 214, orders 882 / 883
  ```

- **假设**：SQL 把退款行排除了，订单数也不是 distinct order_id。
- **猜错并排除**：KB-001 特地强调日期 `DD-MM-YYYY` 是日在前，先怀疑日期解析错位导致统计窗口偏移。排除依据：M01/M02/M03 的 net 都只是少了约等于退款金额的差，且 `refund` 一律为 0、`orders` 偏大 —— 这是口径问题不是窗口错位。
- **验证实验**：读 `starter/kbqa/tools.py:87-114`，原 SQL 有 `AND is_refund = 0`、`refund_cents` 硬编码 0、`orders = COUNT(*)`、`qty = SUM(qty)`；docstring 还写着「客单价 = 营业额 ÷ 明细行数」。
- **根因**：实现停留在 KB-002（v2），而 KB-001（v3）要求净营业额含退款、退款金额取绝对值、有效订单数按销售行 distinct order_id、销量减退款 qty。位置：`starter/kbqa/tools.py:87-114`（修复前）。
- **修复 commit**：`28ab3f7`。
- **回归测试（修复前是红的）**：`test_summary_uses_v3_metric_definition`（1000/-200/500 分三行，期望 net 13.0、refund 2.0、orders 2、qty 2、aov 6.5）。在 `902fdd2` 上第一条断言即 `assert 15.0 == 13.0` 失败；其余实际值为 refund 0.0、orders 3、qty 3、aov 5.0。修复后六月实测与金标逐项一致。

## 问题 3：只索引 Markdown，txt/html 文档全部漏掉

- **现象**：基线只索引 25 篇文档；R03（KB-062 .txt）、R05（KB-061 .html）、R04（KB-022 .txt）缺金标。
- **关键输出**（基线重建）：

  ```text
  索引完成：25 篇文档，25 个片段，缓存键 8651fac326e2
  告警：跳过没有 KB 编号的文件：README.md
  ```

- **假设**：后缀白名单太窄。
- **猜错并排除**：先怀疑 txt/html 编码解码失败（中文可能是 gb18030）。排除依据：`loader.load_document` 已有 utf-8 → gb18030 回退，且 `_VisibleText` 能抽 html 正文；文件确实存在于知识库，只是从没进入 `load_knowledge_base` 的候选列表。
- **验证实验**：`starter/kbqa/loader.py:13` 原为 `SUPPORTED_SUFFIXES = {".md", ".markdown"}`。
- **根因**：白名单没覆盖知识库实际使用的三种格式，HANDOVER 的「三种格式都支持」与代码不符。位置：`starter/kbqa/loader.py:13`（修复前）。
- **修复 commit**：`33d90ba`。
- **回归测试（修复前是红的）**：`test_all_supported_formats_are_indexed`（临时 KB-901.txt、KB-902.html）。在 `902fdd2` 上 `assert {"KB-901","KB-902"} <= doc_ids` 失败，两者都不在集合里。修复后索引 35 篇文档。

## 问题 4：每篇文档只保留第一个 chunk

- **现象**：基线 `kb_chunks=25`，与 25 篇文档一一对应，长文档后半段永远搜不到。
- **关键输出**：

  ```text
  基线：25 篇文档 / 25 个 chunk
  修复后：35 篇文档 / 186 个 chunk，KB-001 的 chunk 数 > 1
  ```

- **假设**：建索引时把 chunk 按 doc_id 去重了。
- **猜错并排除**：先怀疑 `chunker.MAX_CHARS=420` 太大，文档根本没被切开。排除依据：读 `starter/kbqa/chunker.py` 确认 `chunk_document` 会 emit 多块且不丢尾块；问题在索引侧。
- **验证实验**：`starter/kbqa/index.py:161` 原为 `chunks = list({chunk.doc_id: chunk for chunk in chunk_documents(documents)}.values())`。
- **根因**：dict 推导按 doc_id 覆盖，等于只取第一篇 chunk。位置：`starter/kbqa/index.py:161`（修复前）。
- **修复 commit**：`33d90ba`。
- **回归测试（修复前是红的）**：`test_every_chunk_of_a_document_is_indexed`（KB-001 的 chunk 数 > 1）。在 `902fdd2` 上 `len(index.chunks_of("KB-001"))` 为 1，断言失败。修复后 186 个 chunk。

## 问题 5：缓存键不含知识库内容，rebuild 还吃旧缓存

- **现象**：改了知识库内容后 `index_key` 仍是 `8651fac326e2`，服务继续拿旧索引；契约 §5 要求索引感知知识库变化。
- **关键输出**（`starter/tests/test_regression.py` 的临时 KB-903.md 实验）：

  ```text
  改内容前 first.key = 8651fac326e2
  改内容后 content_key(kb) == first.key   # 红
  修复后 content_key(kb) != first.key，重载拿到「新内容」
  ```

- **假设**：缓存键只哈希版本号，且 `make rebuild` 没强制重建。
- **猜错并排除**：HANDOVER 说 `.cache/index.json` 已提交以便 clone 直接起服务，先怀疑只是被人改了缓存文件。排除依据：改 KB 文件内容后 key 完全不变，说明不是缓存陈旧，而是键的定义根本没包含内容。
- **验证实验**：`starter/kbqa/index.py:23-27` 原 `content_key(kb_dir)` 只把三个版本号拼起来哈希；`starter/kbqa/rebuild.py:22` 原 `load_index(settings.kb_dir, settings.index_path)` 没传 `rebuild=True`。
- **根因**：缓存键与内容脱钩，重建命令又走缓存命中分支。位置：`starter/kbqa/index.py:23-27`、`starter/kbqa/rebuild.py:22`（修复前）。
- **修复 commit**：`33d90ba`（内容键）+ `f993a3e`（rebuild 强制重建）。
- **回归测试（修复前是红的）**：`test_index_cache_invalidates_when_kb_content_changes`。在 `902fdd2` 上 `assert content_key(kb) != first.key` 失败，两个 key 相等。修复后 key 随字节变化。

## 问题 6：健康检查把目录说明文件算成 KB 文档

- **现象**：N01 期望 `kb_docs=35`，实际 `36`；多出来的正是 `knowledge_base/README.md`（无 KB 编号，重建时已告警跳过）。
- **关键输出**（中间一次评测的 health 快照）：

  ```json
  {"kb_docs": 36, "kb_chunks": 186, "valid_sales_rows": 18168, "index_key": "3e4569f219ea"}
  ```

  ```text
  ❌ expect.kb_docs：期望 35，实际 36
  ```

- **假设**：health 直接数目录里的文件，而不是数真正进索引的文档。
- **猜错并排除**：先把 36/35 归因到问题 3 的 txt/html 没进索引。排除依据：修完格式后索引已是 35 篇文档，health 仍报 36；多出来的 1 正好是 `README.md`，而重建日志已经把它当「无 KB 编号」跳过。
- **验证实验**：`starter/kbqa/service.py:70` 原为 `sum(1 for path in self.settings.kb_dir.rglob("*") if path.is_file())`。
- **根因**：计数口径与索引口径不一致。位置：`starter/kbqa/service.py:70`（修复前）。
- **修复 commit**：`f993a3e`。
- **回归测试（修复前是红的）**：`test_health_counts_indexed_documents_only`。在 `f993a3e^` 的 `service.py` 上重跑该测试，结果是 `assert 0 == 1`（旧 health 对 `/nonexistent` 数出 0，期望索引里的 1 篇）；修复后 `1 passed`。公开评测 N01 同时给出 `36 != 35` 的端到端红证据。

## 问题 7：中文查询整句当成一个 token

- **现象**：R01/R04/R05/R13/R15 返回 5 条 `score=0` 的 padded 结果。
- **关键输出**（debug 脚本打印 `retriever.search`）：

  ```text
  hits  [('KB-001', 0.0, True), ('KB-003', 0.0, True), ('KB-062', 0.0, True),
         ('KB-020', 0.0, True), ('KB-021', 0.0, True)]
  terms ['外卖订单多久内可以申请退款']
  expansions []
  ```

- **假设**：分词只按空白切，中文没有词边界，BM25 无法命中中文文档。
- **猜错并排除**：先怀疑 top_k 补齐逻辑把 padded 结果塞进前 5，或 `_eligible` 把金标文档过滤掉了。排除依据：`filtered` 里只有 KB-002/KB-010/KB-012 三条废止版本，金标文档都不在其中；`score=0` 且 `terms` 是整句，说明根本没命中而不是被过滤。
- **验证实验**：`starter/kbqa/tokenizer.py:20-22` 原 `return normalise(text).split()`。
- **根因**：tokenizer 不支持 CJK；英文/数字查询碰巧能过，中文全军覆没。位置：`starter/kbqa/tokenizer.py:20-22`（修复前）。
- **修复 commit**：`d4ea3c7`。
- **回归测试（修复前是红的）**：`test_chinese_query_is_tokenized`。在 `d4ea3c7` 修复前实测失败：

  ```text
  AssertionError: assert '外卖' in ['外卖订单多久内可以申请退款']
  ```

  修复后输出单字 + 相邻二字词，`外卖`、`退款` 都在 tokens 里，R01/R04/R05/R13/R15 全绿。

## 问题 8：别名把通用英文词当成整个对象，且英文别名部分命中就算数

- **现象**：R11「冷萃乌龙茶首月的目标销量是多少」期望 KB-028，实际 top-5 是 KB-022/KB-052/KB-040/KB-023/KB-003；KB-022 是三文鱼供应商英文邮件。
- **关键输出**（debug 脚本打印分数）：

  ```text
  KB-022 raw 18.59 / concept 18.07
  KB-028 raw  7.54 / concept  5.04
  top-5: KB-022, KB-052, KB-040, KB-023, KB-003
  ```

- **假设**：英文邮件里的 `cold`（cold chain）被别名词典当成了 `Cold Brew Oolong` 的缩写，往块里注入了「冷萃乌龙茶」；同时 `Cold Brew Oolong` 只命中 `cold` 也拿高分。
- **猜错并排除**：先怀疑 KB-028 的目标数字被切到了另一个 chunk（问题 4 的残留）。排除依据：直接读 KB-028，第 25 行「首月（8 月 1 日至 8 月 31 日）全门店合计目标销量 900 杯」就在同一个块里；分数低不是没切到，而是被别名误加权。
- **验证实验**：`aliases.distinctive_tokens()` 原阈值 `len(token) >= 4` 把 `cold` 收成了只属于冷萃乌龙茶的独有英文词；`retriever._concept_scores` 对 `Cold Brew Oolong` 的三个词按 OR 计分。
- **根因**：`starter/kbqa/aliases.py:106` 阈值过松；`starter/kbqa/retriever.py:181-192` 对多词英文别名按 OR 计分，单个通用词就能误导排序。
- **修复 commit**：`d4ea3c7`。
- **回归测试（修复前是红的）**：`test_chinese_alias_query_finds_chinese_document`（要求 KB-028 进 top-5）。修复前实测失败：

  ```text
  AssertionError: assert 'KB-028' in ['KB-022', 'KB-052', 'KB-040', 'KB-023', 'KB-003']
  ```

  修复后别名独有词阈值提到 5（排除 `cold`/`brew`），且多词英文别名必须整组落在同一 chunk，R11 全绿。

## 测试夹具本身的问题

- **现象**：基线 `pytest tests -q` 是 17 passed，但检索题大面积失败。
- **假设**：测试没测到真实检索。
- **猜错并排除**：先怀疑检索算法本身全坏、任何查询都不该过。排除依据：公开评测仍有 5 道检索题通过，说明检索不是完全不工作；继续读测试才发现 `client` 夹具根本没走真实索引。
- **关键输出**：

  ```text
  基线：17 passed（但 retrieval 5/15）
  夹具移除并补测试后：25 passed、retrieval 15/15
  ```

- **验证实验**：`starter/tests/conftest.py` 原把 `retriever_module.Retriever.search` 整体替换成固定 KB-013 命中，`test_retrieve_ok` 只断言列表非空。
- **根因**：`starter/tests/conftest.py:21-50` 的 `client` 夹具替换了真实检索；测试只断言字段存在，不校验命中文档，所以检索坏了也全绿。
- **修复 commit**：`33d90ba`（删掉 `fake_search`/`FAKE_TEXT`，client 走真实检索）。
- **回归测试（修复前是红的）**：没有单独的「夹具测试」，证据是移除夹具后 `test_chinese_query_is_tokenized`、`test_chinese_alias_query_finds_chinese_document` 立即变红；基线 `17 passed` 与 `retrieval 5/15` 的对照说明原测试确实在掩盖失败。
- **回归**：夹具移除后，`test_chinese_query_is_tokenized`、`test_chinese_alias_query_finds_chinese_document` 才真正变红并驱动修复；最终 25 passed。

## 我自己拍板的地方与理由

- **只做第一轮**：题目分两轮，第二轮要等面试官反馈和另一份数据；这一轮先把可交付物做完整，不提前猜第二轮。
- **在 starter 上修而不是重写**：README 说重写也要交 starter 的根因分析，直接在原代码上改更容易把「现象→根因→修复」对应到具体文件行。
- **以 KB-001 v3 为准，KB-002 旧术语标为已废止别名**：KB-001 写明生效日期并取代旧版；别名只用于检索理解，不改数据库值。
- **测试夹具必须测真实检索**：基线 17 passed 却只有 5/15 检索题对，说明原夹具把 `Retriever.search` 替换掉了；不拆掉夹具，后面所有检索修复都无法证伪。
- **先红后绿、每个根因一个 commit**：题目要求按过程分次提交，且红测试是修复前确实坏掉的证据。
- **评测报告写到 `.eval-output/`**：硬性要求禁止改动 `eval/`，而脚本支持 `--out` 指到任意目录，所以把报告移出 `eval/`，避免新增文件也算改动。

## 怎么确认修好了

- **单元层**：10 条针对根因的回归测试，修复前红、修复后绿；全套 `27 passed`。
- **接口层**：四个目标接口由 `eval/run_eval.py` 黑盒跑，最终 `22 / 22`（metrics 6/6、retrieval 15/15、health 1/1）。
- **重建层**：从原始 `data/` 和 `knowledge_base/` 跑 `kbqa.rebuild`，得到 18168 有效销售行、35 篇文档、186 个 chunk；所有指标数字都从 SQLite 计算，没有写死答案。
- **反向检查**：`git diff -- eval data knowledge_base` 为空，三个受保护目录没有被改动；`.eval-output/` 被 `.gitignore` 忽略，不会随仓库交出去。

## 从反馈里学到了什么

- 面试官的正式反馈要到第二轮才给，这一轮没有收到；下面是从公开评测、红测试和交接文档反转里学到的：
  1. **测试全绿不等于服务正确**：`conftest.py` 把检索换成固定命中，掩盖了多个检索根因。
  2. **交接文档不能当事实**：`HANDOVER.md` 的「95% 命中率、三种格式都支持、缓存可直接用」都被评测或代码推翻。
  3. **分数会互相遮挡**：修完清洗、指标、索引后检索仍卡在 9/15，继续拆开打分才发现中文分词和别名误判这两个更深的根因。

## AI 用法

### 用了什么

- OpenCode / Hy4 flash：主工作环境，读代码、改文件、写测试、起草文档、跑评测；所有改动和提交都在 OpenCode 会话里完成。
- Matt Pocock 工程技能链：`setup-matt-pocock-skills` 建立 issue tracker / 分诊标签 / 领域文档约定；`grill-with-docs`（内部调用 `grilling` 和 `domain-modeling`）把任务转成有边界的共识；`to-spec` 发布规格 issue #1；`to-tickets` 拆成 #3–#7；`ask-matt` 决定逐张实施；并按 `GLOSSARY-FORMAT.md` 写了根目录 `GLOSSARY.md`。
- OpenCode 的 `/tdd`、`/code-review`：`/implement` 技能未安装，改用这两个技能执行红→绿和逐提交审查。
- `uv` 建 venv 并装依赖；`.venv/Scripts/python.exe` 跑 `kbqa.rebuild`、`pytest`、`uvicorn`。
- `eval/run_eval.py` 跑公开评测并生成 `report.md` / `report.json`。
- `gh` CLI：建 public 仓库、发规格 issue #1、拆 #3–#7、按完成关闭工单。
- 临时 debug 脚本（放在 `C:\Users\33569\AppData\Local\Temp\opencode\`）：打印 `retriever.search` 的 terms/expansions/hits 分数，定位问题 7 和 8。

### AI 给过的错误诊断，以及怎么发现不对

1. **「检索题失败是 top_k 补齐逻辑把 padded 结果塞进前 5」**：debug 显示这些题的 `score=0`，`terms` 是整句中文，补齐只是症状；真正根因是 tokenizer 不切中文。
2. **「health 的 36/35 是 txt/html 没进索引造成的」**：修完格式后索引已是 35 篇，health 仍报 36；多出的 1 个是 `README.md`，才是真正原因。
3. **「R11 是 chunk 切开后目标数字落到另一块」**：直接读 KB-028，目标数字就在同一个 chunk；进一步看分数才发现 `cold` 被别名误判。

### 人的判断

- 只做第一轮；在 starter 上修；以 KB-001 v3 为准，KB-002 旧术语记为已废止别名。
- 测试夹具必须真实；先红后绿；每个根因一个 commit。
- AI 写了 8 条回归测试和文档草稿，但判断由人拍板；没有让 AI 读 `eval/` 的答案文件来反推数字，所有实现数字都来自重建后的数据库计算。

---

# 第二轮调试记录

## 起点与结论

- 考官反馈：公开题 `22/22`；换数据和知识库复测 `28/29`；第三份材料 42 题中基础 `32/34`、进阶 `0/8`。
- 六类没过的情形：营业时间检索、GBK 导出 `.txt`、中英混写调价查询、金额为 0 的明细、头部 `doc_id` 与文件名冲突、按查询时点取历史版本。
- 本地处理：每类先构造最小用例写红测试，再改代码。最终 `pytest tests -q` 为 `32 passed`；公开题 `22/22`；重建得到 `35` 篇文档、`186` 个 chunk、`18168` 条有效销售行。
- 未修改 `eval/`、`data/`、`knowledge_base/`；没有把文档编号、日期或金额写死在代码里，金标编号只出现在验收测试的断言里。

## 问题 1：营业时间问句没有时段意图，KB-062 掉到第 12 名

- **现象**：检索「汤面店周六晚上几点关门」，前 5 条是 `KB-030/040/023/053/016`；唯一写明「每周五、周六延长营业至 23:00」的 `KB-062` 排第 12（5.04 分，第 5 名 7.81）。
- **复现方式**：真实 `knowledge_base/` 建索引后跑 `test_hours_query_finds_late_hours_rule`；红测试 commit `22f39ca`。
- **关键输出（修复前）**：

  ```text
  AssertionError: assert 'KB-062' in ['KB-030', 'KB-040', 'KB-023', 'KB-053', 'KB-016']
  ```

- **假设与排除**：先试文档级加权——文档正文含「营业时间」就乘 1.6。排除依据：`KB-016`（排班制度）、`KB-042`（营业时间总表）、`KB-029`（例会纪要）都含「营业时间」四个字，一起被抬高，`KB-062` 反而掉到 6~8 名。「营业时间」在这里是栏目名，不是时段信号，加权必须落到片段级并把它从信号词里剔除。
- **根因**：`starter/kbqa/retriever.py` 的打分只有词面重叠、文档先验和门店/时间窗乘子，没有「问的是开门/关门时间」的意图；`KB-062` 用的「营业至、23:00」与问句「几点关门」词面重叠很弱。
- **修复**：`starter/kbqa/retriever.py:24-28` 增加 `HOURS_WORDS`、`HOURS_RULE_WORDS`（不含「营业时间」）和 `HOURS_BOOST = 1.6`；查询命中意图且片段含「几点/关门/开门/打烊/营业到/营业至」时，对该片段总分乘 1.6。只改排序，不改文本、条数，也没有 `KB-062` 特判。
- **修复 commit**：`425c28b`。
- **回归测试（修复前是红的）**：`test_hours_query_finds_late_hours_rule`；修复后目标查询的前 5 为 `KB-030, KB-060, KB-062(第 3), KB-053, KB-003`，全套 `31 passed`（合并 #10 后）。

## 问题 2：GBK 导出的 `.txt` 被 UTF-8 误读成乱码

- **现象**：新增的 `KB-072` 夜间值班交接 `.txt` 没有返回；正文在索引里是整屏欧洲文字乱码。
- **复现方式**：构造 GBK 字节 `raw = "一业为也些位住值停元全夜要".encode("gbk")`，先按 UTF-8 解——不抛异常，且解出来没有一个汉字。

  ```python
  raw.decode("utf-8")   # 成功，但得到乱码；旧 decode_bytes 直接返回这一份
  ```

- **关键输出（修复前）**：

  ```text
  AssertionError: assert '一业为也些位住值停元全夜要' in doc.text
  实际 doc.text 开头是 '# \u0363\u05b9\u04ea…'
  ```

- **假设与排除**：先怀疑「GBK 文件根本解不开，走 T6 回退即可」。排除依据：这些 GBK 字节碰巧全是合法 UTF-8 双字节序列（GBK 首字节落在 `C2-DF`、次字节落在 `80-BF`），`raw.decode("utf-8")` 成功，旧实现的「先试 UTF-8」反而永远命中错误分支。
- **根因**：`starter/kbqa/loader.py` 旧 `decode_bytes`（修复前 129-137 行）只要 UTF-8 能解就返回，不校验解出的是不是像正文的文字。
- **修复**：`starter/kbqa/loader.py:133-170` 在 UTF-8 成功后补试 GB18030；仅当 UTF-8 结果无汉字、GB18030 结果汉字不少于 `_MIN_CJK_FOR_GBK = 3` 时改判并记告警。正常 UTF-8 中文和纯 ASCII 不受影响；知识库 35 篇逐篇对比修复前后解码结果零差异。
- **修复 commit**：`bba2e1b`。
- **回归测试（修复前是红的）**：`test_gbk_bytes_that_are_valid_utf8_are_indexed`；检索断言用 `result.ranked`，避免 padded 补位造成假绿。修复后全套 `27 passed`（合并前）。

## 问题 3：中英混写查询粘成一个 token

- **现象**：查询「牛肉poke七月调价到多少」的检索词是 `['牛', '肉', '牛肉', 'poke七月调价到多少']`，`KB-025`（7 月调价通知）进不了前 5。
- **复现方式**：`pytest tests/test_regression.py::test_mixed_chinese_english_query_is_tokenized tests/test_regression.py::test_mixed_query_finds_price_notice -q`；红测试 commit `d3ca3f9`。
- **关键输出（修复前）**：

  ```text
  AssertionError: assert 'KB-025' in ['KB-003', 'KB-031', 'KB-040', 'KB-041', 'KB-023']
  ```

- **假设与排除**：先怀疑 top_k 补齐或 padded 结果挤掉真命中。排除依据：`tokenize` 的输出里 `poke七月调价到多少` 本身就是一个混合 token，`poke` 和 `七月` 都没成为独立检索词，BM25 根本没有机会命中。
- **根因**：`starter/kbqa/tokenizer.py:24`（修复前）的正则是 `[\u3400-\u9fff]+|\S+`，`\S+` 兜底把「英文 + 紧跟的中文」整段吞成一个 token。问题 7 只修了纯中文段，没管中英连写。
- **修复**：`starter/kbqa/tokenizer.py:21-30` 改为 CJK 连续段 + `[A-Za-z0-9]+` 连续段；`TOKENIZER_VERSION` 升到 `tok-4`，索引缓存随分词规则自动失效。
- **修复 commit**：`cd56a4a`。
- **回归测试（修复前是红的）**：`test_mixed_chinese_english_query_is_tokenized`（断言 `poke`、`七月` 成词、`poke七月` 不成词）、`test_mixed_query_finds_price_notice`（真实建索引 + 检索，`KB-025` 进前 5）。修复后全套 `27 passed`。

## 问题 4：金额为 0 的明细被当成销售行

- **现象**：`amount` 为 `0.00`、`¥0.00` 或 `0` 的明细没有在清洗阶段剔除；健康检查的 `valid_sales_rows`、汇总的订单数和销量、按天指标都把它们算进去，只有零金额明细的日期还会返回 `aov=0` 而不是 `null`。
- **复现方式**：构造 4 行明细，前 3 行金额分别是 `0.00`、`¥0.00`、`0`，第 4 行 `¥12.00`；调用 `clean_rows`，断言 `removed["7_zero_amount"] == 3`、只保留第 4 行。
- **关键输出（修复前）**：

  ```text
  KeyError: '7_zero_amount'
  ```

- **假设与排除**：先怀疑金额解析把 `¥0.00` 当成无法解析而落到空金额分支。排除依据：`parse_amount("¥0.00")` 正常返回 0；`clean_rows` 保留了这些行并继续给它们加 `is_refund=0`，所以问题不是解析失败，而是缺少「零金额既不是销售行也不是退款行」的规则。
- **根因**：`starter/kbqa/cleaning.py` 的 `REMOVAL_REASONS` 只有六类，`clean_rows` 在金额解析后没有检查 `cents == 0`；零金额行被默认当成销售行。
- **修复**：`starter/kbqa/cleaning.py:29` 增加 `7_zero_amount`；`clean_rows` 在重复行判断之前执行 `if cents == 0: report.removed["7_zero_amount"] += 1; continue`（修复后 `cleaning.py:130-132`）。
- **修复 commit**：`1f26184`。
- **回归测试（修复前是红的）**：`test_zero_amount_rows_are_removed`，构造 3 条零金额行和 1 条正常行，断言 `removed["7_zero_amount"] == 3` 且只保留正常行；修复后全套 `26 passed`。

## 问题 5：头部 `doc_id` 覆盖了文件名编号

- **现象**：`KB-074_notice.md` 文件名编号正确，文件头却写着 `doc_id: KB-047`；入库后返回的 `doc_id` 是 `KB-047`，应为 `KB-074`。
- **复现方式**：在临时目录写 `KB-074_notice.md`，front matter 写 `doc_id: KB-047`，调用 `load_document(...)`。
- **关键输出（修复前）**：

  ```text
  AssertionError: assert 'KB-047' == 'KB-074'
  ```

- **假设与排除**：先怀疑加载器完全忽略头部，或文件名匹配失败。排除依据：`_DOC_ID` 能匹配 `KB-074`，但 `load_document` 的取值顺序是 `meta.get("doc_id") or 文件名编号`，头部优先；契约开头写的是「`doc_id` 指知识库文件名开头的编号」。
- **根因**：`starter/kbqa/loader.py` 旧 `load_document`（修复前 239-240 行）把头部 `doc_id` 放在文件名编号之前。
- **修复**：`starter/kbqa/loader.py:265-279` 改为文件名编号优先，头部 `doc_id` 只在文件名没有编号时兜底；两者不一致追加告警。
- **修复 commit**：`bba2e1b`。
- **回归测试（修复前是红的）**：`test_doc_id_from_filename_when_header_disagrees`；同时保留原先「无编号文件跳过」的行为。

## 问题 6：查询写明时间点，却拿不到当时有效的那一版

- **现象**：「2026年5月的时候外卖订单的退款期限是多久」应返回 `KB-012`，「2026年6月的时候充500送多少」应返回 `KB-010`，「今年7月」应返回 `KB-013`；修复前这些查询拿不到对应版本。
- **复现方式**：`pytest tests/test_regression.py::test_query_date_selects_version_in_force -q`；红测试 commit `d63992c`。
- **关键输出（修复前）**：

  ```text
  AssertionError: assert 'KB-012' in ['KB-001', 'KB-003', 'KB-062', 'KB-020', 'KB-021']
  ```

- **假设与排除**：
  - 怀疑 `KB-012/KB-010/KB-013` 的索引元数据不对。排除：直接读三份 front-matter，生效/废止链都对（`KB-012` 2025-10-01 起、被 2026-06-15 生效的 `KB-013` 取代；`KB-010` 2026-01-01 起、被 2026-07-01 生效的 `KB-011` 取代）。
  - 怀疑 `_eligible` 把金标挡了。排除：debug 脚本显示 `KB-012` 在索引内、6 个 chunk、不在 `filtered` 名单，但 raw 分数是空列表——根本没命中，不是被过滤。
- **根因**：`starter/kbqa/retriever.py` 的 `search()`（修复前 244 行起）只用构造时的 `today` 作 `as_of`，查询里写明的年月没有参与版本过滤；这类带年份的问句也不命中 `wants_historical` 的关键词表。
- **修复**：`starter/kbqa/entities.py:283-306` 新增 `parsed_as_of(text, today)`，解析 `YYYY年M月[D日]` 和 `今年M月`，日期默认取 1 号；`starter/kbqa/retriever.py:263-269` 在查询写明时点时以它作为 `as_of` 并强制 `historical=False`，让 `_eligible` 正常按 `effective_from`/`superseded_by` 过滤。没有显式日期时保留原来的 `wants_historical` 绕过行为。
- **修复 commit**：`5320dcf`。
- **回归测试（修复前是红的）**：`test_query_date_selects_version_in_force`，三问分别断言 `KB-012`、`KB-010`、`KB-013` 进前 5。修复后全套 `32 passed`（合并 #10/#11/#12 后）。

## 怎么确认第二轮修好了

- **单元/回归**：`pytest tests -q` → `32 passed`；六类问题各有先红后绿的测试。
- **接口黑盒**：`eval/run_eval.py --base-url http://127.0.0.1:8010 --questions eval/public_questions.jsonl` → `22 / 22`（metrics 6/6、retrieval 15/15、health 1/1）。
- **重建**：`python -m kbqa.rebuild` → 清洗 `18168` 行（`6_duplicate_row=100`、`7_zero_amount=0`，公开数据没有零金额行）、`35` 篇文档、`186` 个 chunk。
- **边界自查**：`git diff -- eval data knowledge_base` 为空；公开数据里没有 GBK 文件、零金额行、`doc_id` 冲突和新增历史版本，所以这四类用本地构造的测试复现，不依赖考试数据。

## 第二轮 AI 用法

- OpenCode 作为主工具；父会话做拆分、评审和最终评测，`fixer` 子智能体按工单实现 #9–#13，每个先提交红测试再改代码；合并由单独的 `fixer` 完成。
- 使用了 Matt Pocock 技能链：`grill-with-docs`（内部 `grilling` + `domain-modeling`）、`to-spec`、`to-tickets`、`ask-matt`、`implement-spec`，以及 `tdd` 的红→绿流程。
- AI 给过的错误诊断：① 把 `KB-062` 掉榜归因于 top_k 补齐，实际是缺少营业时间意图；② 用文档级「营业时间」加权，结果把排班表/总表一起抬高；③ 把 GBK 问题当成普通编码回退，没意识到字节同时是合法 UTF-8；④ 把历史版本问题先归因于元数据过滤，实际是查询日期没被解析。
- 人的判断：先看契约和 KB-001 口径，再决定改哪里；所有边界用例自己构造；没有让 AI 读 `eval/` 的答案文件反推数字。
