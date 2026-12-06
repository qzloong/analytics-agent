"""
eval.py — W4 评测脚本（golden set 判卷机）

职责：把 golden_set.json 里的题批量喂给 rag_demo 的检索链路，
算 Recall@3 / MRR，并按题型分组统计，定位失败案例。

用法：项目根目录运行  .venv/Scripts/python.exe eval.py
"""

import json
from pathlib import Path

import rag_demo as rag

GOLDEN_PATH = Path(__file__).parent / "golden_set.json"


def load_golden_set():
    """读评测集 JSON。"""
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def is_hit(excerpt, chunk):
    """命中判定：excerpt 可是单个字符串或片段列表，任一命中即算命中。"""
    if isinstance(excerpt, str):
        excerpt = [excerpt]              # 兼容原有单字符串格式
    return any(frag in chunk["text"] for frag in excerpt)


def first_hit_rank(excerpt, hits):
    """返回第一个命中块的排名（1 起）；没命中返回 0。"""
    for rank, (_, chunk) in enumerate(hits, start=1):
        if is_hit(excerpt, chunk):
            return rank
    return 0


def evaluate(index, golden_set):
    """逐题检索 + 判定，返回每题的结果字典。"""
    results = []
    for q in golden_set:
        excerpt = q["relevant_excerpt"]
        # 无答案题：不参与检索命中统计，单独标记
        if not excerpt:
            results.append({**q, "rank": -1, "hit": None})
            continue

        hits = rag.retrieve(q["question"], index)  # TOP_K 块
        rank = first_hit_rank(excerpt, hits)
        results.append({
            "id": q["id"],
            "question": q["question"],
            "answer_type": q["answer_type"],
            "rank": rank,
            "hit": rank > 0,
        })
    return results


def compute_metrics(results):
    """算 Recall@3 和 MRR（无答案题不计入）。"""
    scored = [r for r in results if r["hit"] is not None]
    if not scored:
        return 0.0, 0.0

    hits = sum(1 for r in scored if r["hit"])
    recall_at_k = hits / len(scored)

    reciprocal_sum = sum(1 / r["rank"] for r in scored if r["hit"])
    mrr = reciprocal_sum / len(scored)
    return recall_at_k, mrr


def print_report(results, recall_at_k, mrr):
    """打印评测报告：总分 + 分组 + 失败案例。"""
    print("=" * 60)
    print(f"📊 评测结果：Recall@{rag.TOP_K} = {recall_at_k:.3f} | MRR = {mrr:.3f}")
    print("=" * 60)

    # 按题型分组
    groups = {}
    for r in results:
        if r["hit"] is None:
            continue
        groups.setdefault(r["answer_type"], []).append(r["hit"])
    print("\n按题型分组：")
    for kind, flags in groups.items():
        print(f"  {kind}: {sum(flags)}/{len(flags)} 命中")

    # 失败案例
    fails = [r for r in results if r["hit"] is False]
    if fails:
        print(f"\n❌ 检索失败 {len(fails)} 题：")
        for r in fails:
            print(f"  - {r['id']} [{r['answer_type']}] {r['question']}")


def main():
    # 建库（复用 rag_demo，评测与线上用同一条链路）
    docs = rag.load_documents()
    chunks = rag.chunk_documents(docs)
    index = rag.build_index(chunks)
    print(f"✅ 建库完成：{len(docs)} 篇 → {len(chunks)} 块，每块 {len(index[0]['vector'])} 维")

    # 判卷
    golden_set = load_golden_set()
    print(f"✅ 加载评测集：{len(golden_set)} 题\n")
    results = evaluate(index, golden_set)

    recall_at_k, mrr = compute_metrics(results)
    print_report(results, recall_at_k, mrr)


if __name__ == "__main__":
    main()
