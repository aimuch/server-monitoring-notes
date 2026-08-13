# Prometheus + node_exporter

机器指标的事实标准组合：每台机器跑 node_exporter 暴露 `/metrics`，中心的 Prometheus
定时来拉。

配套可跑编排：[`stacks/prom-grafana/`](../stacks/prom-grafana/)。

---

## 一、node_exporter 裸机安装

> 这节在 macOS 上没法实测。下载 URL 已核对可用（2026-08-13，v1.12.1）。

```bash
VER=1.12.1
wget https://github.com/prometheus/node_exporter/releases/download/v${VER}/node_exporter-${VER}.linux-amd64.tar.gz
tar xzf node_exporter-${VER}.linux-amd64.tar.gz
sudo mv node_exporter-${VER}.linux-amd64/node_exporter /usr/local/bin/
sudo useradd -rs /bin/false node_exporter
```

（arm64 机器把 `linux-amd64` 换成 `linux-arm64`。）

systemd unit，`/etc/systemd/system/node_exporter.service`：

```ini
[Unit]
Description=Prometheus Node Exporter
After=network-online.target
Wants=network-online.target

[Service]
User=node_exporter
Group=node_exporter
Type=simple
ExecStart=/usr/local/bin/node_exporter \
  --web.listen-address=:9100 \
  --collector.systemd \
  --collector.processes
Restart=on-failure
RestartSec=5s
# 只读跑就够了
ProtectSystem=strict
ProtectHome=yes
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now node_exporter
curl -s localhost:9100/metrics | head
```

**9100 不要暴露到公网。** 它没有任何认证，`/metrics` 会泄露主机名、挂载点、
网卡、内核版本这些信息。用防火墙只放行 Prometheus 的 IP。

### collector 开关

默认开了一大堆，常调的：

| 参数 | 说明 |
|---|---|
| `--collector.systemd` | 每个 systemd unit 的状态（默认关，很有用） |
| `--collector.processes` | 进程数/状态统计（默认关，有一定开销） |
| `--no-collector.<name>` | 关掉某个，比如 `--no-collector.wifi` |
| `--collector.filesystem.mount-points-exclude` | 排除不想上报的挂载点（见下） |

看当前都开了哪些：`curl -s localhost:9100/metrics | grep node_scrape_collector_success`。

### 容器化跑的话

容器里的 `/proc` `/sys` 是容器自己的，必须挂宿主的进来并**告诉它去哪儿读**：

```yaml
pid: host
command:
  - --path.procfs=/host/proc
  - --path.sysfs=/host/sys
  - --path.rootfs=/host/root
  - --collector.filesystem.mount-points-exclude=^/(sys|proc|dev|host|etc|rootfs/var/lib/docker)($$|/)
volumes:
  - /proc:/host/proc:ro
  - /sys:/host/sys:ro
  - /:/host/root:ro,rslave
```

最后那个 exclude 不加的话，overlay、tmpfs 一堆容器文件系统都会被当成磁盘上报，
磁盘使用率的图直接没法看。注意 compose 里 `$` 要写成 `$$` 转义。

---

## 二、prometheus.yml

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 15s
  external_labels:
    cluster: demo          # 联邦/远程写时区分来源

scrape_configs:
  - job_name: prometheus
    static_configs:
      - targets: ["localhost:9090"]

  - job_name: node
    static_configs:
      - targets: ["node-exporter:9100"]
        labels:
          nodename: demo-node-1
```

`scrape_interval` **15s 是通用起点**：再密指标量和磁盘涨得快，再稀疏突发尖峰会被平掉。
要抓 1 秒级的抖动，那是 Netdata 的活（见 [`00-选型与场景.md`](00-选型与场景.md)）。

### 加机器时改哪儿：static_configs vs file_sd_configs

机器少的时候 `static_configs` 里加一行就行。**超过十几台就该换 `file_sd_configs`**——
它监听文件变化，改完不用重载 Prometheus：

```yaml
  - job_name: node
    file_sd_configs:
      - files: ["/etc/prometheus/targets/*.yml"]
        refresh_interval: 30s
```

`/etc/prometheus/targets/prod.yml`：

```yaml
- targets: ["10.0.0.11:9100", "10.0.0.12:9100"]
  labels:
    env: prod
    role: web
```

这样加机器变成往一个文件里追加，能交给 Ansible / 脚本自动生成。

### 给指标打标签

默认的 `instance` 标签是 `host:port`，看板上很难读。两种加可读标签的办法：

1. 直接写在 `static_configs` 的 `labels` 里（上面 `nodename` 就是）；
2. 用 `relabel_configs` 从地址里派生：

```yaml
    relabel_configs:
      # 把 10.0.0.11:9100 里的 IP 部分提出来当 nodename
      - source_labels: [__address__]
        regex: "([^:]+):.*"
        target_label: nodename
        replacement: "$1"
```

`relabel_configs` 在**抓取前**改 target；改抓回来的指标是 `metric_relabel_configs`，别搞混。

### 存储保留

```
--storage.tsdb.retention.time=15d    # 默认就是 15d
--storage.tsdb.retention.size=50GB   # 也可以按大小，两个同时设谁先到算谁
```

磁盘估算：Prometheus 每个样本压缩后大约 **1~2 字节**。

```
磁盘 ≈ series 数 × (保留秒数 / scrape_interval) × 2 字节
```

一台机器的 node_exporter 实测 **1654 条 series**，按 15s 间隔留 15 天：

> 1654 × (15×86400/15) × 2B ≈ **286 MB / 台**

50 台就是 14 GB 左右，很轻。真正会爆的是高基数标签（把 request_id、user_id
之类塞进 label），跟机器数无关。

### 热加载

compose 里开了 `--web.enable-lifecycle`，改完配置不用重启：

```bash
curl -X POST localhost:9090/-/reload    # 实测 HTTP 200
```

不开这个开关的话这个端点返回 403，只能重启容器。

---

## 三、验证

**坑：`/-/ready` 返回 200 的时候，一次都还没抓过。** 实测那一刻
`/api/v1/targets` 里的 target `lastScrape` 是 `0001-01-01T00:00:00Z`。
所以判断死活要轮询 target 的 `health`：

```bash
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

几条确认「数据是真的」的查询（实测有值）：

| 查询 | 实测值 |
|---|---|
| `count(up)` | `2` |
| `100 - avg(rate(node_cpu_seconds_total{mode="idle"}[2m])) * 100` | `74.99` |
| `100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)` | `39.5` |
| `count({job="node"})` | `1654` |

看 TSDB 里到底存了多少：

```bash
curl -s localhost:9090/api/v1/status/tsdb | python3 -c "
import sys,json;d=json.load(sys.stdin)['data'];print('series:',d['headStats']['numSeries'])"
```

这个端点还会列出**基数最高的 label 和 metric**，指标量炸了先查这里。

---

## 四、几条常用 PromQL

```promql
# CPU 使用率（%）
100 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100

# 内存使用率（%）—— 用 MemAvailable，不是 MemFree
100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)

# 根分区剩余（%）
100 * node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"}

# 磁盘 4 小时内会写满的机器
predict_linear(node_filesystem_avail_bytes{mountpoint="/"}[1h], 4*3600) < 0

# 5 分钟内重启过的机器
time() - node_boot_time_seconds < 300

# 挂了的 target
up == 0
```

内存那条注意：`node_memory_MemFree_bytes` 不含可回收的 page cache，
用它算出来的使用率会虚高，Linux 上要用 `MemAvailable`。
