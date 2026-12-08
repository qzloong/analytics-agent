# 阶段三：从工具到智能体（W9–W11）

同一个问数内核（`../text2sql_agent.py` 等），这里展示它如何一步步被"智能体化"——
每一版都复用同一批工具函数，只是**调度权**和**对外形态**在变。

```
W9  Function Calling  →  W10  LangGraph 编排  →  W11  MCP Server
模型自己选工具          框架驱动多步+校验        开放给外部 AI 客户端
（你自己调）            （框架替你调）            （别人来调）
```

---

## 三个脚本

| 文件 | 一句话 | 关键机制 |
|---|---|---|
| `function_calling_demo.py` | 手写 agent 循环：模型填调用单 → 代码执行工具 → 结果回灌 | `messages` / `tool_calls` / `tool_call_id` 配对 |
| `langgraph_demo.py` | 同一流程用图声明：节点 + 边 + 条件边，框架驱动流转 | `StateGraph` / `operator.add` / 校验回路 / `recursion_limit` |
| `mcp_server.py` | 把工具封成 MCP Server，供 Cursor / Claude 等外部客户端调用 | `@mcp.tool()` / stdio / stdout 隔离 |

**一条主线（换壳不换内功）**：`do_query_caliber` / `do_query_database` 这些工具函数的
函数体从 W9 到 W11 一个字没改；变的只是外面那层壳——
`@tool` + 手写清单 → 图的节点 → `@mcp.tool()` 装饰器。

---

## 运行

依赖：仓库根已装的 venv（含 `langgraph` / `langchain-openai` / `mcp` 2.x）。
密钥：从仓库根 `.env` 读取（`DEEPSEEK_API_KEY` / `SILICONFLOW_API_KEY`）。

```bash
cd 02-analytics-agent/phase3
../.venv/Scripts/python.exe function_calling_demo.py   # W9：看模型自主选工具
../.venv/Scripts/python.exe langgraph_demo.py          # W10：看图的多步流转
../.venv/Scripts/python.exe mcp_server.py              # W11：启动 MCP Server（stdio）
```

W11 调试建议用官方 Inspector（能列工具、手动点调用）：

```bash
npx -y @modelcontextprotocol/inspector@2.18.0
# Add Servers → Add manually，Command 填上面 venv 的 python.exe 绝对路径，
# Arguments 填 mcp_server.py，Working directory 填本目录（phase3）
```

> 坑记：`mcp dev` 会用 `uv` 启动 server，未装 uv 的机器会连接失败；用上面的
> Inspector 手动配置方式绕开。stdio 模式下 stdout 被协议占用，脚本里的
> "存 → 换 → 恢复"三招把 import 备料日志导到 stderr，避免污染协议。
