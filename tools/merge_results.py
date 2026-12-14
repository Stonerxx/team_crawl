"""把组员交回的 products_pN.jsonl 合并进主数据库（整理人用）。

用法（在主项目根目录）：
    python team_crawl/tools/merge_results.py --products team_crawl/data/products_p1.jsonl
    python team_crawl/tools/merge_results.py --products p1/products_p1.jsonl --html-root p1/data

行为：
  * 按 ASIN 更新 product_edition 的状态、HTTP 码、尝试次数、时间、哈希、备注
  * 写入 crawl_attempt 明细
  * 若 HTML 存在，复制到 data/raw/product_pages/<前两位>/<ASIN>.html.gz 并记录路径
可重复执行（幂等）。
"""
from __future__ import annotations

import argparse
import gzip
import json
import shutil
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "db" / "etl.db"
HTML_DEST = ROOT / "data" / "raw" / "product_pages"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--products", required=True)
    ap.add_argument("--html-root", default="", help="含 raw_html/ 的目录，默认取 jsonl 所在目录")
    ap.add_argument("--db", default=str(DB))
    a = ap.parse_args()

    products = Path(a.products)
    html_root = Path(a.html_root) if a.html_root else products.parent
    con = sqlite3.connect(a.db, timeout=60)
    con.execute("PRAGMA synchronous=FULL")

    n = ok = skip = copied = 0
    with products.open(encoding="utf-8") as f:
        for ln in f:
            try:
                o = json.loads(ln)
            except Exception:
                continue
            n += 1
            asin = o["asin"]
            outcome = o.get("outcome") or o.get("fetch_status")
            snap = None
            if o.get("snapshot_path"):
                src_rel = Path(o["snapshot_path"])
                src = html_root / src_rel
                if src.exists():
                    dest = HTML_DEST / asin[:2] / f"{asin}.html.gz"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest)
                    snap = str(dest)
                    copied += 1
            cur = con.execute(
                "UPDATE product_edition SET fetch_status=?, http_status=?, final_url=?,"
                " attempts=?, fetched_utc=?, snapshot_path=?, content_hash=?,"
                " class_reason=?, next_retry_utc=NULL WHERE product_id=?",
                (outcome, o.get("http_status"), o.get("final_url"), o.get("attempts"),
                 o.get("fetched_utc"), snap, o.get("content_hash"), o.get("note"), asin))
            if cur.rowcount == 0:
                skip += 1
            else:
                ok += 1
            con.execute(
                "INSERT INTO crawl_attempt(product_id, attempt_no, started_utc, http_status,"
                " final_url, outcome, content_hash, snapshot_path, note)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (asin, o.get("attempts") or 1, o.get("fetched_utc"), o.get("http_status"),
                 o.get("final_url"), outcome, o.get("content_hash"), snap, o.get("note")))
            if n % 2000 == 0:
                con.commit()
                print(f"  已处理 {n:,} 条，更新 {ok:,}，HTML {copied:,}", flush=True)
    con.commit()
    print(f"完成：共 {n:,} 条，更新 {ok:,}，未匹配 {skip:,}，复制 HTML {copied:,}")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
