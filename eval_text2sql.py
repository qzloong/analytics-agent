"""
eval_text2sql.py — Text2SQL 判卷机（W5 基线）

对每道题：检索范文 → 模型生成 SQL → 执行 → 结果和标准答案比对。
判错分两类，方便诊断：
  - sql_error：SQL 执行报错（字段编错、语法错、表不存在……）
  - wrong_result：SQL 能执行，但查出来的结果不对

准确率 = 完全一致的题数 / 总题数。报错和结果不对都算错。
"""

import json
from pathlib import Path

from text2sql_demo import (
    load_examples,
    build_schema,
    build_index,
    retrieve,
    generate_sql,
    execute_sql,
)

BASE_DIR = Path(__file__).parent
GOLDEN_PATH = BASE_DIR / "golden_set_text2sql.json"
REPORT_PATH = BASE_DIR / "eval_text2sql_report.json"


def normalize_rows(rows, ordered, n_cols=None):
    """统一成字符串元组；不要求顺序的题先排序，避免行序不同造成误判。
    n_cols：只取前 n_cols 列比对——标准答案的列是"必答项"，
            模型多返回的细节列忽略（判卷只看该看的）。
    """
    normalized = []
    for row in rows:
        cells = row if n_cols is None else row[:n_cols]
        normalized.append(tuple("NULL" if v is None else str(v) for v in cells))
    if not ordered:
        normalized.sort(key=repr)
    return normalized


def is_hit(generated_rows, item):
    expected = item["expected"]["rows"]
    # 标准答案有几列，就只比前几列；模型多返回的列不算错
    n_cols = len(expected[0]) if expected else 0
    return normalize_rows(generated_rows, item["ordered"], n_cols) == normalize_rows(
        expected, item["ordered"], n_cols
    )


def main():
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    index = build_index(load_examples())
    schema = build_schema()

    results = []
    hit_count = 0
    sql_errors = 0
    wrong_results = 0

    for item in golden:
        print(f"\n{'=' * 60}\n{item['id']} {item['question']}")
        hits = retrieve(item["question"], index)
        print("  范文：" + " / ".join(f"{e['question']}({s:.3f})" for s, e in hits))

        sql = generate_sql(item["question"], schema, hits)
        print(f"  SQL：{sql}")

        result = {
            "id": item["id"],
            "question": item["question"],
            "model_sql": sql,
            "retrieved_examples": [
                {"question": e["question"], "score": round(score, 4)}
                for score, e in hits
            ],
            "expected": item["expected"],
            "hit": False,
            "error_type": None,
            "error_message": None,
        }

        try:
            columns, rows = execute_sql(sql)
            result["generated"] = {"columns": columns, "rows": [list(r) for r in rows]}
            result["hit"] = is_hit(rows, item)
            if result["hit"]:
                hit_count += 1
                print(f"  结果：{rows} -> 命中")
            else:
                wrong_results += 1
                result["error_type"] = "wrong_result"
                print(f"  结果：{rows} -> 不对（标准：{item['expected']['rows']}）")
        except Exception as exc:
            sql_errors += 1
            result["error_type"] = "sql_error"
            result["error_message"] = str(exc)
            print(f"  执行报错：{exc}")

        results.append(result)

    accuracy = hit_count / len(golden)
    report = {
        "total": len(golden),
        "hits": hit_count,
        "accuracy": round(accuracy, 4),
        "sql_errors": sql_errors,
        "wrong_results": wrong_results,
        "results": results,
    }
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"\n{'=' * 60}")
    print(f"执行准确率：{hit_count}/{len(golden)} = {accuracy:.1%}")
    print(f"SQL 报错：{sql_errors} 题；结果不对：{wrong_results} 题")
    print(f"详细报告：{REPORT_PATH}")


if __name__ == "__main__":
    main()
