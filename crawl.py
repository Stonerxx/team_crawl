#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Amazon 商品页采集器（小组四人并行分片版）。

每人只跑自己那一份 ASIN 分片，结果追加写入 data/products_pN.jsonl。
随时可以 Ctrl+C / 关机，重新运行同一条命令会自动跳过已完成的 ASIN。

用法：
    python crawl.py --shard 1                    # 跑第 1 份
    python crawl.py --shard 1 --workers 6        # 6 个并发
    python crawl.py --shard 1 --status           # 看进度
    python crawl.py --shard 1 --limit 20         # 只跑 20 条（试运行）
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import queue
import random
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    # 兼容主项目里已经下载好的 vendor/ 目录（整理人本机测试用）
    _vendor = Path(__file__).resolve().parent.parent / "vendor"
    if _vendor.exists():
        sys.path.insert(0, str(_vendor))
    try:
        from curl_cffi import requests as cffi_requests
    except ImportError:
        raise SystemExit("缺少依赖：请先执行 pip install -r requirements.txt")

ROOT = Path(__file__).resolve().parent
FP = ["chrome", "chrome120", "chrome124", "chrome131", "edge", "edge101", "safari", "safari17_0"]
WARM_URL = "https://www.amazon.com/dp/B07XJ8C8F5"
RETRYABLE = ("blocked", "parse_error", "timeout", "server_error")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def classify(status, body_bytes, final_url):
    low = body_bytes.lower()
    if b"503 - service unavailable" in low or b"service unavailable error" in low or status == 429:
        return "blocked", "HTTP %s 限流页" % status
    if status in (404, 410):
        return "not_found", "HTTP %s 商品已下架" % status
    if status and status >= 500:
        return "server_error", "HTTP %s 服务端错误" % status
    if (b"enter the characters you see below" in low or b"validatecaptcha" in low
            or b"robot check" in low or b"/checkpoint/" in low):
        return "blocked", "命中验证码页"
    if final_url and "/clp/" in final_url:
        return "dead_redirect", "重定向到已下架页"
    if final_url and "/gp/video/" in final_url:
        return "unavailable", "数字视频受限"
    if status == 200 and b"producttitle" in low:
        return "success", "HTTP 200 含商品页标记"
    return "parse_error", "HTTP %s 未找到商品页标记" % status


_local = threading.local()


def session_for_thread(force_new=False):
    s = getattr(_local, "session", None)
    if s is None or force_new:
        s = cffi_requests.Session(impersonate=random.choice(FP))
        try:
            s.get(WARM_URL, timeout=25)
        except Exception:
            pass
        _local.session = s
    return s


def extract_title(body_bytes):
    low = body_bytes.lower()
    if b"<title>" not in low:
        return None
    i = low.index(b"<title>")
    j = low.find(b"</title>", i)
    if j == -1:
        return None
    raw = body_bytes[i + 7:j].decode("utf-8", "replace").strip()
    return raw[:300] if raw else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, required=True, choices=[1, 2, 3, 4])
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--delay", type=float, default=1.0, help="每个 worker 的请求间隔（秒）")
    ap.add_argument("--retries", type=int, default=2, help="单条失败后的重试次数")
    ap.add_argument("--timeout", type=int, default=25)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-html", action="store_true", help="不保存 HTML 快照")
    ap.add_argument("--html-max-bytes", type=int, default=8_000_000)
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    shard = args.shard
    asins_file = ROOT / "asins" / f"asins_p{shard}.txt"
    out_dir = ROOT / "data"
    out_file = out_dir / f"products_p{shard}.jsonl"
    html_dir = out_dir / "raw_html" / f"p{shard}"
    out_dir.mkdir(parents=True, exist_ok=True)

    asins = [ln.strip() for ln in asins_file.read_text(encoding="utf-8").splitlines() if ln.strip()]

    done = {}
    if out_file.exists():
        for ln in out_file.read_text(encoding="utf-8").splitlines():
            try:
                o = json.loads(ln)
                done[o["asin"]] = o.get("outcome")
            except Exception:
                continue

    if args.status:
        from collections import Counter
        c = Counter(done.values())
        print(f"分片 p{shard}：共 {len(asins):,} 条，已完成 {len(done):,}，"
              f"剩余 {len(asins) - len(done):,}")
        for k, v in c.most_common():
            print(f"  {k:<14}{v:>8,}")
        return 0

    todo = [a for a in asins if a not in done]
    if args.limit:
        todo = todo[:args.limit]
    print(f"分片 p{shard}：共 {len(asins):,}，已完成 {len(done):,}，本次待跑 {len(todo):,}，"
          f"并发 {args.workers}，间隔 {args.delay}s", flush=True)
    if not todo:
        print("全部完成。把 data/products_p%d.jsonl 交回即可。" % shard)
        return 0

    q: queue.Queue = queue.Queue()
    for a in todo:
        q.put(a)
    write_lock = threading.Lock()
    stop = threading.Event()
    stats = {}
    t0 = time.time()
    lock_holder = {"count": 0}
    fh = open(out_file, "a", encoding="utf-8", buffering=1)

    def worker(idx):
        while not stop.is_set():
            try:
                asin = q.get_nowait()
            except queue.Empty:
                return
            url = f"https://www.amazon.com/dp/{asin}"
            attempts, outcome, note, status, final_url, body = 0, "timeout", "", None, url, b""
            for k in range(args.retries + 1):
                attempts += 1
                s = session_for_thread(force_new=(k > 0))
                try:
                    r = s.get(url, impersonate=random.choice(FP), timeout=args.timeout)
                    status, final_url, body = r.status_code, str(r.url), r.content
                    outcome, note = classify(status, body, final_url)
                except Exception as e:
                    status, final_url, body = None, url, b""
                    outcome, note = "timeout", type(e).__name__ + ": " + str(e)[:120]
                if outcome not in RETRYABLE:
                    break
                if k < args.retries:
                    time.sleep(2 + random.random() * 2)
            rec = {
                "asin": asin, "outcome": outcome, "http_status": status,
                "final_url": final_url, "attempts": attempts, "note": note,
                "fetched_utc": utc_now(),
                "content_hash": hashlib.sha256(body).hexdigest() if body else None,
            }
            if body and outcome == "success" and not args.no_html:
                rel = f"raw_html/p{shard}/{asin[:2]}/{asin}.html.gz"
                dest = ROOT / "data" / rel
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with gzip.open(dest, "wb") as f:
                        f.write(body[:args.html_max_bytes])
                    rec["snapshot_path"] = "data/" + rel
                except Exception:
                    pass
            if outcome == "success":
                rec["title"] = extract_title(body)
            with write_lock:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                stats[outcome] = stats.get(outcome, 0) + 1
                lock_holder["count"] += 1
                n = lock_holder["count"]
                if n % 25 == 0:
                    el = time.time() - t0
                    rate = n / el * 3600 if el else 0
                    print(f"[p{shard}] {n}/{len(todo)}  {stats}  {rate:.0f} 条/小时", flush=True)
            if outcome == "blocked":
                time.sleep(30 + random.random() * 30)
            else:
                time.sleep(args.delay + random.random() * 0.5)

    threads = [threading.Thread(target=worker, args=(i,), daemon=True)
               for i in range(min(args.workers, len(todo)))]
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        print("\n收到中断，等待当前请求结束 …", flush=True)
        stop.set()
        for t in threads:
            t.join(timeout=30)
    finally:
        fh.close()

    el = time.time() - t0
    print(f"\n本轮结束：{lock_holder['count']} 条，用时 {el / 60:.1f} 分钟，"
          f"速率 {lock_holder['count'] / el * 3600 if el else 0:.0f} 条/小时", flush=True)
    print("统计:", json.dumps(stats, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
