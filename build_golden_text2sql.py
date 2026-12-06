"""
build_golden_text2sql.py — 生成 Text2SQL 评测集（W5）

标准答案不手写，直接用标准 SQL 在 business.db 上执行得到，避免抄错。
每题包含：id / question / standard_sql / ordered / expected(columns+rows)

ordered = True 表示题目本身要求顺序（排名/最高/每月），比对时行序重要。
ordered = False 表示只比结果集合，比对前先排序，避免因行序不同误判。
"""

import json
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "business.db"
OUT_PATH = BASE_DIR / "golden_set_text2sql.json"

QUESTIONS = [
    {
        "id": "tsql_001",
        "question": "2026年1月发布了多少张卡片？",
        "standard_sql": "SELECT COUNT(*) AS cnt FROM story_cards WHERE status = '已发布' AND strftime('%Y-%m', published_at) = '2026-01';",
        "ordered": False,
    },
    {
        "id": "tsql_002",
        "question": "每个月发布的卡片数分别是多少？",
        "standard_sql": "SELECT strftime('%Y-%m', published_at) AS month, COUNT(*) AS cnt FROM story_cards WHERE status = '已发布' GROUP BY month ORDER BY month;",
        "ordered": True,
    },
    {
        "id": "tsql_003",
        "question": "业务一组2026年3月的人均产出是多少？",
        "standard_sql": "SELECT ROUND(COUNT(c.card_id) * 1.0 / h.dev_count, 2) AS per_capita FROM teams t JOIN headcount_monthly h ON h.team_id = t.team_id AND h.stat_month = '2026-03' LEFT JOIN story_cards c ON c.team_id = t.team_id AND strftime('%Y-%m', c.published_at) = '2026-03' AND c.status = '已发布' WHERE t.team_name = '业务一组' GROUP BY t.team_name;",
        "ordered": False,
    },
    {
        "id": "tsql_004",
        "question": "2026年3月各团队的人均产出从高到低排名是怎样的？",
        "standard_sql": "SELECT t.team_name, ROUND(COUNT(c.card_id) * 1.0 / h.dev_count, 2) AS per_capita FROM teams t JOIN headcount_monthly h ON h.team_id = t.team_id AND h.stat_month = '2026-03' LEFT JOIN story_cards c ON c.team_id = t.team_id AND strftime('%Y-%m', c.published_at) = '2026-03' AND c.status = '已发布' GROUP BY t.team_name ORDER BY per_capita DESC;",
        "ordered": True,
    },
    {
        "id": "tsql_005",
        "question": "平台组2026年2月发布了多少张卡片？",
        "standard_sql": "SELECT COUNT(*) AS cnt FROM story_cards c JOIN teams t ON c.team_id = t.team_id WHERE t.team_name = '平台组' AND c.status = '已发布' AND strftime('%Y-%m', c.published_at) = '2026-02';",
        "ordered": False,
    },
    {
        "id": "tsql_006",
        "question": "各状态的卡片分别有多少张？",
        "standard_sql": "SELECT status, COUNT(*) AS cnt FROM story_cards GROUP BY status;",
        "ordered": False,
    },
    {
        "id": "tsql_007",
        "question": "被取消的卡片有多少张？",
        "standard_sql": "SELECT COUNT(*) AS cnt FROM story_cards WHERE status = '已取消';",
        "ordered": False,
    },
    {
        "id": "tsql_008",
        "question": "测试不通过的卡片有多少张？",
        "standard_sql": "SELECT COUNT(DISTINCT card_id) AS cnt FROM test_records WHERE test_result = '不通过';",
        "ordered": False,
    },
    {
        "id": "tsql_009",
        "question": "每个团队有多少名开发人员？",
        "standard_sql": "SELECT t.team_name, COUNT(*) AS dev_cnt FROM developers d JOIN teams t ON d.team_id = t.team_id WHERE d.role = '开发人员' AND (d.leave_date IS NULL OR d.leave_date > '2026-03-31') GROUP BY t.team_name;",
        "ordered": False,
    },
    {
        "id": "tsql_010",
        "question": "2026年3月发布卡片最多的团队是哪个？",
        "standard_sql": "SELECT t.team_name FROM teams t JOIN story_cards c ON c.team_id = t.team_id WHERE c.status = '已发布' AND strftime('%Y-%m', c.published_at) = '2026-03' GROUP BY t.team_name ORDER BY COUNT(*) DESC LIMIT 1;",
        "ordered": True,
    },
    {
        "id": "tsql_011",
        "question": "数据组2026年1月至3月累计发布了多少张卡片？",
        "standard_sql": "SELECT COUNT(*) AS cnt FROM story_cards c JOIN teams t ON c.team_id = t.team_id WHERE t.team_name = '数据组' AND c.status = '已发布' AND published_at BETWEEN '2026-01-01' AND '2026-03-31';",
        "ordered": False,
    },
    {
        "id": "tsql_012",
        "question": "业务二组2026年3月的人均产出是多少？",
        "standard_sql": "SELECT ROUND(COUNT(c.card_id) * 1.0 / h.dev_count, 2) AS per_capita FROM teams t JOIN headcount_monthly h ON h.team_id = t.team_id AND h.stat_month = '2026-03' LEFT JOIN story_cards c ON c.team_id = t.team_id AND strftime('%Y-%m', c.published_at) = '2026-03' AND c.status = '已发布' WHERE t.team_name = '业务二组' GROUP BY t.team_name;",
        "ordered": False,
    },
    {
        "id": "tsql_013",
        "question": "2026年3月各团队的人均产出分别是多少？没有发布卡片的团队也要列出，产出记为0。",
        "standard_sql": "SELECT t.team_name, ROUND(COUNT(c.card_id) * 1.0 / h.dev_count, 2) AS per_capita FROM teams t JOIN headcount_monthly h ON h.team_id = t.team_id AND h.stat_month = '2026-03' LEFT JOIN story_cards c ON c.team_id = t.team_id AND strftime('%Y-%m', c.published_at) = '2026-03' AND c.status = '已发布' GROUP BY t.team_name ORDER BY per_capita DESC;",
        "ordered": True,
    },
]


def main():
    conn = sqlite3.connect(DB_PATH)
    golden = []
    for item in QUESTIONS:
        cursor = conn.execute(item["standard_sql"])
        columns = [d[0] for d in cursor.description]
        rows = [list(row) for row in cursor.fetchall()]
        golden.append({**item, "expected": {"columns": columns, "rows": rows}})
        print(f"  {item['id']} {item['question']} -> {rows}")
    conn.close()

    OUT_PATH.write_text(
        json.dumps(golden, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n已生成 {OUT_PATH}，共 {len(golden)} 题")


if __name__ == "__main__":
    main()
