"""
build_db.py · 合成研发效能业务库（W5 Text2SQL 用）
数据红线：表结构/口径参照真实，所有团队名、人名、数值全部虚构。
"""

import sqlite3
import random
from pathlib import Path

DB_PATH = Path(__file__).parent / "business.db"

TEAMS = [
    (1, "平台组", "基础研发线"),
    (2, "业务一组", "产品研发线"),
    (3, "业务二组", "产品研发线"),
    (4, "数据组", "数据研发线"),
    (5, "创新组", "预研线"),  # 边界测试：整个季度零卡片发布
]

MONTHS = ["2026-01", "2026-02", "2026-03"]
EMP_TYPES = ["正式员工", "人力外包", "项目外包"]

# 每个团队月末在职开发人员数（HR 快照口径：实习生/测试/产品不计入）
HEADCOUNT = {1: 8, 2: 20, 3: 15, 4: 10, 5: 4}


def create_tables(conn):
    """建 5 张表：团队 / 人员 / 卡片 / 测试记录 / 月末人力快照。"""
    conn.executescript(
        """
        DROP TABLE IF EXISTS headcount_monthly;
        DROP TABLE IF EXISTS test_records;
        DROP TABLE IF EXISTS story_cards;
        DROP TABLE IF EXISTS developers;
        DROP TABLE IF EXISTS teams;

        CREATE TABLE teams (
            team_id   INTEGER PRIMARY KEY,
            team_name TEXT NOT NULL UNIQUE,
            line      TEXT
        );

        CREATE TABLE developers (
            dev_id    INTEGER PRIMARY KEY,
            dev_name  TEXT NOT NULL,
            team_id   INTEGER NOT NULL REFERENCES teams(team_id),
            role      TEXT NOT NULL,
            emp_type  TEXT,
            hire_date TEXT,
            leave_date TEXT
        );

        CREATE TABLE story_cards (
            card_id      INTEGER PRIMARY KEY,
            card_title   TEXT,
            team_id      INTEGER NOT NULL REFERENCES teams(team_id),
            owner_dev_id INTEGER REFERENCES developers(dev_id),
            status       TEXT NOT NULL,
            created_at   TEXT,
            published_at TEXT
        );

        CREATE TABLE test_records (
            test_id     INTEGER PRIMARY KEY,
            card_id     INTEGER NOT NULL REFERENCES story_cards(card_id),
            tester_id   INTEGER NOT NULL REFERENCES developers(dev_id),
            test_result TEXT NOT NULL,
            tested_at   TEXT
        );

        CREATE TABLE headcount_monthly (
            snap_id    INTEGER PRIMARY KEY,
            team_id    INTEGER NOT NULL REFERENCES teams(team_id),
            stat_month TEXT NOT NULL,
            dev_count  INTEGER NOT NULL
        );
        """
    )


def seed_teams(conn):
    conn.executemany(
        "INSERT INTO teams (team_id, team_name, line) VALUES (?, ?, ?)", TEAMS
    )


def seed_developers(conn):
    """每队按 HEADCOUNT 造在职开发，再补 1 个离职开发 + 测试/产品/实习。"""
    rows = []
    dev_id = 0
    for team_id, _, _ in TEAMS:
        # 在职开发：数量与 HR 月末快照严格一致
        for i in range(HEADCOUNT[team_id]):
            dev_id += 1
            rows.append(
                (dev_id, f"员工{dev_id:03d}", team_id, "开发人员",
                 EMP_TYPES[i % len(EMP_TYPES)], "2025-01-01", None)
            )
        # 额外造 1 个已离职开发：明细表有记录，但不计入月末快照
        dev_id += 1
        rows.append(
            (dev_id, f"员工{dev_id:03d}", team_id, "开发人员",
             "正式员工", "2025-01-01", "2026-02-28")
        )
        # 非开发角色：每类 2 人，不计入人均产出分母
        for role in ["测试人员", "产品人员", "实习生"]:
            for _ in range(2):
                dev_id += 1
                rows.append(
                    (dev_id, f"员工{dev_id:03d}", team_id, role, None, "2025-01-01", None)
                )
    conn.executemany(
        "INSERT INTO developers (dev_id, dev_name, team_id, role, emp_type, "
        "hire_date, leave_date) VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def seed_headcount(conn):
    """月末在职开发人员快照——直接给分母，避免复杂日期判断。"""
    rows = []
    snap_id = 0
    for month in MONTHS:
        for team_id, count in HEADCOUNT.items():
            snap_id += 1
            rows.append((snap_id, team_id, month, count))
    conn.executemany(
        "INSERT INTO headcount_monthly (snap_id, team_id, stat_month, dev_count) "
        "VALUES (?, ?, ?, ?)",
        rows,
    )


def seed_cards(conn):
    """生成卡片：每队每月一批，部分已发布（有 published_at），部分在途。"""
    rows = []
    card_id = 0
    statuses = ["已发布"] * 6 + ["进行中", "测试中", "开发完成", "待处理", "已取消"]
    for month in MONTHS:
        for team_id, count in HEADCOUNT.items():
            # 创新组(5)整个季度零卡片发布——专门留给"无卡片记0"的边界题
            if team_id == 5:
                continue
            # 业务一组 2026-03 造 120 张已发布，对齐口径文档示例 (120/20=6.00)
            n = 120 if (team_id == 2 and month == "2026-03") else count * 3
            for _ in range(n):
                card_id += 1
                # 业务一组 2026-03 强制全部已发布，对齐口径示例 120/20=6.00
                status = "已发布" if (team_id == 2 and month == "2026-03") else random.choice(statuses)
                created_day = random.randint(1, 20)
                published_at = None
                if status == "已发布":
                    published_at = f"{month}-{random.randint(21, 28):02d}"
                rows.append(
                    (card_id, f"卡片-{card_id:04d}", team_id, None, status,
                     f"{month}-{created_day:02d}", published_at)
                )
    conn.executemany(
        "INSERT INTO story_cards (card_id, card_title, team_id, owner_dev_id, "
        "status, created_at, published_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows,
    )


def seed_test_records(conn):
    """给部分卡片造测试记录（通过/不通过），支撑测试通过率类问题。"""
    rows = []
    test_id = 0
    cards = conn.execute("SELECT card_id FROM story_cards LIMIT 80").fetchall()
    testers = conn.execute(
        "SELECT dev_id FROM developers WHERE role = '测试人员'"
    ).fetchall()
    for (card_id,) in cards:
        test_id += 1
        result = "通过" if random.random() < 0.75 else "不通过"
        tester = random.choice(testers)[0]
        rows.append((test_id, card_id, tester, result, "2026-03-25"))
    conn.executemany(
        "INSERT INTO test_records (test_id, card_id, tester_id, test_result, "
        "tested_at) VALUES (?, ?, ?, ?, ?)",
        rows,
    )


def verify(conn):
    print("=== 表与行数 ===")
    for (name,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ):
        n = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        print(f"  {name}: {n} 行")

    print("\n=== 人均产出样例：业务一组 2026-03 ===")
    q = """
    SELECT t.team_name,
           (SELECT COUNT(*) FROM story_cards c
             WHERE c.team_id = t.team_id
               AND strftime('%Y-%m', c.published_at) = '2026-03') AS cards,
           h.dev_count,
           ROUND((SELECT COUNT(*) FROM story_cards c
                   WHERE c.team_id = t.team_id
                     AND strftime('%Y-%m', c.published_at) = '2026-03')
                 * 1.0 / h.dev_count, 2) AS per_capita
    FROM teams t
    JOIN headcount_monthly h ON h.team_id = t.team_id
    WHERE t.team_name = '业务一组' AND h.stat_month = '2026-03';
    """
    for row in conn.execute(q):
        print(f"  {row}")


def main():
    random.seed(2026)
    conn = sqlite3.connect(DB_PATH)
    create_tables(conn)
    seed_teams(conn)
    seed_developers(conn)
    seed_headcount(conn)
    seed_cards(conn)
    seed_test_records(conn)
    conn.commit()
    verify(conn)
    conn.close()
    print(f"\n数据库已生成：{DB_PATH}")


if __name__ == "__main__":
    main()
