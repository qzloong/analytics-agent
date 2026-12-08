"""
mcp_server.py — W11：把问数能力封装成 MCP Server（LESSON-13 落地）

一句话：W9/W10 的工具函数一个字不改，这次只是给它们套一层 MCP 的壳，
      让 Cursor / Claude Desktop 这类 AI 客户端能直接调用——换壳不换内功第 N 次。

对照 W9（换壳在哪、内功在哪）：
    W9  @tool + TOOLS 清单          →  W11  @mcp.tool() 装饰器
    W9  TOOL_REGISTRY[name](**args) →  W11  直接调 do_xxx（函数体一模一样）
    W9  客户 = 你自己的 agent        →  W11  客户 = 别人的 AI 客户端
    函数内部（查口径/查库/画图）    →  完全没变，from function_calling_demo import 复用

你一定会问的 3 个问题：
Q1：这跟 W7 的 FastAPI 啥区别？——客户不同：FastAPI 给网页用（HTTP），MCP 给 AI 客户端用（MCP 协议）。接口格式 vs 部署位置是两码事。
Q2：为什么 from mcp.server.mcpserver import？——这是官方 SDK 2.x 的新路径，旧版叫 fastmcp.FastMCP，网上老教程会误导你。
Q3：为什么要动 sys.stdout？——stdio 模式下 stdout 被 MCP 协议占用，import 时的 print 备料日志会污染协议、搞崩连接，必须先把 stdout 重定向到 stderr。

用法：
    调试：  mcp dev mcp_server.py          （打开 MCP Inspector 网页 UI）
    接入：  在 Cursor/Claude 配置里加这个 server 的启动命令
"""

import sys
import json
from pathlib import Path

# ⚠️ 关键防护：stdio 模式的铁律——stdout 只能传 MCP 协议数据，不能打印任何东西。
# function_calling_demo 在 import 时会 print 备料日志到 stdout（W9 留下的习惯）。
# 若不处理，这些日志混进协议流 = 连接崩溃。做法：把 stdout 换到 stderr，日志照出但不污染协议。
_real_stdout = sys.stdout           # 存下真正的 stdout
sys.stdout = sys.stderr             # 从现在起，所有 print 都去 stderr（人看得见，协议不受污染）

# ========== 0. 复用 W9 的工具函数（换壳不换内功）==========
# function_calling_demo 现在是同目录邻居，把本目录加进 sys.path；
# 它内部会自己从仓库根加载 .env 和备料。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from function_calling_demo import (
    do_query_caliber,
    do_query_database,
    do_calculate_metric,
    do_generate_chart,
)

# import 完成，备料日志已经安全地去 stderr 了。恢复 stdout 给协议用。
sys.stdout = _real_stdout

# ========== 1. MCP 2.x 官方 SDK ==========
# v2 把 v1 的 FastMCP 改名成 MCPServer，路径也从 fastmcp 换成 mcpserver。
# 网上 2024-2025 的教程写的是旧路径，照抄会 ModuleNotFoundError。
from mcp.server.mcpserver import MCPServer

# instructions 是给客户端模型看的"这个 server 是干嘛的"说明。
mcp = MCPServer(
    "analytics-agent",
    instructions="研发效能问数工具箱：查口径、查数据库、算指标、画图表。"
                 "问『怎么算/定义』用 query_caliber；问『具体数值』用 query_database。",
)


# ========== 2. 套壳：每个 @mcp.tool() 对应 W9 的一个 do_xxx ==========
# 注意函数体只有一行——真正逻辑全在复用的 do_xxx 里，这里只做"暴露"。
# docstring 会变成工具描述（MCP 从签名+docstring 自动生成 schema），所以写清楚。

@mcp.tool()
def query_caliber(question: str) -> str:
    """查询业务口径/定义/计算方法。当用户问『人均产出怎么算』『实习生算不算』等口径问题时使用。只返回文字口径，不返回数值。"""
    return do_query_caliber(question)


@mcp.tool()
def query_database(question: str) -> dict:
    """查询具体业务数值。当用户问『3月发布多少卡片』『各组人数』等数值/明细问题时使用。返回 columns+rows 表格数据。"""
    return do_query_database(question)


@mcp.tool()
def calculate_metric(formula: str, values: dict) -> dict:
    """计算派生指标（人均、占比、同比）。formula 是公式如『人均 = 卡片数 / 人数』，values 是数值如 {'卡片数':120,'人数':20}。不查库，数据须先由 query_database 取得。"""
    return do_calculate_metric(formula, values)


@mcp.tool()
def generate_chart(columns: list, rows: list, chart_type: str) -> dict:
    """生成图表配置。columns 是列名，rows 是数据行，chart_type 取 'bar' 或 'line'。不查库，数据须先由 query_database 取得。"""
    return do_generate_chart(columns, rows, chart_type)


# ========== 3. 启动 ==========
if __name__ == "__main__":
    # 默认 transport='stdio'（本机进程通信）。远程才用 streamable-http，本课不涉及。
    mcp.run()
