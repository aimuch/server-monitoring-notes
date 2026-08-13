# loki-alloy

Loki + Grafana Alloy（Promtail 的官方继任者）+ Grafana + Prometheus。
对应文档 [`docs/40-日志-loki-alloy.md`](../../docs/40-日志-loki-alloy.md)。

> 和 [`../loki-promtail/`](../loki-promtail/) 端口冲突（3100/3000），**一次只能起一套**。

## 起停

```bash
docker compose up -d
docker compose down -v
```

| 服务 | 地址 |
|---|---|
| Loki | <http://localhost:3100> |
| Alloy UI（能看组件连成的图） | <http://localhost:12345> |
| Grafana | <http://localhost:3000>（admin/admin，Loki + Prometheus 两个数据源已配好） |

`applog/` 目录挂进 Alloy 当文件采集的演示目录，往里写 `.log` 就会被采走。

## 验证

```bash
curl -sf --retry 50 --retry-delay 2 --retry-all-errors localhost:3100/ready
curl -sf --retry 40 --retry-delay 2 --retry-all-errors localhost:12345/-/ready
```

### Alloy 组件都健康吗

```bash
curl -s localhost:12345/api/v0/web/components | python3 -c "
import sys,json
for c in json.load(sys.stdin):
    print(f\"  {c['localID']:32} {c['health']['state']}\")"
```

实测：

```
  loki.write.default               healthy
  loki.process.add_level           healthy
  discovery.docker.containers      healthy
  discovery.relabel.containers     healthy
  loki.source.docker.containers    healthy
  local.file_match.applogs         healthy
  loki.source.file.applogs         healthy
```

### 日志真的进去了吗

```bash
curl -s localhost:3100/loki/api/v1/labels
# ['container', 'filename', 'job', 'level', 'service_name']

curl -s localhost:3100/loki/api/v1/label/job/values
# ['applog', 'docker']
```

`loki.process` 里的 `stage.regex` + `stage.labels` 生效了 —— `level` 成了标签：

```
{'detected_level': 'error', 'filename': '/var/log/app/demo.log', 'job': 'applog',
 'level': 'ERROR', 'service_name': 'applog'}
  2026-08-13 10:50:05 ERROR 数据库连接失败 trace_id=a1b2c3d4e5f6 container=demo-app
```

> `detected_level` 和 `service_name` 是 **Loki 3.x 自己加的**，不是配置里写的。

### LogQL

```bash
curl -s --get localhost:3100/loki/api/v1/query_range \
  --data-urlencode 'query={job="applog", level="ERROR"}' --data-urlencode 'limit=5'
```

日志转指标（哪个容器最能刷日志）：

```bash
curl -s --get localhost:3100/loki/api/v1/query \
  --data-urlencode 'query=sum by (container) (count_over_time({job="docker"}[5m]))'
```

实测：

```
  la-grafana                   1864
  loki                         124
  la-node-exporter             58
  alloy                        32
  la-prometheus                21
```

### Grafana 数据源

```bash
for uid in prometheus loki; do curl -su admin:admin "localhost:3000/api/datasources/uid/$uid/health"; done
# prometheus   OK - Successfully queried the Prometheus API.
# loki         OK - Data source successfully connected.
```

## 一定会看到的报错：老日志被拒

`loki.source.docker` 会**从头**读容器日志。宿主上跑了很久的容器，历史日志一送就被 Loki 拒：

```
level=error msg="final error sending batch, no retries left, dropping data"
  component_id=loki.write.default host=loki:3100 status=400
  error="server returned HTTP status 400 Bad Request (400):
    entry with timestamp 2026-08-13 01:13:03 ignored, reason: 'entry too far behind,
    oldest acceptable timestamp is: 2026-08-13T01:30:56Z'"
```

```
  error="... 17 errors like: entry for stream '{container=\"docker-plugin_daemon-1\", ...}'
    has timestamp too old: 2026-06-05T15:24:39Z,
    oldest acceptable timestamp is: 2026-08-06T02:55:59Z"
```

两个不同的限制，别混：

| 报错 | 由谁控制 | 说明 |
|---|---|---|
| `entry too far behind` | 每条流的乱序窗口 | 同一条流里时间戳倒退太多 |
| `has timestamp too old` | `limits_config.reject_old_samples_max_age`（本配置 168h） | 比这个更老的日志一律拒 |

**新日志完全不受影响**，只是启动时会刷一阵。处理办法见文档第六节。

## 开销实测

```
loki           CPU=0.85%  MEM=114.1MiB
alloy          CPU=0.27%  MEM=189.5MiB
la-grafana     CPU=0.58%  MEM=305MiB
la-prometheus  CPU=0.22%  MEM=63.44MiB
```
