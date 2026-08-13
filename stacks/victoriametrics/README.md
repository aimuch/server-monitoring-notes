# victoriametrics

Prometheus `remote_write` → VictoriaMetrics，两边**并排存同一份数据**，方便直接对比。
对应文档 [`docs/60-长期存储-victoriametrics.md`](../../docs/60-长期存储-victoriametrics.md)。

## 起停

```bash
docker compose up -d
docker compose down -v
```

- VictoriaMetrics：<http://localhost:8428>（自带一个简易 UI 在 `/vmui`）
- Prometheus：<http://localhost:9090>
- Grafana：<http://localhost:3000>（admin/admin），**两个数据源都已 provisioning 好**

## 验证

```bash
curl -sf --retry 40 --retry-delay 2 --retry-all-errors localhost:8428/health   # VM 的健康端点是 /health
```

### remote_write 真的在写吗

```bash
curl -s 'localhost:9090/api/v1/query?query=prometheus_remote_storage_samples_total'
# 6891
curl -s 'localhost:9090/api/v1/query?query=prometheus_remote_storage_samples_failed_total'
# 0
```

> **别急着断言「VM 里没数据」。** Prometheus 启动后要先重放 WAL 才开始 remote_write，
> 实测这一步花了 **14 秒**：
> ```
> msg="Replaying WAL" component=remote url=http://victoria-metrics:8428/api/v1/write
> msg="Done replaying WAL" duration=14.12615535s
> ```
> 这期间去查 VM 会看到 series 数对不上，等一会儿就好了。

### 同一条 PromQL 两边跑

```bash
for base in localhost:9090 localhost:8428; do
  curl -s --data-urlencode 'query=count({job="node"})' "$base/api/v1/query"
done
```

实测（数据攒够之后）：

| 查询 | Prometheus | VictoriaMetrics |
|---|---:|---:|
| `count(up)` | 2 | 2 |
| `count({job="node"})` | 1546 | 1546 |
| `100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)` | 35.93 | 35.49 |
| `100 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])) * 100` | 1.06 | 1.08 |

**刚起来的头一两分钟两边数字会差很多**（实测 Prometheus 36.76 / VM 1.21），
那是数据没攒够的假象，不是语义差异 —— 等 60 秒就收敛了：

```
  t+  0s  Prometheus=36.76  VM=1.21
  t+ 60s  Prometheus=1.08   VM=1.15
  t+120s  Prometheus=1.07   VM=1.10
  t+180s  Prometheus=1.06   VM=1.08
```

`external_labels` 也跟着写进去了：

```
{'__name__': 'up', 'instance': 'node-exporter:9100', 'job': 'node',
 'nodename': 'demo-node-1', 'prometheus_instance': 'prom-1'}
```

### Grafana 两个数据源

```bash
for uid in prometheus victoriametrics; do
  curl -su admin:admin "localhost:3000/api/datasources/uid/$uid/health"
done
# prometheus       OK - Successfully queried the Prometheus API.
# victoriametrics  OK - Successfully queried the Prometheus API.
```

VM 的数据源类型就填 **prometheus**，URL 用 `http://victoria-metrics:8428/prometheus`
（根路径 `http://victoria-metrics:8428` 也行，两个前缀都通）。

## 开销实测（跑了约 10 分钟）

```
victoria-metrics  CPU=0.12%  MEM=122.8MiB
vm-prometheus     CPU=0.41%  MEM=63.98MiB
vm-grafana        CPU=0.48%  MEM=268.7MiB
```

```
VM   /victoria-metrics-data/data  848K    （vm_rows storage/small = 44901 行）
Prom /prometheus                  280K    （其中 wal 260K，chunks_head 0）
```

⚠️ **这组磁盘数字不能用来比压缩率。** Prometheus 的 block 要 2 小时才落一次，
此刻数据全在 WAL 里、一个 block 都没生成；VM 已经开始落盘并建索引。
要真比就得让两边跑够几小时再量。方法记在这儿，结论得自己跑。
