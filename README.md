# Amazon 商品页采集（四人并行分片版）

目标：把剩余 **239,716 个** Amazon 商品页（ASIN）采完，拿到状态、页面快照和标题，供后续 ETL 合并。

- 全部 ASIN 已按评论数从高到低 **轮流切成 4 份**，每人 59,929 条
- 四个人各跑一份，结果各自追加写入本地 JSONL，随时可中断、可续跑
- 单份约 60,000 条；按每人 1,000–2,500 条/小时的实测速度，**一个人 1–2.5 天**跑完，周末两天够用

## 一、准备（每台机器做一次）

需要 **Python 3.10 及以上**（推荐 3.12/3.13）。

```bash
pip install -r requirements.txt
```

> 如果 `curl_cffi` 装不上：换 Python 3.12 的虚拟环境再装，或者升级 pip（`pip install -U pip`）。

**确认自己的出口 IP 跟别人不同**：

```bash
curl https://api.ipify.org
```

四个人必须看到**四个不同的 IP**。如果都在学校同一个 Wi-Fi，Amazon 看到的还是同一个 IP，等于没并行、还会互相拖累——这种情况请至少三个人换到家里宽带或手机热点。

## 二、领取编号并启动

| 编号 | 负责的 ASIN 文件 | 结果文件 |
|---|---|---|
| 1 | `asins/asins_p1.txt` | `data/products_p1.jsonl` |
| 2 | `asins/asins_p2.txt` | `data/products_p2.jsonl` |
| 3 | `asins/asins_p3.txt` | `data/products_p3.jsonl` |
| 4 | `asins/asins_p4.txt` | `data/products_p4.jsonl` |

```bat
:: Windows
run.bat 1
```

```bash
# macOS / Linux
./run.sh 1
```

等价于：

```bash
python crawl.py --shard 1 --workers 6 --delay 1.0
```

默认 6 个并发、每个 worker 间隔 1 秒。**不要开太大**：先跑 10 分钟看打印的“条/小时”，如果很少被拦，可以把 `--workers` 加到 8–10；如果经常出现 `blocked`，回到 4–6。

## 三、看进度

```bash
python crawl.py --shard 1 --status
```

输出类似：

```
分片 p1：共 59,929 条，已完成 12,345，剩余 47,584
  success         9,876
  not_found       1,234
  dead_redirect     900
  ...
```

运行中每 25 条也会打印一行进度（含当前速率）。

## 四、中断 / 关机 / 休眠

**直接关掉窗口或关机即可**，不需要额外操作。

下次重新运行**同一条命令**（`run.bat 1`）：

- 已经写进 `data/products_p1.jsonl` 的 ASIN 会自动跳过
- 结果文件是追加写，不会覆盖

三条纪律：

1. **不要删 `data/` 目录**（进度和结果都在里面）
2. **不要跑别人的编号**（会重复采同一批 ASIN）
3. **不要用代理**，直连即可

## 五、交回成果

跑完后（或周末结束时）把这两样交回：

1. `data/products_p1.jsonl`
2. `data/raw_html/p1/`（可打包成 `raw_html_p1.zip`/`.tar.gz`，约 3–6 GB；只保留 `success` 页面的快照）

> 体积太大，不要提交到 git，用网盘/群文件传。整理人会用 `tools/merge_results.py` 合并进主库。

## 六、采集器做了什么

- 用 `curl_cffi` 模拟 Chrome/Edge/Safari 的 TLS 指纹，并带会话 cookie
- 判定顺序：限流页 → 404 → 5xx → 验证码页 → **重定向到已下架页** → 数字视频受限 → 有 `productTitle` 的成功页
- 遇到限流/空页/超时会**换一个会话和指纹重试**（默认 2 次），仍失败则如实记为失败
- 状态取值：`success` / `not_found` / `dead_redirect` / `unavailable` / `parse_error` / `blocked` / `timeout` / `server_error`
- 成功页的 HTML 会 gzip 存到 `data/raw_html/pN/<ASIN前两位>/<ASIN>.html.gz`

## 七、常见问题

| 问题 | 处理 |
|---|---|
| 一直出现 `blocked` | 把 `--workers` 降到 4、`--delay` 提到 1.5；或者停 30 分钟再跑 |
| 想只试 20 条 | `python crawl.py --shard 1 --limit 20` |
| 中途换了网络 | 直接停掉重跑同一条命令即可（进度在文件里） |
| 磁盘不够 | `raw_html` 只存成功页，约 4–6 GB/人；不够可加 `--no-html` 只存状态 |
| 采集速度和别人的差很多 | 看各自 IP 是否同一个、是不是被限流了；先跑 10 分钟对比一下 |

## 八、待采的 ASIN 是怎么来的

主库中 `fetch_status` 为 `not_fetched` 或此前 `blocked`/`timeout` 的 ASIN 共 239,716 个；按评论数降序后轮流分到 4 份，所以每份都先包含高评论商品，进度不均时也优先完成重要部分。

---

## 附：给整理人的命令

```bash
# 把某个成员交回的结果合并进主库（可重复执行）
python team_crawl/tools/merge_results.py --products path/to/products_p1.jsonl --html-root path/to/data
```
