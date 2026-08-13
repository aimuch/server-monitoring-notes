# 日志：Loki + Grafana Alloy

指标告诉你「有问题」，日志告诉你「问题是什么」。Loki 是日志侧的 Prometheus——
**只索引标签、不索引全文**，所以比 ELK 省得多。

配套可跑编排：[`stacks/loki-alloy/`](../stacks/loki-alloy/)。
存量 Promtail 环境见 [`41-日志-promtail-与迁移.md`](41-日志-promtail-与迁移.md)。

---

## 一、为什么是 Alloy 不是 Promtail

**Promtail 已于 2026-03-02 官方 EOL。** 镜像冻结在 `3.6.11`，Loki 本体已经到 `3.7.6`。
官方原话：「All future feature development will occur in Grafana Alloy.」

新部署一律用 Alloy。已经在跑 Promtail 的看 [`41`](41-日志-promtail-与迁移.md)，
有官方的自动转换工具。

---

## 二、Loki 的核心概念：标签基数

Loki 的索引只建在**标签**上，日志正文不建索引（查的时候是暴力扫 + 并行）。
所以性能好不好，全看标签设计：

```
{job="docker", container="nginx"} |= "error"
 └────── 索引，决定扫多少数据 ─────┘ └ 正文过滤，暴力扫 ┘
```

**一条铁律：标签的取值必须是有限的、低基数的。**

| 能做标签 | 千万别做标签 |
|---|---|
| `job`、`env`、`namespace` | 容器 ID、Pod 完整名（带随机后缀） |
| `container`、`app`、`level` | `trace_id`、`user_id`、`request_id` |
| `stream`（stdout/stderr） | 完整 URL、IP 地址 |

每多一个标签取值组合就多一条 stream，stream 一爆 Loki 就废了。
要按 trace_id 查？用正文过滤 `|= "trace_id=abc"`，或者 `| json | trace_id="abc"`。

### 单机配置要点

完整配置见 [`stacks/loki-alloy/loki/loki-config.yaml`](../stacks/loki-alloy/loki/loki-config.yaml)，
它是在**镜像自带的 `/etc/loki/local-config.yaml` 基础上**改的（这是最稳的起点，
自己从头写很容易漏字段）：

```bash
docker create --name t grafana/loki:3.7.6 && docker cp t:/etc/loki/local-config.yaml . && docker rm t
```

改的部分：

```yaml
schema_config:
  configs:
    - from: 2020-10-24
      store: tsdb          # v3 起用 tsdb，网上教程里的 boltdb-shipper 是老写法
      object_store: filesystem
      schema: v13

limits_config:
  reject_old_samples: true
  reject_old_samples_max_age: 168h   # 比这更老的日志直接拒，见第六节
  retention_period: 168h
  ingestion_rate_mb: 16
  max_query_length: 721h             # 防一条查询扫穿内存

# 没有这段，retention_period 只是个摆设 —— 真正执行删除的是 compactor
compactor:
  working_directory: /loki/compactor
  delete_request_store: filesystem
  retention_enabled: true
  compaction_interval: 10m
```

**`retention_period` 必须配合 `compactor.retention_enabled: true`**，
只写前者不会删任何东西，磁盘照涨。

---

## 三、Alloy 的配置是 River DSL，不是 YAML

这是从 Promtail 过来最大的认知差。Alloy 里没有「配置段」，只有**组件**，
组件之间靠引用串成一张图：

```alloy
// 出口
loki.write "default" {
  endpoint { url = "http://loki:3100/loki/api/v1/push" }
}

// 采集：Docker 容器日志
discovery.docker "containers" {
  host             = "unix:///var/run/docker.sock"
  refresh_interval = "5s"
}

discovery.relabel "containers" {
  targets = discovery.docker.containers.targets
  rule {
    source_labels = ["__meta_docker_container_name"]
    regex         = "/(.*)"          // Docker 容器名带前导斜杠
    target_label  = "container"
  }
}

loki.source.docker "containers" {
  host       = "unix:///var/run/docker.sock"
  targets    = discovery.relabel.containers.output
  labels     = { job = "docker" }
  forward_to = [loki.process.add_level.receiver]
}

// 处理管道（等价于 Promtail 的 pipeline_stages）
loki.process "add_level" {
  stage.regex { expression = "(?i)(?P<level>ERROR|WARN|INFO|DEBUG)" }
  stage.labels { values = { level = "" } }
  forward_to = [loki.write.default.receiver]
}
```

组件名的规律：`<类型>.<子类型> "<实例名>"`，引用时写 `类型.子类型.实例名.输出字段`。
**`forward_to` 指向的是下游组件的 `.receiver`，`targets` 引用的是上游的 `.output`。**
方向别搞反。

采集文件要两个组件配合，这一点和 Promtail 的单个 `scrape_configs` 条目不一样：

```alloy
local.file_match "applogs" {
  path_targets = [{ __path__ = "/var/log/app/*.log", job = "applog" }]
  sync_period  = "5s"
}

loki.source.file "applogs" {
  targets    = local.file_match.applogs.targets
  forward_to = [loki.process.add_level.receiver]
}
```

### Alloy 的 UI 很有用

<http://localhost:12345> 能看到组件**实际连成的图**和每个组件的健康状态。
配置写错时，比读日志快得多：

```bash
curl -s localhost:12345/api/v0/web/components | python3 -c "
import sys,json
for c in json.load(sys.stdin): print(f\"  {c['localID']:32} {c['health']['state']}\")"
```

```
  loki.write.default               healthy
  loki.process.add_level           healthy
  discovery.docker.containers      healthy
  discovery.relabel.containers     healthy
  loki.source.docker.containers    healthy
  local.file_match.applogs         healthy
  loki.source.file.applogs         healthy
```

容器里跑要注意两点：**`user: root`**（否则读不到 `/var/run/docker.sock`），
以及 `/var/lib/alloy/data` 要挂 volume（记录文件读到哪儿了，等价于 Promtail 的 positions）。

---

## 四、LogQL

```promql
# 选流（必须有，且尽量精确 —— 决定要扫多少数据）
{job="applog", level="ERROR"}

# 正文过滤：|= 包含  != 不含  |~ 正则  !~ 正则不匹配
{job="docker"} |= "error" != "healthcheck"

# 结构化解析后按字段过滤
{job="app"} | json | status_code >= 500
{job="nginx"} | logfmt | duration > 1s

# 日志转指标 —— 这是 Loki 最被低估的能力
sum by (container) (count_over_time({job="docker"}[5m]))
sum by (level)     (rate({job="applog"}[5m]))
```

最后那类查询能直接画成图、直接写告警规则。实测「哪个容器最能刷日志」：

```
  la-grafana        1864
  loki               124
  la-node-exporter    58
  alloy               32
  la-prometheus       21
```

Loki 3.x 会自动补两个标签：**`detected_level`**（从正文猜的级别）和
**`service_name`**。不是你配的，别以为配错了：

```
{'detected_level': 'error', 'filename': '/var/log/app/demo.log', 'job': 'applog',
 'level': 'ERROR', 'service_name': 'applog'}
```

---

## 五、指标 ↔ 日志跳转

「CPU 尖峰的那一刻日志在说什么」——这个跳转是把指标和日志放一起的**主要理由**。

### 日志 → 别处：derivedFields

Loki 数据源的 `derivedFields` 从日志行里正则抓出内容，渲染成可点的链接：

```yaml
  - name: Loki
    type: loki
    uid: loki
    url: http://loki:3100
    jsonData:
      derivedFields:
        - name: container
          matcherType: regex
          matcherRegex: 'container[=:"\s]+([a-zA-Z0-9_.-]+)'
          url: '/explore?left={"datasource":"loki","queries":[{"expr":"{container=\"$${__value.raw}\"}"}]}'
          datasourceUid: loki
        - name: TraceID
          matcherType: regex
          matcherRegex: 'trace_id=([a-f0-9]+)'
          url: 'https://example.com/trace/$${__value.raw}'
```

两个坑：

- **`$${__value.raw}` 里的 `$` 要写两遍。** Grafana 的 provisioning 文件会先做一次
  环境变量展开，写一个 `$` 会被吃掉。
- `datasourceUid` 指向内部数据源时才需要；指向外部 URL（比如 Jaeger 的网页）就不用。

### 指标 → 日志：给标签留一条「桥」

关键是**指标和日志上有一个同名同值的标签**。本 stack 里让 Prometheus 给 node-exporter
打上 `container` 标签，和 Alloy 给日志打的 `container` 对齐：

```yaml
  - job_name: node
    static_configs:
      - targets: ["node-exporter:9100"]
        labels:
          container: la-node-exporter     # ← 和日志侧的 container 标签同名同值
```

然后在看板 panel 的 **Data links** 里配一条：

```
标题: 查看该实例日志
URL : /explore?left={"datasource":"loki","queries":[{"expr":"{container=\"${__field.labels.container}\"}"}],"range":{"from":"${__from}","to":"${__to}"}}
```

`${__from}` / `${__to}` 会把当前图表的**时间范围**带过去——跳过去正好是尖峰那一刻的日志，
而不是最近 15 分钟。这一步最容易漏。

在 Explore 里则更简单：Loki 和 Prometheus 面板可以**上下分屏**，共享时间轴，拖一个另一个跟着动。

---

## 六、一定会撞的报错：老日志被拒

`loki.source.docker` **从头**读容器日志。宿主上有跑了几个月的容器，一启动就刷屏：

```
level=error msg="final error sending batch, no retries left, dropping data"
  component_id=loki.write.default status=400
  error="... entry with timestamp 2026-08-13 01:13:03 ignored, reason:
    'entry too far behind, oldest acceptable timestamp is: 2026-08-13T01:30:56Z'"
```

```
  error="... 17 errors like: entry for stream '{container=\"docker-plugin_daemon-1\", ...}'
    has timestamp too old: 2026-06-05T15:24:39Z,
    oldest acceptable timestamp is: 2026-08-06T02:55:59Z"
```

**是两个不同的限制**，报错文案也不同，别混：

| 报错 | 由谁控制 | 含义 |
|---|---|---|
| `entry too far behind` | 每条流的乱序窗口 | 同一条流内时间戳倒退太多 |
| `has timestamp too old` | `limits_config.reject_old_samples_max_age` | 比这个绝对时间更老的一律拒 |

怎么处理：

- **不管它。** 新日志完全不受影响，启动时刷一阵就停了。多数情况下这是对的选择——
  你本来也不需要三个月前的容器日志。
- 真要补历史：临时调大 `reject_old_samples_max_age`，导完再调回来。
- 想一开始就不读历史：在 `discovery.relabel` 里把不关心的容器过滤掉，只留你要的。

---

## 七、开销实测

```
loki           CPU=0.85%  MEM=114.1MiB
alloy          CPU=0.27%  MEM=189.5MiB
la-grafana     CPU=0.58%  MEM=305MiB
la-prometheus  CPU=0.22%  MEM=63.44MiB
```

Alloy 比 Promtail 费内存（189.5 vs 88.3 MiB），因为它是个通用数据管道，
指标/trace/profile 都能收。只收日志的话这部分是为用不上的能力付的钱，
但 Promtail 已 EOL，这不构成继续用它的理由。
