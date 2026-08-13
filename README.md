# server-monitoring-notes

服务器资源监控的安装与配置笔记 —— 单机、集群、Netdata、Prometheus、Grafana、
告警、日志、拨测、长期存储、k8s。

记的是**装的时候卡住过、查了才明白**的东西 —— 不重复官方文档能查到的参数列表，
只留下踩过的坑、验证过的结论和可直接跑的编排。

原则：

- 每条结论尽量 **docker 实测**过，文档里贴的是真实输出而不是「应该会输出」
- 每篇文档配一套 `stacks/` 下能 `docker compose up -d` 直接跑起来的编排
- 新增笔记时，同步更新下面的索引表

---

## 索引

### 选型

| 笔记 | 一句话 |
|---|---|
| [选型与场景](docs/00-选型与场景.md) | Netdata 是「立刻能看」，Prometheus 是「长期能算」；顺带实测了六个组件各自吃多少内存——Grafana 比 Prometheus 还费 |

### Netdata

| 笔记 | 一句话 |
|---|---|
| [Netdata 单机](docs/10-netdata-单机.md) | 官方 compose 常漏 `DAC_READ_SEARCH` 导致日志刷 error；v2.11 的 `charts-count` 恒为 0，拿它判断死活会误判成「没在采」；v1 的 `dbengine multihost disk space` 等保留时长键名在 v2.11 里**根本不存在** |
| [Netdata 集群 parent/child](docs/11-netdata-集群-parent-child.md) | v2.x 把 `default memory mode` 改成了 `db`，照抄 v1 教程**不报错也不生效**；API key 错了要等 60 秒才重试 |

### Prometheus + Grafana

| 笔记 | 一句话 |
|---|---|
| [Prometheus + node_exporter](docs/20-prometheus-node-exporter.md) | `/-/ready` 返回 200 时一次都还没抓过，判断死活得轮询 target 的 `health`；容器里跑 node_exporter 不排除挂载点，磁盘图会被 overlay/tmpfs 淹掉 |
| [Grafana 数据源与看板](docs/21-grafana-数据源与看板.md) | 看板 1860 当前版本没有 `__inputs`，导入时**不会**问你要数据源，导完得手动选一次再保存，否则换环境打开就是 No data |
| [Netdata 接入 Prometheus](docs/22-netdata-接入-prometheus.md) | 抓 parent 一个地址就能拿到全部 child；但 `honor_labels: true` 会让 `instance` 标签分裂成两种值——实测 1 条 vs 1832 条 |

### 告警

| 笔记 | 一句话 |
|---|---|
| [Alertmanager](docs/30-告警-alertmanager.md) | 抑制规则漏写 `equal` 会把全集群压掉；调路由别等规则真触发，直接 POST 合成告警到 `/api/v2/alerts` |
| [钉钉 / 飞书接入](docs/31-告警-钉钉飞书接入.md) | 内置模板读的是 `level` 不是 `severity`，所以告警级别显示 `<no value>`；webhook 地址太短会让适配器 panic 重启 |

### 日志

| 笔记 | 一句话 |
|---|---|
| [Loki + Alloy](docs/40-日志-loki-alloy.md) | `retention_period` 不配 `compactor.retention_enabled` 等于没配；provisioning 里 `$${__value.raw}` 的 `$` 必须写两遍 |
| [Promtail 与迁移](docs/41-日志-promtail-与迁移.md) | Promtail 2026-03-02 已 EOL，镜像卡在 3.6.11；`alloy convert` 能自动转，且会保留 `legacy_positions_file` 所以不会重读历史日志 |

### 拨测 / 长期存储 / k8s

| 笔记 | 一句话 |
|---|---|
| [blackbox_exporter](docs/50-拨测-blackbox-exporter.md) | target `health=up` **不代表探测成功**，告警要写 `probe_success == 0`；ICMP 权限是「非特权 socket」和「NET_RAW」通一条即可，四种组合实测 |
| [长期存储 VictoriaMetrics](docs/60-长期存储-victoriametrics.md) | remote_write 前有 14 秒 WAL 重放，这期间查 VM 会以为没配对；10 分钟的数据量**比不出压缩率**，别信别人的倍数 |
| [k8s kube-prometheus-stack](docs/70-k8s-kube-prometheus-stack.md) | ServiceMonitor 不打 `release` 标签就是采不到（实测删标签 target 消失、补回来就恢复）；OrbStack 的 `/metrics/cadvisor` 是 up 的但一条 `container_*` 都没有 |

### 计划中

随用随建，暂时不占空目录：

- `Thanos 实战` —— 目前只在 [60](docs/60-长期存储-victoriametrics.md) 里做了选型对比，没起 stack（要配对象存储）
- `更多 exporter` —— MySQL / Redis / Nginx / JVM 的接法
- `Grafana 告警` —— Unified Alerting，和 Alertmanager 那套的取舍
- `链路追踪` —— Tempo，把 trace 和 [40](docs/40-日志-loki-alloy.md) 的日志跳转串起来
- `压测与容量` —— series 数、日志量到多少该拆，拿真实数据跑一遍

---

## 选型速查

| 场景 | 选什么 | 看哪篇 |
|---|---|---|
| 1~3 台机器，出问题要马上定位 | Netdata 单机（1 秒粒度，装完就有图） | [10](docs/10-netdata-单机.md) |
| 10~50 台，要统一入口 | Netdata parent/child | [11](docs/11-netdata-集群-parent-child.md) |
| 要长期趋势、自定义告警、跨机聚合 | Prometheus + node_exporter + Grafana | [20](docs/20-prometheus-node-exporter.md)、[21](docs/21-grafana-数据源与看板.md) |
| 既要实时又要长期，但只想装一个 agent | Netdata + Prometheus 抓它 | [22](docs/22-netdata-接入-prometheus.md) |
| 告警要分级、要能压掉噪音 | Alertmanager（路由 + 抑制 + 静默） | [30](docs/30-告警-alertmanager.md) |
| 告警要发到钉钉/飞书 | Alertmanager + 适配器（原生 webhook 格式机器人不认） | [31](docs/31-告警-钉钉飞书接入.md) |
| 要查日志、要和指标对着看 | Loki + Alloy（**不要**再上 Promtail，已 EOL） | [40](docs/40-日志-loki-alloy.md) |
| 要从外部确认服务还能用 | blackbox_exporter 拨测 | [50](docs/50-拨测-blackbox-exporter.md) |
| 单机 Prometheus 存不下了 | VictoriaMetrics（多集群+已有对象存储才考虑 Thanos） | [60](docs/60-长期存储-victoriametrics.md) |
| 在 k8s 上 | kube-prometheus-stack，别手写抓取配置 | [70](docs/70-k8s-kube-prometheus-stack.md) |

---

## 可跑的编排

| 目录 | 内容 | 端口 |
|---|---|---|
| [`stacks/netdata-standalone/`](stacks/netdata-standalone/) | 单个 Netdata 容器 | 19999 |
| [`stacks/netdata-parent-child/`](stacks/netdata-parent-child/) | 1 parent + 2 child 流式复制 | 19999（仅 parent） |
| [`stacks/prom-grafana/`](stacks/prom-grafana/) | Prometheus + node_exporter + Grafana | 9090 / 3000 |
| [`stacks/alerting/`](stacks/alerting/) | Prometheus + Alertmanager + 报文 sink + 钉钉飞书适配器 | 9090 / 9093 / 8080 / 8081 |
| [`stacks/loki-alloy/`](stacks/loki-alloy/) | Loki + Alloy + Grafana + Prometheus | 3100 / 12345 / 3000 / 9090 |
| [`stacks/loki-promtail/`](stacks/loki-promtail/) | Loki + Promtail（**EOL，仅供对照**） | 3100 / 9080 / 3000 |
| [`stacks/blackbox/`](stacks/blackbox/) | blackbox_exporter + Prometheus + 靶子 | 9115 / 9090 |
| [`stacks/victoriametrics/`](stacks/victoriametrics/) | Prometheus remote_write → VM，两边并排对比 | 8428 / 9090 / 3000 |
| [`k8s/`](k8s/) | kube-prometheus-stack 的 helm values（**不是 compose**） | port-forward |

```bash
cd stacks/<name>
docker compose up -d
docker compose down -v    # 连数据一起清掉
```

每个目录下的 `README.md` 里有该套的验证命令和实测输出。

**端口互相冲突，基本上一次只起一套。** 具体冲突关系：

- 两套 Netdata 都占 19999
- `alerting` / `blackbox` / `victoriametrics` / `loki-alloy` 都占 9090
- 两套 Loki 都占 3100，`loki-*` 和 `prom-grafana` / `victoriametrics` 都占 3000

例外是 `prom-grafana` 和某一套 Netdata 可以并存
（[22](docs/22-netdata-接入-prometheus.md) 打通两者就是这么跑的）。

---

## 环境备忘

| 项 | 值 |
|---|---|
| 验证日期 | 2026-08-13 |
| Docker 引擎 | OrbStack 29.4.0（socket `~/.orbstack/run/docker.sock`），aarch64 |
| Docker Compose | v5.1.2 |
| Kubernetes | OrbStack 内置，v1.35.6+orb1（`orb config set k8s.enable true` 后 `orb stop && orb start`） |
| Helm | v4.2.3 |
| 镜像版本 | `netdata/netdata:v2.11.0`、`prom/prometheus:v3.13.2`、`prom/node-exporter:v1.12.1`、`grafana/grafana:13.1.3`、`prom/alertmanager:v0.33.1`、`prom/blackbox-exporter:v0.28.0`、`grafana/loki:3.7.6`、`grafana/alloy:v1.18.1`、`grafana/promtail:3.6.11`、`victoriametrics/victoria-metrics:v1.149.0`、`feiyu563/prometheus-alert:v5.0.0` |
| Helm chart | `kube-prometheus-stack` 88.3.0（appVersion v0.93.0） |

镜像**都 pin 到具体版本、不用 `latest`**，文档里贴的输出才对得上。
升级时先改 compose 里的 tag，跑一遍各 stack README 的验证命令，再更新文档里的输出。

> **注意**：本机是 macOS，容器里挂的 `/proc`、`/sys` 是 OrbStack **Linux 虚拟机**的，
> 不是 macOS 宿主的。也就是说本仓库所有实测数字反映的是那台 VM。
> 编排语法、组件行为、报错信息都是真的；具体的 CPU/内存数值换到真实服务器上会不一样。
> 裸机 systemd 安装那几节在 macOS 上无法实测，已在文中逐处标注。

---

## 目录约定

```
docs/<编号>-<主题>.md        # 笔记正文
stacks/<name>/              # 能直接跑的 compose
├── docker-compose.yml
├── README.md               # 起停 + 验证命令 + 实测输出
└── <组件>/                 # 配置文件（prometheus.yml、stream.conf 等）
k8s/                        # 不是 compose 的那些：helm values + README
```

文档编号分组：

| 编号 | 主题 |
|---|---|
| `0x` | 选型 |
| `1x` | Netdata |
| `2x` | Prometheus + Grafana |
| `3x` | 告警 |
| `4x` | 日志 |
| `5x` | 拨测 |
| `6x` | 长期存储 |
| `7x` | k8s |
