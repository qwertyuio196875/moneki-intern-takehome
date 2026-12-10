"""分词。"""

from __future__ import annotations

import re
import unicodedata

#: 分词规则变了，索引缓存必须失效。
#: bigram-cjk-boundary：`\S+` 会把数字/标点粘连的中文段整吞成一个 token
#: （“2026年5月…”全串一 token，查询零命中），改为非 CJK 连续段单独成词。
TOKENIZER_VERSION = "bigram-cjk-boundary"

#: 中文里几乎不携带信息的字。只用在“查询覆盖率”上，索引照常保留全部词。
STOP_CHARS = frozenset("的了吗呢是在有和与及或就都也还把被给对从向于个些这那哪什么怎样如何多少几请帮我你他它可以能要想会一下少吧啊呀们么样过得着为所")
STOP_WORDS = frozenset("the a an of to in is are and or for on at it this that how what".split())


def normalise(text: str) -> str:
    """全角转半角、统一大小写，比较与分词都走这一层。"""
    return unicodedata.normalize("NFKC", text or "").lower()


def tokenize(text: str) -> list[str]:
    """空白分词加中文单字与相邻二字词，喂给 BM25。"""
    tokens: list[str] = []
    for piece in re.findall(r"[\u3400-\u9fff]+|[^\s\u3400-\u9fff]+", normalise(text)):
        if re.fullmatch(r"[\u3400-\u9fff]+", piece):
            tokens.extend(piece)
            tokens.extend(piece[i : i + 2] for i in range(len(piece) - 1))
        else:
            tokens.append(piece)
    return tokens


def content_tokens(text: str) -> list[str]:
    """去掉虚词之后的查询词，用来算“这个问题被文档覆盖了多少”。"""
    kept = []
    for token in tokenize(text):
        if token in STOP_WORDS:
            continue
        if all(char in STOP_CHARS for char in token):
            continue
        kept.append(token)
    return kept
