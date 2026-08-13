# alerting

Prometheus + Alertmanager + 一个把报文原样存下来的 sink + 钉钉/飞书适配器。
对应文档 [`docs/30-告警-alertmanager.md`](../../docs/30-告警-alertmanager.md)、
[`docs/31-告警-钉钉飞书接入.md`](../../docs/31-告警-钉钉飞书接入.md)。

## 起停

```bash
docker compose up -d
docker compose down -v
```

| 服务 | 地址 | 说明 |
|---|---|---|
| Prometheus | <http://localhost:9090> | 带 4 条机器告警规则 |
| Alertmanager | <http://localhost:9093> | 路由 / 抑制 / 静默 |
| sink | <http://localhost:8080> | 假机器人：`GET /` 看收到的全部报文，`DELETE /` 清空 |
| PrometheusAlert | <http://localhost:8081> | 钉钉/飞书适配器（admin/admin） |

`sink` 是本仓库自己写的 30 行 Python（[`sink/sink.py`](sink/sink.py)），
用途是在**没有真实钉钉/飞书 token** 的前提下把实际发出去的报文抓下来。

## 验证

### 配置先过静态检查

```bash
docker compose exec alertmanager amtool check-config /etc/alertmanager/alertmanager.yml
# Checking '/etc/alertmanager/alertmanager.yml'  SUCCESS
# Found:
#  - global config
#  - route
#  - 1 inhibit rules
#  - 4 receivers
#  - 0 templates

docker compose exec prometheus promtool check rules /etc/prometheus/rules/node.yml
# SUCCESS: 4 rules found
```

> **改完 `alertmanager.yml` 一定要 `docker compose restart alertmanager`。**
> 单文件 bind mount 在宿主侧文件被**整体替换**（大多数编辑器的保存方式）后 inode 就变了，
> 容器里看到的还是旧 inode。实测表现是 `amtool check-config` 报
> `path '/etc/alertmanager/alertmanager.yml' does not exist`，restart 后恢复。

### 路由：不等规则触发，直接灌合成告警

```bash
curl -XPOST localhost:9093/api/v2/alerts -H 'Content-Type: application/json' -d '[
  {"labels":{"alertname":"PlainWarn","severity":"warning","instance":"host-a"}},
  {"labels":{"alertname":"BigProblem","severity":"critical","instance":"host-b"}},
  {"labels":{"alertname":"SlowQuery","severity":"warning","team":"dba","instance":"db-1"}}
]'
curl -s localhost:8080/ | python3 -m json.tool
```

实测（等 `group_wait` 后）：

```
  sink 收到 path=/critical  receiver=critical  alerts=['BigProblem']
  sink 收到 path=/dba       receiver=dba       alerts=['SlowQuery']
  sink 收到 path=/default   receiver=default   alerts=['PlainWarn']
```

### 抑制

发「host-c 整机 down」+「host-c 磁盘满」+「host-d 磁盘满」：

```
[Alertmanager 内部状态]
  InstanceDown   instance=host-c   state=active     inhibitedBy=0
  DiskFull       instance=host-c   state=suppressed inhibitedBy=1   ← 被压住
  DiskFull       instance=host-d   state=active     inhibitedBy=0
  InstanceDown   instance=nowhere:9100 state=active               ← 真规则烧出来的

[sink 实际收到的]
  path=/critical  InstanceDown   instance=host-c
  path=/default   DiskFull       instance=host-d
```

`nowhere:9100` 那条是 `prometheus.yml` 里故意留的抓不到的 target 触发的真告警，
证明 Prometheus → Alertmanager 这条链是通的，不只是合成告警在跑。

### 静默

```bash
docker compose exec alertmanager amtool silence add 'instance="host-d"' \
  --duration=1h --comment="演示静默" --author=andy --alertmanager.url=http://localhost:9093
# 5ff692b8-f84c-4080-bb24-2d81f7f2ce2f

docker compose exec alertmanager amtool silence query --alertmanager.url=http://localhost:9093
```

之后再发 host-d / host-e 两条：

```
  instance=host-e   state=active     silencedBy=0    → sink 收到
  instance=host-d   state=suppressed silencedBy=1    → sink 没收到
```

## 开销实测

```
alertmanager      CPU=0.07%  MEM=36.07MiB
am-prometheus     CPU=0.24%  MEM=80.46MiB
prometheus-alert  CPU=0.00%  MEM=19.55MiB
alert-sink        CPU=0.02%  MEM=14.85MiB
```
