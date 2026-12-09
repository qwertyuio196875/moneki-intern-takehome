# 第一轮调试记录

## 起点与结论

- 初始评测：`7.00 / 22.00`（metrics 2/6、retrieval 5/15、health 0/1），报告在 `eval/baseline/report.md`。
- 最终评测：`22.00 / 22.00`（metrics 6/6、retrieval 15/15、health 1/1），报告在 `eval/final/report.md`。
- 公共题库、数据、知识库和 `eval/` 全程未改。所有数字都来自重建后的 SQLite/索引，没有写死答案。
- 把 `starter/HANDOVER.md` 的可信说法当作待验证假设：它的「95% 命中率、测试全绿、三种格式都支持、缓存可直接用」四项里只有「测试全绿」字面成立——因为测试夹具把检索整个替换掉了。

## 问题 1：清洗把共用 order_id 的多商品行误删

- **现象**：重建后 `valid_sales_rows=17839`，健康检查期望 `18168`；`6_duplicate_row=429`。
- **假设**：去重键写错了，不是按 KB-001 §3.6 的七个规范化字段。
- **验证**：读 `starter/kbqa/cleaning.py:142-147`，原代码 `if order_id in seen` / `seen.add(order_id)`；同一订单的 P01、P02 行会被第二行直接丢掉。
- **根因**：用 `order_id` 当唯一键，没用已经算好的 `key`（order_id、日期、门店、商品、数量、金额、支付方式）。
- **修复 commit**：`d32adc9`（红测试先提交于 `902fdd2`）。
- **回归测试**：`starter/tests/test_regression.py::test_duplicate_key_uses_all_seven_fields`。修复前 3 行输入只剩 1 行（期望 2），是红的；修复后 `6_duplicate_row` 从 429 降到 100，`kept_rows=18168`。

## 问题 2：summary 指标仍按已废止的 v2 口径算

- **现象**：M01 六月 `net=156082`（期望 157717）、`refund=0`（期望 711）、`orders=4279`（期望 4286）、`qty=6500`（期望 6572）、`aov=36.48`（期望 36.8）；M02/M03 同向偏差。
- **假设**：SQL 把退款行排除了，订单数也不是 distinct order_id。
- **验证**：读 `starter/kbqa/tools.py:87-114`，原 SQL 有 `AND is_refund = 0`、`refund_cents` 硬编码 0、`orders = COUNT(*)`、`qty = SUM(qty)`；docstring 还写着「客单价 = 营业额 ÷ 明细行数」。
- **根因**：实现停留在 KB-002（v2），而 KB-001（v3）要求净营业额含退款、退款金额取绝对值、有效订单数按销售行 distinct order_id、销量减退款 qty。
- **修复 commit**：`28ab3f7`。
- **回归测试**：`test_summary_uses_v3_metric_definition`（1000/-200/500 分三行，期望 net 13.0、refund 2.0、orders 2、qty 2、aov 6.5）。修复前得到 15.0/0.0/3/3/5.0，是红的；修复后六月实测与金标逐项一致。

## 问题 3：只索引 Markdown，txt/html 文档全部漏掉

- **现象**：基线只索引 25 篇文档；R03（KB-062 .txt）、R05（KB-061 .html）、R04（KB-022 .txt）缺金标。
- **假设**：后缀白名单太窄。
- **验证**：`starter/kbqa/loader.py:13` 原为 `SUPPORTED_SUFFIXES = {".md", ".markdown"}`；而 `load_document` 本身已能解码 txt、解析 html 可见文本。
- **根因**：白名单没覆盖知识库实际使用的三种格式，HANDOVER 的「三种格式都支持」与代码不符。
- **修复 commit**：`33d90ba`。
- **回归测试**：`test_all_supported_formats_are_indexed`（临时 KB-901.txt、KB-902.html）。修复前两者都不在 doc_id 集合里，是红的；修复后索引 35 篇文档。

## 问题 4：每篇文档只保留第一个 chunk

- **现象**：基线 `kb_chunks=25`，与 25 篇文档一一对应，长文档后半段永远搜不到。
- **假设**：建索引时把 chunk 按 doc_id 去重了。
- **验证**：`starter/kbqa/index.py:161` 原为 `chunks = list({chunk.doc_id: chunk for chunk in chunk_documents(documents)}.values())`；`starter/kbqa/chunker.py` 明确会切多块且不丢尾块。
- **根因**：dict 推导按 doc_id 覆盖，等于只取第一篇 chunk。
- **修复 commit**：`33d90ba`。
- **回归测试**：`test_every_chunk_of_a_document_is_indexed`（KB-001 的 chunk 数 > 1）。修复前正好 1，是红的；修复后 186 个 chunk。

## 问题 5：缓存键不含知识库内容，rebuild 还吃旧缓存

- **现象**：改了知识库内容后 `index_key` 不变，服务继续拿旧索引；契约 §5 要求索引感知知识库变化。
- **假设**：缓存键只哈希版本号，且 `make rebuild` 没强制重建。
- **验证**：`starter/kbqa/index.py:23-27` 原 `content_key(kb_dir)` 只把三个版本号拼起来哈希；`starter/kbqa/rebuild.py:22` 原 `load_index(settings.kb_dir, settings.index_path)` 没传 `rebuild=True`。
- **根因**：缓存键与内容脱钩，重建命令又走缓存命中分支。
- **修复 commit**：`33d90ba`（内容键）+ `f993a3e`（rebuild 强制重建）。
- **回归测试**：`test_index_cache_invalidates_when_kb_content_changes`（临时 KB-903.md 改内容后 key 变、重载拿到新文本）。修复前 key 不变，是红的；修复后 key 随字节变化。

## 问题 6：健康检查把目录说明文件算成 KB 文档

- **现象**：N01 期望 `kb_docs=35`，实际 `36`；多出来的正是 `knowledge_base/README.md`（无 KB 编号，重建时已告警跳过）。
- **假设**：health 直接数目录里的文件，而不是数真正进索引的文档。
- **验证**：`starter/kbqa/service.py:70` 原为 `sum(1 for path in self.settings.kb_dir.rglob("*") if path.is_file())`。
- **根因**：计数口径与索引口径不一致。
- **修复 commit**：`f993a3e`。
- **回归测试**：`test_health_counts_indexed_documents_only`（stub 索引只有 KB-001）。修复前返回目录文件数，是红的；修复后返回 `len(index.docs_meta)`。

## 问题 7：中文查询整句当成一个 token

- **现象**：R01/R04/R05/R13/R15 返回 5 条 `score=0` 的 padded 结果；debug 里 `result.terms == ['外卖订单多久内可以申请退款']`，`expansions=[]`。
- **假设**：分词只按空白切，中文没有词边界，BM25 无法命中中文文档。
- **验证**：`starter/kbqa/tokenizer.py:20-22` 原 `return normalise(text).split()`。
- **根因**：tokenizer 不支持 CJK；英文/数字查询碰巧能过，中文全军覆没。
- **修复 commit**：`d4ea3c7`。
- **回归测试**：`test_chinese_query_is_tokenized`（期望 `外卖`、`退款` 都在 tokens 里）。修复前 tokens 只有一个整句，是红的；修复后输出单字 + 相邻二字词，R01/R04/R05/R13/R15 全绿。

## 问题 8：别名把通用英文词当成整个对象，且英文别名部分命中就算数

- **现象**：R11「冷萃乌龙茶首月的目标销量是多少」期望 KB-028，实际 top-5 是 KB-022/KB-052/KB-040/KB-023/KB-003；KB-022 是三文鱼供应商英文邮件。
- **假设**：英文邮件里的 `cold`（cold chain）被别名词典当成了 `Cold Brew Oolong` 的缩写，往块里注入了「冷萃乌龙茶」；同时 `Cold Brew Oolong` 只命中 `cold` 也拿高分。
- **验证**：debug 显示 KB-022 的 raw 分数 18.59、概念分 18.07，KB-028 只有 7.54/5.04；`aliases.py` 的 `distinctive_tokens()` 原阈值 `len(token) >= 4` 把 `cold` 收成了独有英文词。
- **根因**：`starter/kbqa/aliases.py:106` 阈值过松；`starter/kbqa/retriever.py:181-192` 对多词英文别名按 OR 计分，单个通用词就能误导排序。
- **修复 commit**：`d4ea3c7`。
- **回归测试**：`test_chinese_alias_query_finds_chinese_document`（要求 KB-028 进 top-5）。修复前 top-5 没有 KB-028，是红的；修复后别名独有词阈值提到 5，且多词英文别名必须整组落在同一 chunk，R11 全绿。

## 测试夹具本身的问题

- **现象**：基线 `pytest tests -q` 是 17 passed，但检索题大面积失败。
- **假设**：测试没测到真实检索。
- **验证**：`starter/tests/conftest.py` 原把 `retriever_module.Retriever.search` 整体替换成固定 KB-013 命中，`test_retrieve_ok` 只断言列表非空。
- **修复 commit**：`33d90ba`（删掉 `fake_search`/`FAKE_TEXT`，client 走真实检索）。
- **回归**：夹具移除后，`test_chinese_query_is_tokenized`、`test_chinese_alias_query_finds_chinese_document` 才真正变红并驱动修复；最终 25 passed。

## AI 用法

- 用 AI 先通读 README、API 契约、三份 KB 口径文档和 `starter/` 全部代码，把 HANDOVER 的四条说法逐条改成可验证假设。
- 用 AI 写六个红测试（后补两个中文检索红测试），跑基线评测并逐题对照失败明细，定位到文件行；修完再跑回归与公开评测。
- 用 AI 起草 `DEBUG_LOG.md`、README 追加章节和 issue/工单正文。
- 判断由人拍板：只做第一轮、在 starter 上修、v3 为准、夹具必须真实、先红后绿、每个根因一个 commit。
- 没有让 AI 读 `eval/` 的答案文件来反推数字；所有实现数字都来自重建后的数据库计算。
