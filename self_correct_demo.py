"""
self_correct_demo.py — W6 主线二：报错重试自纠错 + 故障注入对照实验

================================================================================
【先给你一张全局地图】——你现在在哪个位置、数据往哪流
================================================================================

    main() 开场：准备两份"料" + 一份"说明书"
        ├─ corpus/*.md  →  load_documents → chunk_documents → build_index
        │                  → rules_index（口径索引：拿问题查"规则块"）
        ├─ business.db  →  build_schema
        │                  → schema（表结构字符串：CREATE TABLE 原文）
        └─ examples.json → load_examples → build_examples_index
                           → examples_index（范文索引：拿问题查"问题→SQL 对"）

    然后做三场实验（同一道题：业务一组 2026 年 3 月人均产出）：
        实验 0【基线】：好范文 → 生成 SQL → 执行 → 对 ✅
                        （证明这道题本来能答对，才有资格做对照）

        实验 1【故障注入】：把范文里 story_cards 改坏成 story_card（只改内存）
                        → 固定"模型第一轮照抄坏 SQL"
                        → 关自纠错 → 执行报错 → 直接挂 ❌

        实验 2【自纠错】：同样的坏 SQL → 执行报错
                        → 把"报错 + schema"一起喂回模型 → 重写 → 执行 → 救回 ✅

    三场实验唯一变量 = self_correct 这个开关（控制变量法）。

================================================================================
【你一定会问的 3 个问题】——先把答案放在问题旁边
================================================================================

Q1："这跟阶段一的异常重试有什么关系？"
  骨架一模一样：生成 → 执行 → 报错 → 带着报错重试 → 成功就返回。
  只是"执行"从调 API 换成了跑 SQL，"错误信息"从网络异常换成了数据库报错。

Q2："为什么不直接喂报错，还要把 schema 带上？"
  因为报错只说"story_card 这张表不存在"，没说正确的是什么。
  正确答案 story_cards 在 schema 里——报错给方向，schema 给答案，缺一不可。
  （这就是你前面追问出来、我自己讲漏的那一半。）

Q3："为什么要 forced_first_sql 这个参数，不能直接让模型照抄坏范文吗？"
  试过了，不行——schema 完整时模型看到范文和 schema 冲突，会自己选对的，
  第一轮就答对了，自纠错根本没上场机会。所以把"照抄坏 SQL"这个前提固定住
  （类似单元测试里 mock 掉不可控依赖），只测后半段纠错，变量才唯一。

用法：.venv/Scripts/python.exe self_correct_demo.py
"""

# 复用 text2sql_agent.py 里已经跑通的函数——"换料不换骨架"第三次复用。
# 这 9 个函数一个字没改：检索、建索引、读表结构、执行 SQL、调模型全是现成的。
# 本文件只新增"重试循环"和"故障注入"这两件事。
from text2sql_agent import (
    load_documents, chunk_documents, build_index, retrieve,          # 口径 RAG 四件套
    load_examples, build_examples_index, retrieve_examples,          # 范文检索三件套
    build_schema, execute_sql, chat_client, CHAT_MODEL,              # 表结构 + 执行 + 模型
)

# 重试上限 = 3：防"模型反复写同一条错 SQL"原地打转，也控成本（每次重试都真调模型）。
# 对应你 Q2 的结论：设 100 等于允许用户干等 100 次，事实卡死。
MAX_RETRIES = 3


def generate_sql(question, schema, rule_hits, example_hits, last_error=""):
    """把"问题 + 三份上下文"拼成 prompt，让模型吐一条 SQL 字符串。

    【谁调它】answer_with_retry 的循环里，每一轮都调一次（除了强制坏 SQL 的第一轮）。
    【进来什么】
        question     : 用户的中文问题（字符串）
        schema       : business.db 里所有 CREATE TABLE 原文（字符串，权威真相）
        rule_hits    : [(相似度, 口径块), ...]  例：(0.6062, {"filename":..., "text":...})
        example_hits : [(相似度, 示例对), ...]  例：(0.8595, {"question":..., "sql":...})
        last_error   : 上一轮执行报错文本；第一轮是 ""（空字符串 = 没有报错）
    【出去什么】一条 SQL 字符串，例如：
        "SELECT ROUND(...) FROM story_cards c ... WHERE t.team_name='业务一组'"
    """

    # ① 把检索到的口径块拼成一段文字。
    # 每个块前面标【来源：文件名】，模型若写错能追溯是哪篇文档的口径。
    # 注意这里用的是运行时检索出来的 rule_hits —— 改口径只改 md 文件，代码不动。
    rules = "\n\n".join(
        f"【来源：{c['filename']}】\n{c['text']}" for _, c in rule_hits
    )

    # ② 把检索到的范文拼成 few-shot 示例。
    # 格式是"问题：X / SQL：Y"，模型照着这个格式学会"这类问题写这种 SQL"。
    few_shot = "\n\n".join(
        f"问题：{e['question']}\nSQL：{e['sql']}" for _, e in example_hits
    )

    # ③ 报错块 —— 自纠错的"新信息"，第一轮为空所以跳过。
    # 第二轮起 last_error 可能是 "no such table: story_card"。
    # 关键那句"示例 SQL 里的名字可能有误，以表结构为准"：
    #   范文是人为维护、可能被改坏的；schema 来自真实数据库，才是权威。
    #   只喂报错不喂 schema，模型知道错了也不知道改成什么（你追问出来的那层）。
    error_block = ""
    if last_error:
        error_block = (
            f"\n【上一次执行的报错】\n{last_error}\n"
            "这条 SQL 执行报错了。请以【表结构】里真实存在的表名和字段名为准重写——"
            "示例 SQL 里的名字可能有误，不要照抄错的名字。只输出新 SQL，不要解释。\n"
        )

    # ④ 组装成完整 prompt。system 里四块内容各司其职：
    #    角色指令（稳定，写死） + 口径（易变，检索） + 表结构（权威） + 范文（参考）
    #    + 报错（仅重试时有）。最后用字符串拼接把 error_block 追加到末尾。
    messages = [
        {
            "role": "system",
            "content": (
                "你是研发效能问数助手。根据口径资料、表结构和示例，把用户问题"
                "转换成一条 SQLite SQL 语句。\n"
                "口径以【口径资料】为准，资料里没有的规则不要臆想。\n"
                "只输出 SQL 本身，不要解释、不要代码块标记。\n\n"
                f"【口径资料（动态检索）】\n{rules}\n\n"
                f"【表结构】\n{schema}\n\n【示例】\n{few_shot}"
                + error_block
            ),
        },
        # user 消息只放原始问题，别的信息全在 system 里。
        {"role": "user", "content": question},
    ]

    # ⑤ 真调一次大模型（这里开始花钱、开始耗时）。
    resp = chat_client.chat.completions.create(model=CHAT_MODEL, messages=messages)
    sql = resp.choices[0].message.content.strip()

    # ⑥ 清洗：模型爱包 ```sql ... ``` 代码块，剥掉标记只留 SQL 本身。
    if sql.startswith("```"):
        sql = sql.strip("`").removeprefix("sql").strip()
    return sql


def answer_with_retry(question, schema, rule_hits, example_hits,
                      self_correct=True, max_retries=MAX_RETRIES,
                      forced_first_sql=None):
    """执行 SQL，报错就把报错喂回去重试。整个自纠错的引擎就在这个循环里。

    【谁调它】main 里三次实验都调它，靠参数不同区分：
        基线       : self_correct=False, 不给 forced_first_sql
        对照组     : self_correct=False, forced_first_sql=坏 SQL
        实验组     : self_correct=True,  forced_first_sql=坏 SQL

    【参数】
        self_correct    : 开关。True=报错后重试；False=报错即放弃（实验对照组）
        max_retries     : 最多试几轮（这里是 3）
        forced_first_sql: 故障注入用。给值则第 1 轮直接用它，不让模型生成——
                          把"模型照抄坏范文"这个不可控前提固定成确定输入。

    【返回】一个字典，例如：
        成功: {"ok": True,  "sql": "...", "rows": [("业务一组", 6.0)], "attempts": 2}
        失败: {"ok": False, "sql": "...", "error": "no such table: story_card", "attempts": 1}
    """

    # 循环外两个"跨轮次状态"变量 —— 这是自纠错能记住上一轮错误的关键。
    last_error = ""   # 上一轮的报错文本；第 1 轮为空，第 2 轮起有值
    sql = ""          # 当前轮要执行的 SQL；每轮都会被覆盖

    # for 循环：attempt 从 1 数到 max_retries。每一轮 = "生成 → 执行 → 成功或记下报错"。
    for attempt in range(1, max_retries + 1):

        # ── 第 1 步：拿到这一轮要执行的 SQL ──────────────────────────────
        if attempt == 1 and forced_first_sql:
            # 故障注入专用：第 1 轮跳过模型生成，直接用我们指定的坏 SQL。
            # 模拟"模型照抄了被改坏的范文"这个真实场景。
            sql = forced_first_sql
        else:
            # 正常路径：调模型生成。注意 last_error 作为参数传进去——
            # 第 1 轮是 ""（正常生成）；第 2 轮起带着报错（自纠错生效）。
            # schema 每次都在 generate_sql 内部整套带上，从未缺席。
            sql = generate_sql(question, schema, rule_hits, example_hits, last_error)

        # ── 第 2 步：拿 SQL 去 business.db 真执行 ────────────────────────
        try:
            columns, rows = execute_sql(sql)
            # 没抛异常 = 执行成功。立即返回，循环结束（成功不需要重试）。
            # attempts 记录"第几轮成功的"，实验组通常是 2（第 1 轮坏、第 2 轮改对）。
            return {"ok": True, "sql": sql, "rows": rows, "attempts": attempt}

        except Exception as e:
            # 抛异常 = SQL 有问题（如表名不存在）。execute_sql 不吞异常，这里接住。
            last_error = str(e)   # 存下报错文本，下一轮要喂给模型
            print(f"    第 {attempt} 次执行报错：{last_error}")

            # ── 第 3 步：决定要不要重试 —— 这里就是实验的"开关" ──────────
            if not self_correct:
                # 对照组：报错即放弃，break 跳出循环，直接走到函数末尾返回失败。
                print("    [关自纠错] 报错即放弃，不再重试")
                break

            if attempt < max_retries:
                # 实验组：还有次数就打印提示，然后 for 进入下一轮——
                # 下一轮 generate_sql 会带上 last_error + schema，让模型重写。
                print("    [开自纠错] 报错 + 表结构一起喂回，让模型重写...")

    # 循环自然结束（次数用尽）或被 break 跳出，都走到这里返回失败。
    # 注意：如果成功，上面 return 已经提前返回了，不会走到这一行。
    return {"ok": False, "sql": sql, "error": last_error, "attempts": attempt}


def inject_fault(examples):
    """故障注入：故意把范文 SQL 里的 story_cards 改成不存在的 story_card。

    【谁调它】main 第二步。输入 load_examples() 的原始 6 条示例，输出改坏的副本。
    【为什么有效】制造一个"明确 + 可恢复"的报错：
        - 明确：no such table: story_card 直接点名错在哪
        - 可恢复：正确名字 story_cards 就在 schema 里，模型能对照改回来
      如果换成"语法合法但逻辑错"的改法（COUNT(*)→SUM(*)），SQL 不报错，
      就掉回 silent error，自纠错抓瞎——所以必须选"会报错且报错点名"的改法。

    【返回】一个新的示例列表（原列表不动）。
    """
    faulted = []
    for ex in examples:
        ex = dict(ex)  # 浅拷贝一份再改，examples.json 文件和一个字都没动
        if "人均产出" in ex["question"]:
            before = ex["sql"]
            ex["sql"] = ex["sql"].replace("story_cards", "story_card")
            if ex["sql"] != before:
                print("    → 已把范文里的 story_cards 改成 story_card（库里不存在）")
        faulted.append(ex)
    return faulted


def main():
    """实验总调度：备料 → 基线 → 故障注入 → 对照组 vs 实验组 → 打印结论。"""

    # ══ 备料阶段：把三份"料"准备好，后面三场实验共用，不会重新建 ══════════

    # 口径料：读 6 篇 corpus md → 切块 → 向量化，得到可检索的索引。
    docs = load_documents()
    rules_index = build_index(chunk_documents(docs))

    # 表结构：从 business.db 读 CREATE TABLE 原文（权威真相，全程不变）。
    schema = build_schema()

    # 用户问题固定为这一道（本来能答对的题，才有资格做对照）。
    question = "业务一组2026年3月的人均产出是多少？"

    # 用问题去口径索引里检索，得到最相关的口径块。三场实验复用同一份 rule_hits。
    rule_hits = retrieve(question, rules_index)

    # ══ 实验 0【基线】：确认好范文下，这道题本来就能答对 ══════════════════
    print("=" * 64)
    print("【第一步·基线】用没改过的范文，确认这道题本来能答对")
    normal = build_examples_index(load_examples())            # 好范文建索引
    hits = retrieve_examples(question, normal)                # 检索出最像的范文
    base = answer_with_retry(question, schema, rule_hits, hits, self_correct=False)
    # 基线应该"对 ✅"——如果连好范文都答不对，说明题选错了，对照实验不成立。
    print(f"    结果：{'对 ✅' if base['ok'] else '错 ❌'} | 尝试 {base['attempts']} 次 | "
          f"{base.get('rows') if base['ok'] else base.get('error')}")

    # ══ 实验 1/2 的公共前置：故障注入，造出"坏范文" ══════════════════════
    print("\n" + "=" * 64)
    print("【第二步·故障注入】把范文 SQL 改坏（只在内存里，examples.json 不动）")
    faulty = build_examples_index(inject_fault(load_examples()))
    hits = retrieve_examples(question, faulty)                # 从坏范文里检索
    print(f"    检索到的头号范文：{hits[0][1]['question']} （相似度 {hits[0][0]:.4f}）")

    # 取出那条坏范文的 SQL，作为两组共同的"第一轮固定输入"。
    # 这样对照组和实验组连起始坏 SQL 都一模一样，唯一差别只有开关。
    bad_sql = hits[0][1]["sql"]
    print(f"    固定第一轮为坏 SQL（模拟照抄）：{bad_sql[:70]}...")

    # ══ 实验 1【对照组】：关自纠错，同一个坏 SQL 应该挂 ═══════════════════
    print("\n    --- 对照组：关闭自纠错 ---")
    r_off = answer_with_retry(question, schema, rule_hits, hits,
                              self_correct=False, forced_first_sql=bad_sql)
    print(f"    结果：{'对 ✅' if r_off['ok'] else '挂 ❌'} | 尝试 {r_off['attempts']} 次 | "
          f"{r_off.get('rows') if r_off['ok'] else r_off.get('error')}")

    # ══ 实验 2【实验组】：开自纠错，同一个坏 SQL 应该被救回 ═══════════════
    print("\n    --- 实验组：开启自纠错 ---")
    r_on = answer_with_retry(question, schema, rule_hits, hits,
                             self_correct=True, forced_first_sql=bad_sql)
    print(f"    结果：{'对 ✅' if r_on['ok'] else '挂 ❌'} | 尝试 {r_on['attempts']} 次 | "
          f"{r_on.get('rows') if r_on['ok'] else r_on.get('error')}")

    # ══ 收尾：把对照打印出来，"关挂开过"就是自纠错有效的证据 ═════════════
    print("\n" + "=" * 64)
    print("【结论】同一道题、同一个坏范文，唯一变量 = 自纠错开关")
    print(f"    关自纠错：{'挂 ❌' if not r_off['ok'] else '过 ✅'}")
    print(f"    开自纠错：{'挂 ❌' if not r_on['ok'] else '过 ✅（救回来了）'}")
    print("    schema 全程都在 prompt 里 —— 报错指方向，schema 给答案，缺一不可。")


if __name__ == "__main__":
    # Python 约定：直接跑这个文件时 __name__ == "__main__"，才会执行 main()。
    # 如果是被别的模块 import（如 from self_correct_demo import ...），这里不执行，
    # 方便别人只复用函数、不触发实验。
    main()
