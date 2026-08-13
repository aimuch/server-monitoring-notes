# Alertmanager：路由、分组、抑制、静默

Prometheus 只负责**判断**告警成立，剩下的「发给谁、攒不攒批、要不要压掉」全是 Alertmanager 的事。

配套可跑编排：[`stacks/alerting/`](../stacks/alerting/)。

---

## 一、职责划分

```
Prometheus                     Alertmanager
  rule_files                     route          发给谁、怎么攒批
  ├─ expr 成立                   receivers      发到哪
  └─ 持续 for 时长  ──告警──►    inhibit_rules  配置态压制
                                 time_intervals 时间窗
                                 silence        运行时临时压制（API/UI）
```

**Prometheus 侧**（`prometheus.yml`）：

```yaml
rule_files:
  - /etc/prometheus/rules/*.yml

alerting:
  alertmanagers:
    - static_configs:
        - targets: ["alertmanager:9093"]
```

---

## 二、告警规则：`for` 是重点

```yaml
groups:
  - name: node
    interval: 15s
    rules:
      - alert: InstanceDown
        expr: up == 0
        for: 1m          # ← 连续 1 分钟成立才真触发
        labels:
          severity: critical
        annotations:
          summary: "{{ $labels.instance }} 掉了"
```

**没有 `for` 的规则基本都是错的**：网络抖一下、进程重启一秒，`up == 0` 瞬间成立，
半夜就把人叫起来了。`for` 期间规则处于 `pending`，够时长才变 `firing`。

`labels` 是**你自己加的**，路由靠它匹配；`annotations` 只是给人看的文本，不参与路由。

几条真能用的规则见 [`stacks/alerting/prometheus/rules/node.yml`](../stacks/alerting/prometheus/rules/node.yml)，
其中磁盘那条值得单独说：

```yaml
expr: |
  predict_linear(node_filesystem_avail_bytes{fstype!~"tmpfs|overlay"}[1h], 4*3600) < 0
  and node_filesystem_avail_bytes{fstype!~"tmpfs|overlay"} > 0
```

按过去 1 小时的斜率外推 4 小时。比「用了 80% 就报」有用得多——
一块常年 85% 但不涨的盘不该报，一块从 20% 冲到 60% 的盘该报。

规则写完先校验：

```bash
docker compose exec prometheus promtool check rules /etc/prometheus/rules/node.yml
# SUCCESS: 4 rules found
```

---

## 三、route：攒批的四个时间参数

```yaml
route:
  group_by: ["alertname", "instance"]
  group_wait: 10s
  group_interval: 30s
  repeat_interval: 1h
  receiver: default
  routes:
    - matchers: ['severity="critical"']
      receiver: critical
      group_wait: 5s
      repeat_interval: 10m
```

| 参数 | 含义 | 调错的后果 |
|---|---|---|
| `group_by` | 按哪些标签把告警攒成一批 | 设成 `[...]`（全部标签）等于不攒批，一条一个消息；设太粗则不同机器的告警糊成一条 |
| `group_wait` | 组内**第一条**到了先等多久，看还有没有同伴 | 太小则一台机器挂了发一堆消息；太大则首次通知延迟 |
| `group_interval` | 组内出现**新成员**时最快多久发下一条 | 太小会刷屏 |
| `repeat_interval` | 内容没变时多久重复提醒 | 设成 5m 之类的，一周内团队就会把机器人静音 |

子路由**从上往下匹配，命中即停**，除非写 `continue: true`。所以顺序有意义：
特殊规则放前面，兜底放最后。

`matchers` 是 v0.22+ 的写法（`['severity="critical"']`），老的 `match` / `match_re` 已废弃。

### 时间窗

```yaml
    - matchers: ['team="dba"']
      receiver: dba
      mute_time_intervals: [off-hours]

time_intervals:
  - name: off-hours
    time_intervals:
      - times: [{start_time: "00:00", end_time: "08:00"}]
        location: Asia/Shanghai
```

`mute_time_intervals` 在窗口内不发，`active_time_intervals` 反过来只在窗口内发。
**`location` 必须写**，不写按 UTC 算，中国区会差 8 小时。

---

## 四、抑制 vs 静默 —— 这两个经常搞混

|  | 抑制 inhibit | 静默 silence |
|---|---|---|
| 在哪配 | `alertmanager.yml` 里的规则，**配置态** | 运行时通过 UI / `amtool` / API 创建 |
| 生效方式 | 由**另一条告警**触发 | 手动指定标签匹配 |
| 典型场景 | 机器都 down 了，别再报它上面的服务 | 今晚要维护这台机器，先压 2 小时 |
| 有没有有效期 | 没有，源告警恢复就自动解除 | 必须指定 duration |

### 抑制

```yaml
inhibit_rules:
  - source_matchers: ['alertname="InstanceDown"']
    target_matchers: ['severity=~"warning|critical"']
    equal: ["instance"]      # ← 漏了这行会把全集群都压掉
```

**`equal` 是最容易出事的地方。** 它规定「源和目标的这些标签值必须相同才压制」。
不写的话，任意一台机器 down 就会压掉所有机器上的所有告警。

实测（发 host-c 整机 down + host-c 磁盘满 + host-d 磁盘满）：

```
  InstanceDown   instance=host-c   state=active     inhibitedBy=0
  DiskFull       instance=host-c   state=suppressed inhibitedBy=1   ← 压住了
  DiskFull       instance=host-d   state=active     inhibitedBy=0   ← 没受影响
```

注意 `InstanceDown` 自己也匹配 `target_matchers`（它 `severity=critical`），
但**没有自我抑制**——Alertmanager 内置了这个保护，不用特意排除。

### 静默

```bash
amtool silence add 'instance="host-d"' --duration=1h \
  --comment="演示静默" --author=andy --alertmanager.url=http://localhost:9093
# 5ff692b8-f84c-4080-bb24-2d81f7f2ce2f

amtool silence query  --alertmanager.url=http://localhost:9093
amtool silence expire <ID> --alertmanager.url=http://localhost:9093   # 提前解除
```

实测效果：

```
  instance=host-e   state=active     silencedBy=0    → 收到
  instance=host-d   state=suppressed silencedBy=1    → 没收到
```

静默状态存在 `--storage.path` 指向的目录里，**容器重建不加 volume 就全没了**。

---

## 五、验证技巧：别等规则真触发

调路由的时候等 CPU 真跑到 85% 太慢。直接往 Alertmanager 灌合成告警：

```bash
curl -XPOST localhost:9093/api/v2/alerts -H 'Content-Type: application/json' -d '[
  {"labels":{"alertname":"PlainWarn","severity":"warning","instance":"host-a"}},
  {"labels":{"alertname":"BigProblem","severity":"critical","instance":"host-b"}}
]'
```

只有 `labels` 是必填的，`startsAt` 不填就是现在，`endsAt` 不填就靠 `resolve_timeout` 过期。
配合上面 stack 里的 sink 容器，路由/抑制/静默的验证就是秒级、确定的。

看 Alertmanager 内部怎么判定的（比 sink 更早一层）：

```bash
curl -s 'localhost:9093/api/v2/alerts?silenced=true&inhibited=true&active=true' \
  | python3 -c "
import sys,json
for a in json.load(sys.stdin):
    s=a['status']
    print(a['labels']['alertname'], s['state'], 'inhibitedBy=',len(s['inhibitedBy']), 'silencedBy=',len(s['silencedBy']))"
```

---

## 六、几个容易踩的点

- **`resolve_timeout` 必须大于 Prometheus 的 `evaluation_interval`。** 否则告警会被判定恢复、
  下一轮又触发，反复横跳。
- **改完配置要重启（或 `POST /-/reload`）。** 单文件 bind mount 时更要注意：
  宿主侧文件被整体替换后 inode 变了，容器里还指着旧的。实测报错是
  `amtool: error: path '/etc/alertmanager/alertmanager.yml' does not exist`，restart 即恢复。
- **`--storage.path` 要挂 volume**，不然静默和抑制状态随容器消失。
- **多实例要配 `--cluster.*`**，否则每个实例都会独立发一遍通知。本 stack 是单实例，没配。
- 配置写完先 `amtool check-config`，它会告诉你路由树、receiver 数、inhibit 规则数：

  ```
  Checking '/etc/alertmanager/alertmanager.yml'  SUCCESS
  Found:
   - global config
   - route
   - 1 inhibit rules
   - 4 receivers
   - 0 templates
  ```

钉钉/飞书怎么接见 [`31-告警-钉钉飞书接入.md`](31-告警-钉钉飞书接入.md)。
