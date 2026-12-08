"""
langgraph_demo.py — W10：把 W9 手写的循环，翻译成一张图（LESSON-12 落地）

一句话：W9 的 agent_loop 本质是张图，只是用 for + if 手写的。
       LangGraph 不是发明新东西，是把你手写的那套用框架表达出来。

对照关系（课文第 2、3 节）：
    W9 手写 for 循环      →  compile() 后的图，框架驱动流转
    W9 的 if msg.tool_calls →  should_continue 条件边
    W9 的 do_xxx 函数      →  llm_call / tool_node 两个节点
    W9 的 messages 列表    →  AgentState 里的 messages 字段
    W9 手动 messages.append →  operator.add 自动合并
    W9 的 range(1,7) 护栏  →  invoke 时的 recursion_limit 参数

你一定会问的 3 个问题：
Q1：这跟 W9 的 agent_loop 有什么区别？——功能一模一样，区别在"谁控制流转"：
    W9 是你写 for 亲自驱动；W10 是框架按图驱动，你只声明节点和边。
Q2：那我图个啥？——循环、状态合并这些脏活框架接管了，才有资格加
    断点续跑、人在环路、可视化这些手写做不到的能力（这章先不展开）。
Q3：怎么证明它俩一样？——跑最后三个问题，输出跟 W9 的 agent_loop 逐字对照。

复用（换壳不换内功第 N 次）：
    四个工具函数 + TOOLS 清单 + 备料，全部直接从 function_calling_demo import。
    import 会触发它跑一次备料（无害的重复，同一份料算两遍）。

用法：.venv/Scripts/python.exe langgraph_demo.py
"""

import os
import sys
import json
import operator
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from typing_extensions import Annotated, TypedDict

from langchain_openai import ChatOpenAI
from langchain.messages import AnyMessage, HumanMessage, AIMessage, ToolMessage
from langgraph.graph import StateGraph, START, END

# ========== 0. 复用 W9 的一切（工具 + 工具清单 + 备料）==========
# function_calling_demo 在 02 的 sys.path 已就位、.env 已加载；
# 本文件从它 import，它会顺带跑一次备料——这正是"import 会执行模块级代码"的真实例子。
from function_calling_demo import TOOLS, TOOL_REGISTRY

CORE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(CORE_DIR / ".env")


# ========== 1. State：流转的数据（= W9 的 messages 列表）==========
class AgentState(TypedDict):
    # Annotated[list, operator.add]：节点返回的 messages 是"增量"，框架自动追加，
    # 而不是后者覆盖前者——这就是 W9 手写 messages.append(...) 的框架版。
    messages: Annotated[list[AnyMessage], operator.add]
    # 一个普通计数字段：记问了模型几轮，纯粹为了打印对照。普通字段默认"覆盖"。
    llm_calls: int
    # W10 新增：校验回路的重试计数。校验节点决定打回时 +1，防止无限打回。
    validation_retries: int
    # 校验结果：合格 True / 打回 False。条件边 after_validate 读它决定走 END 还是回炉。
    validation_ok: bool


# ========== 2. 模型 + 绑工具 ==========
# W9 用原生 OpenAI SDK 的 chat.completions.create(tools=...)，手写解析 tool_calls。
# W10 换成 LangChain 的 ChatOpenAI + bind_tools：工具清单绑到模型上，
# 模型返回的 AIMessage 直接带结构化的 tool_calls（省掉手写 json.loads）。
model = ChatOpenAI(
    api_key=os.getenv("DEEPSEEK_API_KEY"),
    base_url="https://api.deepseek.com",
    model="deepseek-chat",
    temperature=0,
)
model_with_tools = model.bind_tools(TOOLS)


# ========== 3. 节点：执行单元（= W9 循环体里的代码块）==========
def llm_call(state: AgentState):
    """节点①：问模型下一步——填单还是直接回答。对应 W9 agent_loop 第 208-214 行。"""
    n = state.get("llm_calls", 0) + 1
    print(f"\n{'=' * 60}\n🔁 第 {n} 轮：问模型下一步（llm_call 节点）\n{'=' * 60}")
    msg = model_with_tools.invoke(state["messages"])
    return {"messages": [msg], "llm_calls": n}


def tool_node(state: AgentState):
    """节点②：执行模型填的单子。对应 W9 agent_loop 第 220-235 行。"""
    last = state["messages"][-1]
    results = []
    for tc in last.tool_calls:                      # AIMessage.tool_calls 已是 dict，不用 json.loads
        name = tc["name"]
        args = tc["args"]                           # 探针确认：DeepSeek 返回的 args 是 dict
        print(f"📝 模型填单：{name}({args})")

        result = TOOL_REGISTRY[name](**args)        # ← 唯一真正执行你函数的地方（跟 W9 同一行）
        preview = str(result)
        print(f"⚙️  代码执行结果：{preview[:200]}{'...' if len(preview) > 200 else ''}")

        # ToolMessage 的 content 必须是字符串，字典要 json.dumps（跟 W9 回灌那行一致）
        results.append(ToolMessage(
            content=json.dumps(result, ensure_ascii=False, default=str),
            tool_call_id=tc["id"],                  # 靠这个 id 对上是哪张单
        ))
    return {"messages": results}


# ========== 4. 校验节点 + 条件边 ==========
def validate(state: AgentState):
    """校验节点：检查模型的最终回答"合格不合格"。这是 W9 手写循环里没有的独立环节。

    为什么值得单独做个节点？因为校验逻辑会变（今天查空回答，明天查数字合理性、查幻觉），
    独立成节点后你只改这个函数，图的主干一个字不动——这就是图的"可维护性"。
    """
    last = state["messages"][-1]
    text = (last.content or "").strip()
    retries = state.get("validation_retries", 0)

    # 校验规则（demo 版，两条）：答不出东西 / 答得太敷衍
    bad = (not text) or (len(text) < 10)
    if bad and retries < 2:                       # 最多打回 2 次，防无限重来
        print(f"🔎 校验未通过（第 {retries + 1} 次）：回答为空/过短，打回重答")
        # 追加一条"用户追问"，逼模型下一轮重新组织答案；注意这不是 tool 消息，是普通 user 消息
        return {
            "messages": [HumanMessage(content="你的回答不合格（为空或过短）。请基于已拿到的数据，给出完整明确的回答。")],
            "validation_retries": retries + 1,
            "validation_ok": False,
        }
    print("🔎 校验通过：回答合格")
    return {"validation_ok": True}


def should_continue(state: AgentState) -> Literal["tool_node", "validate"]:
    """问完模型后分叉：填了单 → 执行工具；没填单 → 先送校验，不直接交卷。"""
    last = state["messages"][-1]
    if last.tool_calls:
        return "tool_node"
    return "validate"                             # ← W10 新增：最终答案先过校验关


def after_validate(state: AgentState) -> Literal["llm_call", END]:
    """校验后分叉：合格 → END 交卷；不合格 → 回 llm_call 重答（这就是"校验回路"）。"""
    if state.get("validation_ok", False):
        return END
    return "llm_call"


# ========== 5. 拼图 + 编译 ==========
builder = StateGraph(AgentState) # 开始先建立定义流转的数据，AgentState
builder.add_node("llm_call", llm_call)# 建立节点，k-v的形式吧，前面是图上点的名字，llm_call是实际干活的函数
builder.add_node("tool_node", tool_node)# 建立节点，k-v的形式吧，前面是图上点的名字，tool_node是实际干活的函数
builder.add_node("validate", validate) # 建立节点，k-v的形式吧，前面是图上点的名字，validate是实际干活的函数           # ← W10 新增节点
#到目前位置图上已经建立好三个节点
builder.add_edge(START, "llm_call") #定义入口该走的第一个节点                             # 入口 → 问模型
builder.add_conditional_edges("llm_call", should_continue,        # 问完模型后分叉
                              ["tool_node", "validate"]) # 确定是执行填单还是回答
builder.add_edge("tool_node", "llm_call")  # 工具环：执行工具 → 把结果塞回 messages → 回到问模型
# 【删掉这行的后果 · 分析题笔记】
#   - compile() 不报错：无出边节点 = 隐式连到 END，图"合法但不完整"
#   - 折线图问题断在 tool_node：query_database 查完就结束，模型没机会被问第二次，
#     generate_chart 不调用 → 图不画
#   - result["messages"][-1] 是 ToolMessage，content = 原始 JSON（给模型看的，不是给人看的）
#     用户看到的"最终回答"会是一串数据库返回，而不是人话
builder.add_conditional_edges("validate", after_validate,        # 校验后分叉（校验环）
                              ["llm_call", END])

# compile() 不是编译成机器码，是把声明的节点和边组装成可执行图对象。
# 类比 Java：像 Spring 把注解配置组装成 Bean 容器。
agent = builder.compile()


# ========== 6. 演示入口 ==========
def run(question):
    print(f"\n{'#' * 60}\n❓ 用户问题：{question}\n{'#' * 60}")
    # recursion_limit = W9 的 range(1,7) 护栏。注意单位不同：
    #   W9 数的是"轮"，W10 数的是"super-step"（每轮 llm+tool 算 2 步），所以给 15。
    result = agent.invoke(
        {"messages": [HumanMessage(content=question)], "llm_calls": 0,
         "validation_retries": 0, "validation_ok": False},
        config={"recursion_limit": 15},
    )
    final = result["messages"][-1].content
    print(f"\n💬 最终回答：\n{final}")
    return final


if __name__ == "__main__":
    questions = [
        "人均产出是怎么算的？",                    # 期望：只调 query_caliber
        "业务一组2026年3月发布多少卡片？",          # 期望：只调 query_database
        "把业务一组2026年各月卡片数画成折线图",     # 期望：query_database → generate_chart（串联）
    ]
    for q in questions:
        run(q)
