"""先红后绿的回归测试：每条对应 DEBUG_LOG.md 里的一个根因。"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from kbqa.cleaning import _SCHEMA, clean_rows
from kbqa.index import build_index, content_key, load_index
from kbqa.loader import load_document, load_knowledge_base
from kbqa.service import Service
from kbqa.tools import DataTools

KB_DIR = Path(__file__).resolve().parents[2] / "knowledge_base"


def test_duplicate_key_uses_all_seven_fields():
    """同一订单的不同商品行必须保留，只有七字段全同才算重复。"""
    rows = [
        {
            "order_id": "O1", "date": "2026-06-01", "store_id": " s01 ",
            "product_id": "P01", "qty": "1", "amount": "¥10.00", "payment": "card",
        },
        {
            "order_id": "O1", "date": "2026-06-01", "store_id": "S01",
            "product_id": "P02", "qty": "1", "amount": "¥20.00", "payment": "card",
        },
        {
            "order_id": "O1", "date": "2026-06-01", "store_id": "S01",
            "product_id": "P01", "qty": "1", "amount": "¥10.00", "payment": "card",
        },
    ]
    kept, report = clean_rows(rows, {"S01"}, {"P01", "P02"})
    assert len(kept) == 2, kept
    assert report.removed["6_duplicate_row"] == 1


def test_zero_amount_rows_are_removed():
    """按 KB-001 第 4 节，销售行 amount > 0、退款行 amount < 0：金额为 0 的行两头都不是，必须剔除并计数。"""
    rows = [
        {
            "order_id": "Z1", "date": "2026-06-01", "store_id": "S01",
            "product_id": "P01", "qty": "1", "amount": "0.00", "payment": "cash",
        },
        {
            "order_id": "Z2", "date": "2026-06-01", "store_id": "S01",
            "product_id": "P01", "qty": "1", "amount": "¥0.00", "payment": "cash",
        },
        {
            "order_id": "Z3", "date": "2026-06-01", "store_id": "S01",
            "product_id": "P01", "qty": "1", "amount": "0", "payment": "cash",
        },
        {
            "order_id": "Z4", "date": "2026-06-01", "store_id": "S01",
            "product_id": "P01", "qty": "1", "amount": "¥12.00", "payment": "cash",
        },
    ]
    kept, report = clean_rows(rows, {"S01"}, {"P01"})
    assert report.removed["7_zero_amount"] == 3
    assert len(kept) == 1
    assert kept[0][0] == "Z4"


def _tools_with_rows(tmp_path: Path, rows: list[tuple]) -> DataTools:
    db = tmp_path / "mini.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA)
    conn.executemany("INSERT INTO sales_clean VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return DataTools(db)


def test_summary_uses_v3_metric_definition(tmp_path: Path):
    """净营业额含退款，退款金额取绝对值，订单数按销售行去重，销量减退款。"""
    tools = _tools_with_rows(
        tmp_path,
        [
            ("O1", "2026-06-01", "S01", "P01", 2, 1000, "card", 0),
            ("O1", "2026-06-01", "S01", "P01", 1, -200, "card", 1),
            ("O2", "2026-06-01", "S01", "P01", 1, 500, "cash", 0),
        ],
    )
    metrics = tools.query_metrics("2026-06-01", "2026-06-01")
    assert metrics["net_revenue"] == 13.0
    assert metrics["refund_amount"] == 2.0
    assert metrics["orders"] == 2
    assert metrics["qty"] == 2
    assert metrics["aov"] == 6.5


def test_all_supported_formats_are_indexed(tmp_path: Path):
    """KB 编号文档不论 md/txt/html 都要进索引。"""
    (tmp_path / "KB-901_note.txt").write_text("测试备注\n正文内容", encoding="utf-8")
    (tmp_path / "KB-902_faq.html").write_text(
        "<html><head><title>KB-902 常见问题</title></head>"
        "<body><p>发票怎么开</p></body></html>",
        encoding="utf-8",
    )
    doc_ids = {doc.doc_id for doc in load_knowledge_base(tmp_path)[0]}
    assert {"KB-901", "KB-902"} <= doc_ids


def test_every_chunk_of_a_document_is_indexed():
    """一篇文档切成多块后，后面的块也必须留在索引里。"""
    index = build_index(KB_DIR)
    assert len(index.chunks_of("KB-001")) > 1


def test_index_cache_invalidates_when_kb_content_changes(tmp_path: Path):
    """知识库内容变了，磁盘缓存必须失效。"""
    kb = tmp_path / "kb"
    kb.mkdir()
    doc = kb / "KB-903_note.md"
    doc.write_text("# 测试\n旧内容", encoding="utf-8")
    index_path = tmp_path / "index.json"
    first = load_index(kb, index_path)
    assert "旧内容" in first.texts["KB-903"]
    doc.write_text("# 测试\n新内容", encoding="utf-8")
    assert content_key(kb) != first.key
    second = load_index(kb, index_path)
    assert "新内容" in second.texts["KB-903"]


def test_chinese_query_is_tokenized():
    """中文查询必须切成词，不能整句当成一个 BM25 token。"""
    from kbqa.tokenizer import tokenize

    tokens = tokenize("外卖订单多久内可以申请退款")
    assert "外卖" in tokens
    assert "退款" in tokens
    assert len(tokens) > 1


def test_chinese_alias_query_finds_chinese_document():
    """中文别名查询不能被英文变体的通用词带偏到不相干文档。"""
    from kbqa.retriever import Retriever

    index = build_index(KB_DIR)
    result = Retriever(index, date(2026, 9, 1)).search("冷萃乌龙茶首月的目标销量是多少", top_k=5)
    assert "KB-028" in [hit.doc_id for hit in result.hits]


def test_query_date_selects_version_in_force():
    """问题写明“2026年5月”“今年7月”这类时点时，返回当时有效的那一版（#13）。"""
    from kbqa.retriever import Retriever

    retriever = Retriever(build_index(KB_DIR), date(2026, 9, 1))

    may = [hit.doc_id for hit in retriever.search("2026年5月的时候外卖订单的退款期限是多久", top_k=5).hits]
    assert "KB-012" in may, may

    june = [hit.doc_id for hit in retriever.search("2026年6月的时候充500送多少", top_k=5).hits]
    assert "KB-010" in june, june

    july = [hit.doc_id for hit in retriever.search("今年7月的时候外卖订单多久内可以退款", top_k=5).hits]
    assert "KB-013" in july, july


def test_mixed_chinese_english_query_is_tokenized():
    """中英文连写要切开：英文/数字单独成词，中文段照旧出单字与相邻二字词。"""
    from kbqa.tokenizer import tokenize

    tokens = tokenize("牛肉poke七月调价到多少")
    assert "poke" in tokens
    assert "七月" in tokens
    assert "poke七月" not in tokens


def test_mixed_query_finds_price_notice():
    """中英混写查询切开后，调价通知 KB-025 要能进前 5。"""
    from kbqa.retriever import Retriever

    index = build_index(KB_DIR)
    result = Retriever(index, date(2026, 9, 1)).search("牛肉poke七月调价到多少", top_k=5)
    assert "KB-025" in [hit.doc_id for hit in result.hits]


def test_health_counts_indexed_documents_only():
    """kb_docs 只数真正进了索引的 KB 文档，不算目录说明文件。"""
    stub = SimpleNamespace(
        settings=SimpleNamespace(
            llm_mode="mock", kb_dir=Path("/nonexistent"), today=date(2026, 9, 1)
        ),
        index=SimpleNamespace(
            docs_meta={"KB-001": {}}, chunks=[], key="abcdefghijkl", warnings=[]
        ),
        tools=SimpleNamespace(cleaning_report=lambda: {}, valid_sales_rows=lambda: 0),
        data_period={"start": "2026-05-01", "end": "2026-08-31"},
    )
    assert Service.health(stub)["kb_docs"] == 1


def test_gbk_bytes_that_are_valid_utf8_are_indexed(tmp_path):
    """issue #12：旧系统 GBK 导出的字节恰好也能被 UTF-8 严格解码时，仍要按中文入库。"""
    from kbqa.retriever import Retriever

    text = (
        "# 停止营业值夜通知\n"
        "一业为也些位住值停元全夜要,全员值夜时也要录一些食品.\n"
        "值夜停业,一些位也要全停,通知全员.\n"
    )
    raw = text.encode("gbk")
    # 夹具前提（复现方式）：这些 GBK 字节是合法 UTF-8，解出来没有一个汉字——
    # 先试 UTF-8 的实现会把它当正文收下，检索就再也找不到这篇。
    mojibake = raw.decode("utf-8")
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in mojibake)
    path = tmp_path / "KB-072_night_export.txt"
    path.write_bytes(raw)

    doc = load_document(path)
    assert doc is not None
    assert "一业为也些位住值停元全夜要" in doc.text, doc.text
    assert any("GB18030" in warning for warning in doc.warnings), doc.warnings

    index = build_index(tmp_path)
    result = Retriever(index, date(2026, 9, 1)).search("夜班交接本要登记哪些内容", top_k=5)
    # ranked 剔掉 score=0 的 padded 补位：必须是真命中，不能靠补齐规则混进前 5。
    assert "KB-072" in [hit.doc_id for hit in result.ranked]


def test_doc_id_from_filename_when_header_disagrees(tmp_path):
    """issue #12：头部 doc_id 写错时，以文件名开头的 KB 编号为准，并留不一致告警。"""
    path = tmp_path / "KB-074_notice.md"
    path.write_text(
        "---\ndoc_id: KB-047\ntitle: 门店停业通知\n---\n全员须知正文.",
        encoding="utf-8",
    )

    doc = load_document(path)
    assert doc.doc_id == "KB-074"
    assert any("KB-047" in warning for warning in doc.warnings), doc.warnings


def test_hours_query_finds_late_hours_rule():
    """问营业时间/关门时间，写明延长时段的 KB-062 要进前 5。"""
    from kbqa.retriever import Retriever

    index = build_index(KB_DIR)
    result = Retriever(index, date(2026, 9, 1)).search("汤面店周六晚上几点关门", top_k=5)
    assert "KB-062" in [hit.doc_id for hit in result.hits]

