"""
text2sql_agent.py — W6 升级版：口径动态化（LESSON-09 第 4 节落地）

相对 W5 基线 text2sql_demo.py 的唯一核心升级：
  W5：口径 3 条写死在 prompt 第 106-107 行（改口径要改代码 + 发版）
  W6：口径走 RAG，运行时从 corpus/*.md 检索相关的块拼进 prompt
      ——改口径只改 md 文件，业务方自己就能改，不用发版

这正是你今晚问的那句话的落地："干嘛不写到语料里？" —— 就写在这里。

关键认知（换料不换骨架）：
  口径这条料 → 直接 import rag_demo 的 load_documents/chunk_documents/build_index/retrieve
  示例这条料 → 结构不同（question/sql），单独写 build/retrieve，但算法一字不差
  retrieve 根本不关心检索的是口径还是示例——它只会"算相似度、取最像的 k 个"

六步链路（和 W5 一样，只是口径那一步从"写死"变成"现查"）：
  ① 读口径语料+切块+向量化  ② 读示例+向量化  ③ 读表结构
  ④ 检索口径 + 检索示例      ⑤ 拼 prompt 写 SQL  ⑥ 执行出数

用法：.venv/Scripts/python.exe text2sql_agent.py
"""

import json
import math
import os
import sqlite3
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

# ★ 核心：口径检索全套直接复用 rag_demo.py —— "换料不换骨架"的实物证据
# rag_demo 里的 TOP_K=3，正好用来取最相关的 3 块口径
from rag_demo import load_documents, chunk_documents, build_index, retrieve

# ========== 1. 常量区 ==========
BASE_DIR = Path(__file__).parent
EXAMPLES_PATH = BASE_DIR / "examples.json"
DB_PATH = BASE_DIR / "business.db"

EMBED_MODEL = "BAAI/bge-m3"
CHAT_MODEL = "deepseek-chat"
TOP_K_EXAMPLES = 2  # 示例只塞最像的 2 条当范文


# ========== 2. 客户端 ==========
load_dotenv()
embed_client = OpenAI(
    api_key=os.getenv("SILICONFLOW_API_KEY"),
    base_url="https://api.siliconflow.cn/v1",
)
chat_client = OpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com",
)


# ========== 3. 示例这条料：结构和口径不同，但算法一样 ==========

def load_examples():
    """读 examples.json：一条条「问题→SQL」示例对。"""
    return json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))


def build_examples_index(examples):
    """只向量化 question——锚点是问题（SQL 是代码，没法比）。"""
    texts = [e["question"] for e in examples]
    resp = embed_client.embeddings.create(model=EMBED_MODEL, input=texts)
    for ex, item in zip(examples, resp.data):
        ex["vector"] = item.embedding
    return examples


def _cosine_similarity(vec_a, vec_b):
    """和 rag_demo.py 一字不差——这就是"内功"。"""
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def retrieve_examples(question, index):
    """和 rag_demo.retrieve 完全一样，只是 index 换成示例、k=2。"""
    resp = embed_client.embeddings.create(model=EMBED_MODEL, input=[question])
    q_vec = resp.data[0].embedding
    scored = [(_cosine_similarity(q_vec, e["vector"]), e) for e in index]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[:TOP_K_EXAMPLES]


def build_schema():
    """从数据库读真实建表语句——字段清单。"""
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    conn.close()
    return "\n\n".join(sql for name, sql in rows if sql)


# ========== 4. 拼 prompt：口径从"写死"变成"现查" ==========

def generate_sql(question, schema, rule_hits, example_hits):
    # ★ 升级点：口径不再是硬编码字符串，而是检索出来的块
    rules = "\n\n".join(
        f"【来源：{c['filename']}】\n{c['text']}" for _, c in rule_hits
    )
    few_shot = "\n\n".join(
        f"问题：{e['question']}\nSQL：{e['sql']}" for _, e in example_hits
    )
    messages = [
        {
            "role": "system",
            "content": (
                "你是研发效能问数助手。根据口径资料、表结构和示例，"
                "把用户问题转换成一条 SQLite SQL 语句。\n"
                "口径以【口径资料】为准，资料里没有的规则不要臆想。\n"
                "只输出 SQL 本身，不要解释、不要代码块标记。\n\n"
                f"【口径资料（动态检索）】\n{rules}\n\n"
                f"【表结构】\n{schema}\n\n【示例】\n{few_shot}"
            ),
        },
        {"role": "user", "content": question},
    ]
    resp = chat_client.chat.completions.create(model=CHAT_MODEL, messages=messages)
    sql = resp.choices[0].message.content.strip()
    if sql.startswith("```"):
        sql = sql.strip("`").removeprefix("sql").strip()
    return sql


def execute_sql(sql):
    """拿 SQL 去业务库查数。"""
    conn = sqlite3.connect(DB_PATH)
    try:
        cursor = conn.execute(sql)
        columns = [d[0] for d in cursor.description]
        rows = cursor.fetchall()
        return columns, rows
    finally:
        conn.close()


# ========== 5. 全链路 ==========

def answer(question, rules_index, examples_index, schema):
    # 两份料各自检索——用的是同一套"算相似度取 topk"的动作
    rule_hits = retrieve(question, rules_index)          # rag_demo 的，取 3 块口径
    example_hits = retrieve_examples(question, examples_index)  # 取 2 条范文

    print("=" * 60)
    print("📋 动态检索到的口径块：")
    for score, chunk in rule_hits:
        preview = chunk["text"][:80].replace("\n", " ")
        print(f"  [{score:.4f}] {chunk['filename']}  |  {preview}...")
    print("\n📎 检索到的范文：")
    for score, ex in example_hits:
        print(f"  [{score:.4f}] {ex['question']}")

    sql = generate_sql(question, schema, rule_hits, example_hits)
    print("\n🔧 模型生成的 SQL：")
    print(sql)

    columns, rows = execute_sql(sql)
    print("\n📊 执行结果：")
    print("  " + " | ".join(columns))
    for row in rows:
        print("  " + " | ".join(str(v) for v in row))


# ========== 6. 主流程 ==========
if __name__ == "__main__":
    # 口径这条料：读语料 → 切块 → 向量化（rag_demo 三件套）
    docs = load_documents()
    rules_index = build_index(chunk_documents(docs))
    print(f"✅ 口径语料 {len(docs)} 篇，切成 {len(rules_index)} 块（动态可检索）")

    # 示例这条料
    examples = load_examples()
    examples_index = build_examples_index(examples)
    print(f"✅ 示例 {len(examples)} 条")

    schema = build_schema()
    print(f"✅ 表结构加载完成（{len(schema)} 字符）")
    print("\n提示：现在口径不在代码里，改 corpus/*.md 就能改口径，不用发版。")

    while True:
        try:
            question = input("\n你的问题（/q 退出）：").strip()
        except EOFError:
            break
        if not question or question == "/q":
            break
        answer(question, rules_index, examples_index, schema)
