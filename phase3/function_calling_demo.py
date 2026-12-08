"""
function_calling_demo.py — W9 最小版：让模型自己填调用单（LESSON-11 落地）

这一版只挂两个工具：query_caliber（查口径）、query_database（查数值）。
目的不是功能全，是让你看清 Function Calling 的完整循环：

    发工具清单 → 模型填调用单 → 你的代码执行 → 结果回灌 → 模型再决定

关键点（全文最重要的一句）：
    模型不执行你的函数。它只吐出"我要调 X，参数是 Y"这张单子，
    真正 invoke 的是下面 TOOL_REGISTRY 那行——你的代码。

复用关系（换壳不换内功，第 N 次了）：
    工具内部调的还是 02-analytics-agent 那套现成函数（retrieve / generate_sql / execute_sql），
    一个字没改，只是这次由"模型填的单"来驱动，而不是 run_core 写死的顺序。

用法：.venv/Scripts/python.exe function_calling_demo.py
"""

import os
import sys
import json
from pathlib import Path

from dotenv import load_dotenv

# ========== 0. 复用仓库根的核心代码 ==========
# 本文件在 <仓库根>/phase3/，核心代码在仓库根（parent.parent）。
# 把仓库根加进 sys.path，import 它那套函数——路径用 __file__ 锚定，不受 cwd 影响。
CORE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CORE_DIR))

# .env 在仓库根下。load_dotenv() 默认从 cwd 找，这里在 phase3 跑会找不到，
# 所以显式指定路径——否则 chat_client 的 api_key 是 None。
load_dotenv(CORE_DIR / ".env")

# 现在才能 import 02 的模块（它们内部会建 client，依赖上面的 key）
from text2sql_agent import (
    load_documents,
    chunk_documents,
    build_index,
    retrieve,
    load_examples,
    build_examples_index,
    retrieve_examples,
    build_schema,
    generate_sql,
    execute_sql,
    chat_client,
    CHAT_MODEL,
)
# 画图和算指标这两个工具直接复用 api.py 现成的——"换壳不换内功"第 N 次。
# 注意：import api 会顺带执行它的模块级备料（向量化），所以下方本文件的备料会打两次。
# 那是无害的重复（同一份料算两遍），W9 最小版先容忍；W10 真正收口时再抽成共享模块。
from api import build_chart
from openai import OpenAI

# ========== 1. 启动备料（和 api.py 一模一样，向量化只做一次）==========
print("🚀 启动备料中...")
RULES_INDEX = build_index(chunk_documents(load_documents()))       # 口径料
EXAMPLES_INDEX = build_examples_index(load_examples())            # 示例料
SCHEMA = build_schema()                                           # 表结构
print(f"✅ 备料完成：口径 {len(RULES_INDEX)} 块 / 示例 {len(EXAMPLES_INDEX)} 条 / schema {len(SCHEMA)} 字符")

# rag_demo 的 answer() 只 print 不 return，这里要让工具返回文本，
# 所以用同一个 embed_client 自己拼一次（逻辑照抄 rag_demo，只是 return 而非 print）
embed_client = OpenAI(
    api_key=os.getenv("SILICONFLOW_API_KEY"),
    base_url="https://api.siliconflow.cn/v1",
)


# ========== 2. 两个工具函数：真正的执行逻辑（复用旧代码）==========

def do_query_caliber(question):
    """工具①：查口径。检索口径文档 → 拼资料 → 让模型基于资料答文字。"""
    hits = retrieve(question, RULES_INDEX)
    context = "\n\n".join(f"【{c['filename']}】{c['text']}" for _, c in hits)
    resp = chat_client.chat.completions.create(
        model=CHAT_MODEL,
        messages=[
            {
                "role": "system",
                "content": "你是研发效能口径助手。只根据资料回答，资料没有的明确说不知道。\n\n" + context,
            },
            {"role": "user", "content": question},
        ],
    )
    return resp.choices[0].message.content.strip()


def do_query_database(question):
    """工具②：查数值。检索口径+范文 → 写 SQL → 执行，返回表格数据。"""
    rule_hits = retrieve(question, RULES_INDEX)
    example_hits = retrieve_examples(question, EXAMPLES_INDEX)
    sql = generate_sql(question, SCHEMA, rule_hits, example_hits)
    columns, rows = execute_sql(sql)
    return {"sql": sql, "columns": columns, "rows": rows}


def do_calculate_metric(formula, values):
    """工具③：算派生指标。把 formula 里的键替换成 values 的数，做算术。

    demo 版用受控 eval——只开放算术，禁用所有 builtins。
    生产环境要写专门的表达式解析器，别用 eval（这里教学演示，够用）。
    """
    expr = formula
    if "=" in expr:                      # 模型可能填"人均 = 卡片数 / 人数"，只取右边
        expr = expr.split("=")[-1].strip()
    for key, value in values.items():    # 卡片数→120, 人数→20
        expr = expr.replace(str(key), str(value))
    result = eval(expr, {"__builtins__": {}}, {})
    return {"formula": formula, "values": values, "result": round(float(result), 2)}


def do_generate_chart(columns, rows, chart_type):
    """工具④：画图。把表格数据转成 ECharts 配置，复用 api.py 的 build_chart。"""
    chart = build_chart(columns, rows, chart_type)
    return {
        "chart": chart,
        "note": "结果无数值列，未生成图表" if chart is None else "已生成图表配置",
    }


# 工具注册表：模型的调用单里写了 name，就从这里找到真正的函数去执行。
# 这就是 Java 里的"按名字分发 / 策略路由"——只不过分发指令来自模型。
TOOL_REGISTRY = {
    "query_caliber": do_query_caliber,
    "query_database": do_query_database,
    "calculate_metric": do_calculate_metric,
    "generate_chart": do_generate_chart,
}


# ========== 3. 工具清单：发给模型的"菜单"（JSON Schema）==========
# description 是给模型看的"选中条件"——决定用户问什么话时该点哪道菜。
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "query_caliber",
            "description": "当用户询问口径、定义、计算方法时使用，例如『人均产出怎么算』『哪些角色算进口径』『实习生算不算』。返回口径文档的文字答案。注意：只回答『怎么算』，不提供具体数值；要数值请用 query_database。",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "用户关于口径/定义的问题"}
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_database",
            "description": "当用户询问具体的业务数值或数据明细时使用，例如『3月发布卡片数』『各组开发人数』『趋势数据』。返回原始表格数据（columns + rows）。注意：若问的是『怎么算/口径/定义』，请改用 query_caliber。",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "用户要查的自然语言问题"}
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_metric",
            "description": "当用户需要派生指标计算（人均、占比、同比）时使用。输入：已查到的数值（分子、分母）和计算公式。返回：计算结果数值。注意：本工具不查询数据库——数据须先由 query_database 取得，公式可由 query_caliber 获得。",
            "parameters": {
                "type": "object",
                "properties": {
                    "formula": {"type": "string", "description": "计算说明，如『人均 = 卡片数 / 人数』"},
                    "values": {"type": "object", "description": "公式所需数值，如 {\"卡片数\":120,\"人数\":20}"},
                },
                "required": ["formula", "values"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_chart",
            "description": "当用户要求画图/看图/趋势可视化时使用，例如『画成图』『趋势图』『对比一下』。输入：已查到的表格数据（columns + rows）和图表类型。返回：ECharts 配置 JSON。注意：本工具不查询数据库——数据须先由 query_database 取得。",
            "parameters": {
                "type": "object",
                "properties": {
                    "columns": {"type": "array", "items": {"type": "string"}, "description": "表格列名"},
                    "rows": {"type": "array", "items": {"type": "array"}, "description": "表格数据行"},
                    "chart_type": {"type": "string", "enum": ["bar", "line"], "description": "柱状图或折线图"},
                },
                "required": ["columns", "rows", "chart_type"],
            },
        },
    },
]


# ========== 4. 主循环：填单 → 执行 → 回灌 → 再决定 ==========
def agent_loop(question):
    messages = [{"role": "user", "content": question}]

    # 最多 6 轮，防止模型反复填单死循环（真实系统必须有这个护栏）
    for step in range(1, 7):
        print(f"\n{'=' * 60}\n🔁 第 {step} 轮：问模型下一步\n{'=' * 60}")

        resp = chat_client.chat.completions.create(
            model=CHAT_MODEL,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",   # 让模型自己决定调不调、调哪个
        )
        msg = resp.choices[0].message

        # 情况 A：模型填了调用单
        if msg.tool_calls:
            # 先把模型这条"填单消息"原样加入对话（API 要求：assistant 消息要在 tool 结果之前）
            messages.append(msg)
            for tc in msg.tool_calls:
                name = tc.function.name
                args = json.loads(tc.function.arguments)   # arguments 是 JSON 字符串，要解析
                print(f"📝 模型填单：{name}({args})")

                # 真正执行——模型没碰你的函数，是这一行在调
                result = TOOL_REGISTRY[name](**args)
                preview = str(result)
                print(f"⚙️  代码执行结果：{preview[:200]}{'...' if len(preview) > 200 else ''}")

                # 结果回灌：把执行结果作为 tool 消息塞回去，模型下一轮才看得到
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })
            # 回到循环顶部，让模型看到结果后决定下一步
            continue

        # 情况 B：模型没填单，说明它认为可以回答了——输出最终答案
        print(f"\n💬 最终回答：\n{msg.content}")
        return msg.content

    print("\n⚠️ 达到 6 轮上限，停止（防止死循环的护栏生效）")
    return None


# ========== 5. 演示入口 ==========
if __name__ == "__main__":
    questions = [
        "人均产出是怎么算的？",              # 期望：只调 query_caliber
        "业务一组2026年3月发布多少卡片？",    # 期望：只调 query_database
        "把业务一组2026年各月卡片数画成折线图",  # 期望：query_database → generate_chart（串联）
    ]
    for q in questions:
        print(f"\n{'#' * 60}\n❓ 用户问题：{q}\n{'#' * 60}")
        agent_loop(q)
