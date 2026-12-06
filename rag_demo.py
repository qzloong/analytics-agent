"""
rag_demo.py — 最小 RAG 链路（LESSON-06 实操）

五步链路的代码化：
① 切块 chunk_documents ② 向量化 build_index（内含 ③ 入库=存列表）
④ 检索 retrieve ⑤ 生成 answer

用法：在项目根目录运行  .venv/Scripts/python.exe rag_demo.py
"""

import math
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

# ========== 1. 常量区 ==========
# 锚定脚本自身所在目录，运行时无论 cwd 在哪都找得到语料
CORPUS_DIR = Path(__file__).parent / "corpus"
EMBED_MODEL = "BAAI/bge-m3"        # SiliconFlow 的中文向量化模型（冒烟测试验证过）
CHAT_MODEL = "deepseek-chat"        # 阶段一一直用的对话模型
TOP_K = 3                           # 每次检索取最相似的前 3 块

# ========== 2. 客户端 ==========
# 两个供应商 = 两个客户端：区别在 base_url 和 key，SDK 格式完全一样
load_dotenv()
embed_client = OpenAI(
    api_key=os.getenv("SILICONFLOW_API_KEY"),
    base_url="https://api.siliconflow.cn/v1",
)
chat_client = OpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com",
)


# ========== 3. 四个函数 ==========

def load_documents():
    """读取 corpus/ 下所有 .md 文件。

    返回: [{"filename": 文件名, "content": 文件全文}, ...]
    """
    corpus_dir = Path(__file__).parent / "corpus"
    docs = []

    # ① 找出所有 .md 文件并按文件名排序（保证每次运行加载顺序一致）
    md_files = sorted(corpus_dir.glob("*.md"), key=lambda p: p.name)

    # ② 逐个读取并构造结果
    for p in md_files:
        docs.append({
            "filename": p.name,
            "content": p.read_text(encoding="utf-8"),
        })

    return docs


def chunk_documents(docs):
    """把每篇文档切块（决策 2：大块起步）。

    切法：markdown 的二级标题「## 」就是天然分界线——
    每个章节语义完整，正好是一块。
    另外把文档大标题（# 开头）作为上下文标签拼在每块开头，
    这样即使检索只命中一块，模型也知道它属于哪份文档。

    返回: [{"filename": 所属文档名, "text": 块文本}, ...]
    """
    chunks = []
    for doc in docs:
        title = ""          # 本文档的大标题，如「# 人均产出口径」
        buffer = []         # 当前块累积的行

        for line in doc["content"].splitlines():
            if line.startswith("# ") and not title:
                title = line.strip()
            if line.startswith("## "):
                # 碰到新章节 → 把上一章节落成一块
                if buffer:
                    text = "\n".join(buffer).strip()
                    if (text != title):
                        chunks.append({
                            "filename": doc["filename"],
                            "text": title + "\n" + "\n".join(buffer).strip(),
                        })
                    buffer = []
            buffer.append(line)

        # 文档末尾剩余的内容也要落成一块
        if buffer:
            text = "\n".join(buffer).strip()
            if (text != title):
                chunks.append({
                    "filename": doc["filename"],
                    "text": title + "\n" + "\n".join(buffer).strip(),
                })

    return chunks


def build_index(chunks):
    """把每一块的文本变成向量，就地挂到 chunk 上（入库 = 存进列表）。

    一次 API 调用传整个文本列表（input 参数收列表），
    返回结果顺序与传入顺序一致——省调用次数。
    返回: chunks，每块多了一个 "vector" 键（1024 个数字）
    """
    texts = [c["text"] for c in chunks]
    resp = embed_client.embeddings.create(model=EMBED_MODEL, input=texts)

    for chunk, item in zip(chunks, resp.data):
        chunk["vector"] = item.embedding

    return chunks


def _cosine_similarity(vec_a, vec_b):
    """余弦相似度：两个向量夹角的余弦值，越接近 1 越相似。

    公式 = 点积 / (|a| × |b|)
    """
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def retrieve(question, index):
    """检索：问题向量化 → 和每块算相似度 → 取 TOP_K。

    返回: [(相似度, chunk), ...] 按相似度从高到低
    """
    resp = embed_client.embeddings.create(model=EMBED_MODEL, input=[question])
    q_vec = resp.data[0].embedding

    scored = [(_cosine_similarity(q_vec, c["vector"]), c) for c in index]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[:TOP_K]


def answer(question, index):
    """生成：检索到的块拼进 system prompt，调 DeepSeek 回答。"""
    hits = retrieve(question, index)

    # 验收要求：回答前先打印检索结果，人眼比对内容是否来自文档
    print("=" * 60)
    print("📎 检索到的资料块：")
    for score, chunk in hits:
        preview = chunk["text"][:60].replace("\n", " ")
        print(f"  [{score:.4f}] {chunk['filename']}  |  {preview}...")

    # 把所有命中块拼成一段资料文本
    context = "\n\n".join(
        f"【来源：{c['filename']}】\n{c['text']}" for _, c in hits
    )

    # 关键一步：资料以 system 身份塞进 messages——
    # 这和阶段一的 SYSTEM_PROMPT 是同一个动作，只是内容换成了检索结果
    messages = [
        {
            "role": "system",
            "content": (
                "你是研发效能数据分析助手。请只根据以下资料回答问题；"
                "资料中没有的信息，明确说不知道，不要编造。\n\n"
                f"{context}"
            ),
        },
        {"role": "user", "content": question},
    ]

    resp = chat_client.chat.completions.create(
        model=CHAT_MODEL,
        messages=messages,
    )
    reply = resp.choices[0].message.content

    print("\n🤖 回答：")
    print(reply)
    return reply


# ========== 4. 主流程 ==========
if __name__ == "__main__":
    docs = load_documents()
    print(f"✅ 加载文档 {len(docs)} 篇")

    chunks = chunk_documents(docs)
    print(f"✅ 切块完成，共 {len(chunks)} 块")
    for c in chunks:
        preview = c["text"][:40].replace("\n", " ")
        print(f"   - {c['filename']}  |  {preview}...")

    index = build_index(chunks)
    print(f"✅ 索引完成，每块向量 {len(index[0]['vector'])} 维")

    # 命令循环：/q 退出
    while True:
        try:
            question = input("\n你的问题（/q 退出）：").strip()
        except EOFError:
            break
        if not question or question == "/q":
            break
        answer(question, index)
