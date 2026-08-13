# 把 Netdata 接进 Prometheus

**Netdata 自带 Prometheus 端点**，机器上装了 Netdata 就不用再装 node_exporter。

适用场景：已经有一套 Netdata（尤其是 parent/child 集群）用来看实时状态，
但想把数据长期存进 Prometheus 做趋势分析和跨机聚合。

---

## 一、端点

```
http://<netdata>:19999/api/v1/allmetrics?format=prometheus
```

Prometheus 侧配置：

```yaml
  - job_name: netdata
    metrics_path: /api/v1/allmetrics
    params:
      format: [prometheus]
      source: [average]
    honor_labels: true
    static_configs:
      - targets: ["netdata:19999"]
```

**抓 parent 就能拿到所有 child 的数据**，不用逐台配 target——这是这个方案相对
node_exporter 最大的优势。

---

## 二、source=average 还是 as-collected

这是最需要想清楚的一个参数，两者出来的**指标名和语义都不一样**。实测同一台机器：

```bash
curl -s 'localhost:19999/api/v1/allmetrics?format=prometheus&source=average&filter=system.cpu' | grep -v '^#' | head -2
# netdata_system_cpu_percentage_average{chart="system.cpu",dimension="guest_nice",family="cpu"} 0.0000000 ...

curl -s 'localhost:19999/api/v1/allmetrics?format=prometheus&source=as-collected&filter=system.cpu' | grep -v '^#' | head -2
# netdata_system_cpu_total{chart="system.cpu",dimension="guest_nice",family="cpu"} 0 ...
```

| | `source=average` | `source=as-collected` |
|---|---|---|
| 指标名后缀 | `_average` | `_total` 等原始后缀 |
| 类型 | gauge，**Netdata 已经算好的速率/百分比** | counter，**原始累加值** |
| PromQL 用法 | 直接用，`netdata_system_cpu_percentage_average` | 得自己 `rate()` |
| 实测行数 | 1876 | 1661 |
| 适合 | 想直接出图、不想写 PromQL | 想在 Prometheus 侧自己算、和 node_exporter 语义对齐 |

**选择建议**：想省事、图跟 Netdata UI 对得上就用 `average`；
想让 Prometheus 里的数据保持 counter 语义（能正确处理重启、能用 `increase()`）
就用 `as-collected`。

注意 `average` 是 Netdata 按自己的采集周期算的均值，**和 Prometheus 的抓取间隔不一致**——
15s 抓一次但 Netdata 每秒采一次，中间的值会被丢掉。要精确的话用 `as-collected`。

---

## 三、坑：honor_labels 会让 instance 标签分裂

实测抓完的结果：

```promql
count by (instance) ({job="netdata"})
```

```
nd-parent      → 1
netdata:19999  → 1832
```

原因：`honor_labels: true` 表示**指标自带的标签优先于 Prometheus 的 target 标签**。
Netdata 的 `netdata_info` 这一条自带 `instance="nd-parent"`（主机名），
就把 target 的 `instance="netdata:19999"` 顶掉了；其余 1832 条没自带 `instance`，
用的还是 target 的。

结果就是同一个 job 里两种 `instance` 值。

**但 `honor_labels: true` 又必须开**——抓 parent 时，child 的数据要靠指标自带的标签
区分是哪台机器，关掉就全被 parent 的 target 标签覆盖，所有 child 混成一台。

处理办法：别拿 `instance` 当机器标识，用 `metric_relabel_configs` 统一：

```yaml
    metric_relabel_configs:
      # 用 netdata 自带的主机名，兜底用 target 地址
      - source_labels: [instance]
        target_label: nodename
```

或者干脆在查询里用 Netdata 自己的 host label，别碰 `instance`。

---

## 四、指标量爆炸时用 filter 裁剪

Netdata 一个节点默认吐 **1600~1900 条**指标，parent 上 × child 数。
十台机器就是两万条 series，全存进 Prometheus 多半没必要。

`filter` 参数按 chart 名过滤（支持 `*` 通配、空格分隔多个）：

```bash
# 全量
curl -s 'localhost:19999/api/v1/allmetrics?format=prometheus&source=average' | grep -vc '^#'
# 1876

# 只要 system.*
curl -s 'localhost:19999/api/v1/allmetrics?format=prometheus&source=average&filter=system.*' | grep -vc '^#'
# 67
```

**1876 → 67，砍掉 96%。** 长期存储只关心 CPU / 内存 / 磁盘 / 网络这几类的话，
filter 是必须加的。

写进 Prometheus 配置：

```yaml
    params:
      format: [prometheus]
      source: [average]
      filter: ["system.* disk_space.* net.*"]
```

细粒度的实时图继续在 Netdata UI 里看——**这本来就是两层职责**：
Netdata 管全量高频短期，Prometheus 管精选低频长期。

---

## 五、验证

本仓库的 [`stacks/prom-grafana/prometheus.yml`](../stacks/prom-grafana/prometheus/prometheus.yml)
里带了这段配置，默认注释掉的（那个 stack 里没起 netdata）。实测打通的步骤：

```bash
# 1. 起 netdata（用 parent-child 那套）和 prom-grafana 两套 stack
# 2. 把 netdata 接进 prometheus 的网络，别名叫 netdata
docker network connect prom-grafana_default nd-parent --alias netdata

# 3. 取消 prometheus.yml 里 netdata job 的注释，热加载
curl -X POST localhost:9090/-/reload

# 4. 确认抓到了
curl -s localhost:9090/api/v1/targets | python3 -c "
import sys,json
for t in json.load(sys.stdin)['data']['activeTargets']:
    print(t['labels']['job'], t['health'])"
```

实测输出：

```
netdata      up
node         up
prometheus   up
```

```promql
count({job="netdata"})
# 1833

netdata_system_cpu_percentage_average{dimension="user"}
# 1.1513772
```
