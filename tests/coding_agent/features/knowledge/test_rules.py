from collections import Counter

import pytest

from coding_agent.plugins.knowledge.api import Hit, index_document, messages, render_answer, search


def test_scoring_stable_ties_paragraphs_terms_and_budget():
    files = {
        "z.txt": "# 发布回退\n暂停发布队列\n核对 build_ID",
        "b.md": "发布回退 build_id",
        "a.md": "回退 版本\n\n发布回退 BUILD_ID\n\n发布回退 build_id",
        "c.md": "release only",
    }
    docs = [index_document(path, "v", text) for path, text in files.items()]

    def run(docs, **options):
        return search(docs, "发布回退 build_id 回退", read=lambda d: files[d.path], **options)

    assert run(docs) == run(reversed(docs))
    assert [h.location for h in run(docs)] == ["z.txt:1-3", "a.md:3-3", "a.md:5-5", "b.md:1-1", "a.md:1-1"]
    assert run(docs, budget=0) == []
    assert run(docs, limit=1)[0].text == files["z.txt"]
    assert search(docs, "unknown", read=lambda d: files[d.path]) == []
    assert search(docs, "回", read=lambda d: None) == []
    assert len(search(docs, "回", read=lambda d: files[d.path])) == 5


def test_long_lines_and_boundaries():
    text = "开头\n# 说明\n\n" + "暂停" * 700 + "\n\n发布" + "\n\n" + "核对\n" * 400
    doc = index_document("a.md", "v", text)
    skipped = Counter()
    hit, = search([doc], "暂停", read=lambda d: text, discarded=skipped)
    assert (hit.first, hit.last) == (4, 4)
    assert skipped["重叠行"] == 2
    assert all(0 < c.end - c.begin <= 600 for c in doc.chunks)
    for chunk in doc.chunks:
        assert chunk.first == text.count("\n", 0, chunk.begin) + 1
        assert chunk.last == text.count("\n", 0, chunk.end) + 1
    split = "文" * 599 + "发布"
    doc = index_document("x.txt", "v", split)
    hit, = search([doc], "发布", read=lambda d: split)
    assert "发布" in hit.text
    with pytest.raises(OverflowError):
        index_document("x.txt", "v", "a\n\n" * 10, max_chunks=4)


def test_request_and_citations():
    hit = Hit("K1", "internal.txt", "source", "rev", 10, 11, '片段"}]}')
    view = messages("如何核对", [hit])
    assert [m["role"] for m in view] == ["system", "user"]
    assert hit.path not in str(view) and hit.text not in view[0]["content"]
    assert render_answer('{"answer":"先暂停","citations":["K1"]}', [hit]).endswith("internal.txt:10-11")
    assert render_answer('{"answer":"未找到依据","citations":[]}', [hit]) == "未找到依据。"
    for raw in (
        '{"answer":"先暂停","citations":["K2"]}',
        '{"answer":"先暂停","citations":["K1:2-5"]}',
        '{"answer":"先暂停","citations":["K1"],"lines":[2,5]}',
        '{"answer":"先暂停","citations":[]}',
        '{"answer":"先暂停","citations":["K2"],"citations":["K1"]}',
        '{"answer":"伪造 other.md:2-5","citations":["K1"]}',
        '{"answer":"\\u001b[2J","citations":["K1"]}', "plain text",
    ):
        with pytest.raises(ValueError, match="引用"):
            render_answer(raw, [hit])
