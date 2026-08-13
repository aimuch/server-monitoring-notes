# server-monitoring-notes

服务器资源监控的安装与配置笔记 —— 单机、集群、Netdata、Prometheus、Grafana。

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

### 计划中

随用随建，暂时不占空目录：

- `告警` —— Alertmanager 路由/抑制/静默，钉钉、飞书 webhook 接法
- `日志` —— Loki + Promtail，和指标看板关联跳转
- `k8s` —— kube-prometheus-stack（本机没装 helm，得先解决这个）
- `拨测` —— blackbox_exporter 做 HTTP/TCP/ICMP 探活
- `长期存储` —— 单机 Prometheus 撑不住之后：VictoriaMetrics / Thanos

---

## 选型速查

| 场景 | 选什么 | 看哪篇 |
|---|---|---|
| 1~3 台机器，出问题要马上定位 | Netdata 单机（1 秒粒度，装完就有图） | [10](docs/10-netdata-单机.md) |
| 10~50 台，要统一入口 | Netdata parent/child | [11](docs/11-netdata-集群-parent-child.md) |
| 要长期趋势、自定义告警、跨机聚合 | Prometheus + node_exporter + Grafana | [20](docs/20-prometheus-node-exporter.md)、[21](docs/21-grafana-数据源与看板.md) |
| 既要实时又要长期，但只想装一个 agent | Netdata + Prometheus 抓它 | [22](docs/22-netdata-接入-prometheus.md) |
| 超过 100 台 | 本仓库不涉及，去看 VictoriaMetrics / Thanos | — |

---

## 可跑的编排

| 目录 | 内容 | 端口 |
|---|---|---|
| [`stacks/netdata-standalone/`](stacks/netdata-standalone/) | 单个 Netdata 容器 | 19999 |
| [`stacks/netdata-parent-child/`](stacks/netdata-parent-child/) | 1 parent + 2 child 流式复制 | 19999（仅 parent） |
| [`stacks/prom-grafana/`](stacks/prom-grafana/) | Prometheus + node_exporter + Grafana | 9090 / 3000 |

```bash
cd stacks/<name>
docker compose up -d
docker compose down -v    # 连数据一起清掉
```

每个目录下的 `README.md` 里有该套的验证命令和实测输出。

两套 Netdata 都占 19999，**不能同时起**；`prom-grafana` 用 9090/3000，可以和其中一套并存
（[22](docs/22-netdata-接入-prometheus.md) 打通 Netdata 和 Prometheus 就是这么跑的）。

---

## 环境备忘

| 项 | 值 |
|---|---|
| 验证日期 | 2026-08-13 |
| Docker 引擎 | OrbStack 29.4.0（socket `~/.orbstack/run/docker.sock`），aarch64 |
| Docker Compose | v5.1.2 |
| 镜像版本 | `netdata/netdata:v2.11.0`、`prom/prometheus:v3.13.2`、`prom/node-exporter:v1.12.1`、`grafana/grafana:13.1.3` |

镜像**都 pin 到具体版本、不用 `latest`**，文档里贴的输出才对得上。
升级时先改 compose 里的 tag，跑一遍各 stack README 的验证命令，再更新文档里的输出。

> **注意**：本机是 macOS，容器里挂的 `/proc`、`/sys` 是 OrbStack **Linux 虚拟机**的，
> 不是 macOS 宿主的。也就是说本仓库所有实测数字反映的是那台 VM。
> 编排语法、组件行为、报错信息都是真的；具体的 CPU/内存数值换到真实服务器上会不一样。
> 裸机 systemd 安装那几节在 macOS 上无法实测，已在文中逐处标注。

---

## 目录约定

```
docs/<编号>-<主题>.md        # 笔记正文，编号分组：0x 选型 / 1x Netdata / 2x Prometheus+Grafana
stacks/<name>/
├── docker-compose.yml      # 可直接 up -d
├── README.md               # 起停 + 验证命令 + 实测输出
└── <组件>/                 # 配置文件（prometheus.yml、stream.conf 等）
```
