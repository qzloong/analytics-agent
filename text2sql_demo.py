"""
text2sql_demo.py — 最小 Text2SQL 链路（W5 基线）

复用 rag_demo.py 的检索骨架，只换"料"：
  rag_demo：口径文档块  →  检索 → 塞进 prompt 让模型写文字
  text2sql：问题→SQL 示例 →  检索 → 塞进 prompt 让模型写 SQL → 执行

六函数：① load_examples ② build_schema ③ build_index ④ retrieve
        ⑤ generate_sql ⑥ execute_sql

用法：.venv/Scripts/python.exe text2sql_demo.py
"""

import json
import math
import os
import sqlite3
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

# ========== 1. 常量区 ==========
BASE_DIR = Path(__file__).parent
EXAMPLES_PATH = BASE_DIR / "examples.json"
DB_PATH = BASE_DIR / "business.db"

EMBED_MODEL = "BAAI/bge-m3"
CHAT_MODEL = "deepseek-chat"
TOP_K = 2  # 只塞最像的 2 条示例当范文（省 token、少干扰）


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


# ========== 3. 六个函数 ==========

def load_examples():
    """读 examples.json：一条条「问题→SQL」示例对。"""
    return json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))


def build_schema():
    """从数据库读真实建表语句——这是给模型的"字段清单"。
    用 sqlite_master 系统表拿 DDL，保证和库里实际结构一字不差。
    """
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    conn.close()
    return "\n\n".join(sql for name, sql in rows if sql)


def build_index(examples):
    """把示例的"问题"向量化——锚点是问题（呼应今天讲的）。
    注意：只向量化 question，不向量化 sql。SQL 代码和中文问题不同类，没法比。
    """
    texts = [e["question"] for e in examples]
    resp = embed_client.embeddings.create(model=EMBED_MODEL, input=texts)
    for ex, item in zip(examples, resp.data):
        ex["vector"] = item.embedding
    return examples


def _cosine_similarity(vec_a, vec_b):
    """余弦相似度——和 rag_demo.py 一字不差，这就是"内功"。"""
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def retrieve(question, index):
    """检索最像的 TOP_K 条示例——骨架和 rag_demo 完全一样。"""
    resp = embed_client.embeddings.create(model=EMBED_MODEL, input=[question])
    q_vec = resp.data[0].embedding
    scored = [(_cosine_similarity(q_vec, e["vector"]), e) for e in index]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[:TOP_K]


def generate_sql(question, schema, hits):
    """把 表结构 + 范文 + 问题 拼进 prompt，让模型写 SQL。"""
    few_shot = "\n\n".join(
        f"问题：{e['question']}\nSQL：{e['sql']}" for _, e in hits
    )
    messages = [
        {
            "role": "system",
            "content": (
                "你是研发效能问数助手。根据数据库表结构和示例，把用户问题"
                "转换成一条 SQLite SQL 语句。\n"
                "只输出 SQL 本身，不要解释、不要代码块标记。\n"
                "口径规则：人均产出=已发布卡片数/月末在职开发人数；"
                "卡片按发布时间归属月份；实习生不计入人数。\n\n"
                f"【表结构】\n{schema}\n\n【示例】\n{few_shot}"
            ),
        },
        {"role": "user", "content": question},
    ]
    resp = chat_client.chat.completions.create(model=CHAT_MODEL, messages=messages)
    sql = resp.choices[0].message.content.strip()
    # 模型偶尔会套 ```sql ... ``` 代码块，剥掉
    if sql.startswith("```"):
        sql = sql.strip("`").removeprefix("sql").strip()
    return sql


def execute_sql(sql):
    """拿写好的 SQL 去业务库查数——这是"执行命中数据"那一步。"""
    conn = sqlite3.connect(DB_PATH)
    try:
        cursor = conn.execute(sql)
        columns = [d[0] for d in cursor.description]
        rows = cursor.fetchall()
        return columns, rows
    finally:
        conn.close()


def answer(question, index, schema):
    """串起全链路：检索范文 → 写 SQL → 执行 → 打印。"""
    hits = retrieve(question, index)

    print("=" * 60)
    print("📎 检索到的范文：")
    for score, ex in hits:
        print(f"  [{score:.4f}] {ex['question']}")

    sql = generate_sql(question, schema, hits)
    print("\n🔧 模型生成的 SQL：")
    print(sql)

    columns, rows = execute_sql(sql)
    print("\n📊 执行结果：")
    print("  " + " | ".join(columns))
    for row in rows:
        print("  " + " | ".join(str(v) for v in row))


# ========== 4. 主流程 ==========
if __name__ == "__main__":
    examples = load_examples()
    index = build_index(examples)
    schema = build_schema()
    print(f"✅ 加载 {len(examples)} 条示例，向量 {len(index[0]['vector'])} 维")
    print(f"✅ 表结构加载完成（{len(schema)} 字符）")

    while True:
        try:
            question = input("\n你的问题（/q 退出）：").strip()
        except EOFError:
            break
        if not question or question == "/q":
            break
        answer(question, index, schema)
