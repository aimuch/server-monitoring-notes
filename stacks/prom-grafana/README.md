# prom-grafana

Prometheus + node_exporter + Grafana 三件套，Grafana 的数据源用 provisioning 自动配好。
对应文档 [`docs/20-prometheus-node-exporter.md`](../../docs/20-prometheus-node-exporter.md)、
[`docs/21-grafana-数据源与看板.md`](../../docs/21-grafana-数据源与看板.md)。

## 起停

```bash
docker compose up -d
docker compose down -v
```

- Prometheus：<http://localhost:9090>
- Grafana：<http://localhost:3000>（admin / admin）
- node_exporter 不映射到宿主，只在 compose 网络内被抓

## 验证

```bash
# 1. Prometheus 起来了（注意：/-/ready 返回 200 时还没抓过任何一次）
curl -sf --retry 40 --retry-delay 2 --retry-all-errors localhost:9090/-/ready

# 2. 轮询到所有 target 都 up 为止 —— 判断死活要看这个，不是 /-/ready
python3 - <<'EOF'
import json, time, urllib.request
for _ in range(45):
    ts = json.load(urllib.request.urlopen("http://localhost:9090/api/v1/targets"))["data"]["activeTargets"]
    if ts and all(t["health"] == "up" for t in ts):
        for t in ts: print(f"  {t['labels']['job']:12} {t['scrapeUrl']:40} health={t['health']}")
        break
    time.sleep(2)
else:
    print("TIMEOUT")
EOF
```

实测输出：

```
  node         http://node-exporter:9100/metrics        health=up
  prometheus   http://localhost:9090/metrics            health=up
```

```bash
# 3. Grafana 活着 + provisioning 的数据源真的进去了
curl -s localhost:3000/api/health
# {"database":"ok","version":"13.1.3","commit":"45a27d64b64a82d666b06aa5c5bb3521587edb0d"}

curl -su admin:admin localhost:3000/api/datasources/uid/prometheus/health
# {"details":{...},"message":"Successfully queried the Prometheus API.","status":"OK"}

# 4. 数据是真的（这几条查询实测有值）
curl -s --data-urlencode 'query=count(up)' localhost:9090/api/v1/query
```

| 查询 | 实测值 |
|---|---|
| `count(up)` | `2` |
| `100 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])) * 100` | `74.99` |
| `100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)` | `39.5` |
| `count({job="node"})` | `1654` |

配置改完热加载（compose 里已开 `--web.enable-lifecycle`）：

```bash
curl -X POST localhost:9090/-/reload   # 实测 HTTP 200
```

## 看板 1860 的导入坑

Grafana UI → Dashboards → New → Import → 填 `1860` → Load。

**导入完不一定有数据。** 实测 1860 的当前版本（revision 45，2026-04-11）：

- 它**没有** `__inputs` 字段，所以导入时 Grafana 不会弹「选数据源」那一步；
- 它用的是看板内的数据源变量 `ds_prometheus`，导入后存下来的 `current` 是空的 `{}`。

所以导入后要在看板顶部的 **Datasource 下拉里手动选一次 Prometheus，然后保存看板**。
只有一个 Prometheus 数据源时页面通常会自动落到它上面，但存的 JSON 里仍然是空的，
换个环境重新打开又是空。

这也是为什么本 stack 只 provisioning 数据源、不 provisioning 看板：看板 JSON 得联网从
grafana.com 拉，版本还会变，塞进仓库就是一份很快过期的快照。数据源里写死了
`uid: prometheus`，就是为了让任何导入进来的看板都能稳定指到同一个数据源。

## 开销实测

```
prometheus     CPU=0.18%  MEM=77.98MiB   # TSDB head: 2434 series
node-exporter  CPU=0.00%  MEM=16.14MiB
grafana        CPU=0.88%  MEM=320.1MiB
```
