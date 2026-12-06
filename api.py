"""
api.py — W7 服务化：给 text2sql_agent 套一层 HTTP 壳（LESSON-10 落地）

一句话：把你已经跑通的核心链路，从"终端敲一行问一句"，
变成"别人发一个 HTTP 请求、拿到结构化 JSON"。核心逻辑一行不改。

============================================================
全局地图（先看这 20 行，再往下读）：
============================================================
  启动阶段：备料（只做一次）
    corpus/*.md → 切块 → 向量化 → RULES_INDEX
    examples.json → 向量化 → EXAMPLES_INDEX
    business.db → 建表语句 → SCHEMA

  请求阶段：每个 POST /ask 走三件套
    ┌─ ① 核心链路 run_core()  ─────────────────────┐
    │  检索口径 + 检索范文 → generate_sql → execute_sql │  ← 挂了就是真挂
    │  产出: sql / columns / rows                      │
    └──────────────────────────────────────────────┘
              ↓
    ┌─ ② 表格 ──────────────┐  columns + rows 直接给（白送）
    ├─ ③ 图表 build_chart() ─┤  rows 转成 ECharts 配置，不画图（Q3）
    └─ ④ 结论 summarize()   ─┘  一次额外 LLM 调用，失败就降级（Q4）

============================================================
你一定会问的 3 个问题（答案就在旁边）：
============================================================
Q: @app.post("/ask") 到底干嘛？
A: 登记"POST /ask 这个网址 → 调 ask() 这个函数"的映射。
   相当于 Spring MVC 的 @PostMapping。函数体里干什么它不管。

Q: 为什么要 POST 不用 GET？
A: 问句放 body 里，中文随便放、没有 URL 长度限制；
   "交数据让服务器算"这个语义也更适合 POST。

Q: 图表/结论失败怎么办？
A: try/except 包住整个展示层（结论 + 画图），失败就留空 / 不画图。
   核心链路（SQL 生成执行）绝不包进 try——没数据没法交付，主次不能反。
   （W7-500 事故：原来画图在 try 外，一个画图异常就把整个请求搞成 500）

用法：.venv/Scripts/python.exe api.py  然后 POST http://127.0.0.1:8000/ask
"""

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

# ★ 核心内功：从 text2sql_agent 原封不动 import —— "换壳不换内功"的实物证据
# 这些函数一个字没改，API 只是换了个入口（HTTP）和出口（JSON）调用它们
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

# ========== 1. 创建服务 + 启动即备料 ==========

app = FastAPI(title="智能问数 API", description="RAG + Text2SQL + 自纠错，三件套输出")

# 模块级代码：服务启动时执行一次，不是每个请求都重算
# 为什么？向量化很慢（要调 embedding API），不能每次请求都做一遍
print("🚀 启动备料中（向量化只需一次）...")
docs = load_documents()
RULES_INDEX = build_index(chunk_documents(docs))       # 口径料：3 块
EXAMPLES_INDEX = build_examples_index(load_examples())  # 示例料：6 条
SCHEMA = build_schema()                                 # 字段清单：5 张表
print(f"✅ 备料完成：口径 {len(RULES_INDEX)} 块 / 示例 {len(EXAMPLES_INDEX)} 条 / schema {len(SCHEMA)} 字符")


# ========== 2. 请求体模型 ==========

class AskRequest(BaseModel):
    """Pydantic 模型：FastAPI 自动把请求 body 的 JSON 转成这个对象，还帮你校验字段。
    相当于 Spring MVC 里那个接收 JSON 的 DTO / RequestBody。"""

    question: str


# ========== 3. 核心链路（换壳不换内功） ==========

def run_core(question):
    """把 text2sql_agent.answer() 里那套逻辑重排成"能返回数据"的版本。

    answer() 原本只 print 不 return——命令行够用，但 API 要拿数据包装 JSON。
    所以这里把同样的四步走一遍，最后 return 而不是 print。

    进来：question（字符串）
    出去：{"sql": 字符串, "columns": [], "rows": []}
    """
    # ① 两份料各自检索——和 answer() 一模一样
    rule_hits = retrieve(question, RULES_INDEX)
    example_hits = retrieve_examples(question, EXAMPLES_INDEX)

    # ② 拼 prompt 让模型写 SQL——直接调原函数
    sql = generate_sql(question, SCHEMA, rule_hits, example_hits)

    # ③ 执行 SQL 出数——直接调原函数
    columns, rows = execute_sql(sql)

    # ④ return 而不是 print——这就是服务化唯一改的地方
    return {"sql": sql, "columns": columns, "rows": rows}


# ========== 4. 图表配置（Q3：不画图，只给配置） ==========

def _is_numeric_column(values):
    """整列都能转 float 才算数值列——一个 False 就一票否决。

    为什么整列判断？因为列数是模型现场定的，不能假设第几列是数值。
    '2026-01' 这种日期字符串混进来，float() 会炸，所以必须先看再转。
    """
    non_null = [v for v in values if v is not None]
    if not non_null:
        return False
    for v in non_null:
        try:
            float(v)
        except (TypeError, ValueError):
            return False
    return True


def build_chart(columns, rows, chart_type):
    """把 rows 转成 ECharts 配置——纯数据转换，服务端不画任何图。

    按「语义」找列，不按「位置」猜列（这是 W7-500 事故的教训）：
      1. 先找出哪一列是数值列（整列能 float）
      2. 没有数值列 → return None，前端不画图（如"哪几个角色"返回文本）
      3. 1 个数值列 + 1 个维度列 → 单系列柱状/折线
      4. 1 个数值列 + 2 个维度列 → 多系列（按第一个维度分组，第二个做 x 轴）
         例：业务一组/二组 × 月份 × 卡片数 → 两条折线看趋势

    进来：columns / rows / chart_type（bar 或 line）
    出去：ECharts 配置字典，或 None（无数值，不该画图）
    """
    if not columns or not rows:
        return None

    # 转置：列 → 该列所有行的值
    col_values = {c: [row[i] for row in rows] for i, c in enumerate(columns)}
    numeric_cols = [c for c in columns if _is_numeric_column(col_values[c])]
    if not numeric_cols:
        return None  # 纯文本结果没有数值轴，画不了也不该画

    value_col = numeric_cols[0]
    dim_cols = [c for c in columns if c != value_col]
    value_idx = columns.index(value_col)

    # 多系列：两个及以上维度列，一个做 x 轴、另一个做分组
    #   W7-demo 事故：模型列顺序不稳定（month|team|cnt 或 team|month|cnt），
    #   不能按"第一个/最后一个"猜。按语义找：带时间特征的列做 x 轴（趋势图才有意义）
    if len(dim_cols) >= 2:
        time_words = ("month", "date", "time", "year", "月份", "日期", "时间", "年")
        time_cols = [c for c in dim_cols if any(w in c.lower() for w in time_words)]
        x_col = time_cols[0] if time_cols else dim_cols[-1]
        group_col = next(c for c in dim_cols if c != x_col)
        g_idx, x_idx = columns.index(group_col), columns.index(x_col)
        x_values = sorted({str(row[x_idx]) for row in rows})  # 月份等时间维度要排序
        grouped = {}
        for row in rows:
            g = str(row[g_idx])
            x = str(row[x_idx])
            v = row[value_idx]
            grouped.setdefault(g, {})[x] = float(v) if v is not None else 0
        series = [
            {"name": g, "data": [mapping.get(x, 0) for x in x_values]}
            for g, mapping in grouped.items()
        ]
        return {
            "type": chart_type,
            "xAxis": x_values,
            "series": series,
            "multi": True,
            "name": value_col,
        }

    # 单系列：有维度列就用它做 x，没有就用行号占位
    if dim_cols:
        x_idx = columns.index(dim_cols[0])
        x_axis = [str(row[x_idx]) for row in rows]
    else:
        x_axis = [str(i + 1) for i in range(len(rows))]
    data = [float(row[value_idx]) if row[value_idx] is not None else 0 for row in rows]
    return {
        "type": chart_type,
        "xAxis": x_axis,
        "series": [{"name": value_col, "data": data}],
        "multi": False,
        "name": value_col,
    }


# ========== 5. 结论 + 选图（一次额外的 LLM 调用） ==========

def summarize_and_chart_type(question, columns, rows):
    """让模型看一眼问题和数据，同时产出：图表类型 + 一句人话结论。

    用阶段一学过的 JSON Mode（response_format）保证返回可解析的结构。
    进来：question / columns / rows
    出去：{"type": "bar"|"line", "conclusion": "..."}
    """
    data_text = "\n".join(" | ".join(str(v) for v in row) for row in rows[:20])
    resp = chat_client.chat.completions.create(
        model=CHAT_MODEL,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "你是数据分析助手。根据用户问题和查询结果，返回 JSON：\n"
                    '{"type": "bar"或"line", "conclusion": "一句中文结论"}\n'
                    "比大小、排名用 bar；看时间趋势用 line。结论要含具体数字。"
                ),
            },
            {
                "role": "user",
                "content": f"问题：{question}\n列名：{columns}\n数据：\n{data_text}",
            },
        ],
    )
    return json.loads(resp.choices[0].message.content)


# ========== 6. HTTP 入口：装饰器登记映射，函数体调核心 ==========

@app.post("/ask")
def ask(req: AskRequest):
    """POST /ask 的处理函数——相当于 Spring MVC 的 Controller 方法。

    装饰器管入口映射；函数体管：接参 → 调核心 → 包三件套返回。

    关键顺序（Q4/C 的答案，写代码时最容易搞反）：
      核心链路 run_core() 在 try 外面 —— 它挂了就是真失败
      结论调用 summarize() 在 try 里面 —— 它挂了就降级，不拖垮核心
    """
    question = req.question  # 从 HTTP body 取出问题（新壳）

    # ① 核心链路：故意不包 try。SQL 生成/执行失败应该让请求失败，
    #    因为没数据就没法交付——吞掉它等于骗用户。
    core = run_core(question)

    # ② 表格：白送的，columns + rows 直接给
    table = {"columns": core["columns"], "rows": core["rows"]}

    # ③④ 图表 + 结论都是展示层，全部包进 try——挂了只丢图/结论，核心数据不动
    #    W7-500 事故教训：原来图表构建在 try 外，一个画图异常直接让整个请求 500
    chart = None
    conclusion = ""
    chart_type = "bar"

    try:
        extra = summarize_and_chart_type(question, core["columns"], core["rows"])
        chart_type = extra.get("type", "bar")
        if chart_type not in ("bar", "line"):  # 模型偶尔乱写，兜一下
            chart_type = "bar"
        conclusion = extra.get("conclusion", "")
    except Exception as e:
        # 结论调用挂了：图还想画，退回默认柱状图
        print(f"⚠️ 结论生成失败，已降级：{e}")

    try:
        chart = build_chart(core["columns"], core["rows"], chart_type)
    except Exception as e:
        # 画图也挂了：chart=None，前端只显示表格和结论，不再 500
        print(f"⚠️ 图表构建失败，已降级：{e}")

    # ⑤ 一次请求，三件套全回来
    return {
        "question": question,
        "sql": core["sql"],
        "table": table,
        "chart": chart,
        "conclusion": conclusion,
    }


@app.get("/health")
def health():
    """健康检查：运维/面试官确认服务活着的最简单入口。"""
    return {"status": "ok", "service": "analytics-agent"}


@app.get("/", response_class=HTMLResponse)
def index():
    """根路径返回聊天前端页面——让服务自己托管 UI，一个网址全搞定。

    为什么让后端托管而不是直接双击 html 打开？
      双击打开是 file:// 协议，浏览器会因为跨域(CORS)拦掉对 /ask 的请求。
      由同一个服务发页面、又接请求，同源，跨域问题消失。
    """
    html_path = Path(__file__).parent / "web" / "index.html"
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
