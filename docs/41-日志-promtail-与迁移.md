# Promtail：现状与迁移到 Alloy

配套可跑编排：[`stacks/loki-promtail/`](../stacks/loki-promtail/)。

---

## 一、先说结论：Promtail 已经 EOL

> **Promtail is end of life (EOL) as of March 2, 2026. Commercial support has ended.
> No future support or updates will be provided. All future feature development
> will occur in Grafana Alloy.**
> —— Grafana 官方文档

能佐证的客观事实（2026-08-13 查）：

| | Promtail | Loki 本体 | Alloy |
|---|---|---|---|
| 最新镜像 | `3.6.11` | `3.7.6` | `v1.18.1` |
| 最后更新 | 2026-05-13 | 2026-08-06 | 2026-08-06 |

Loki 已经发到 3.7.x，**Promtail 没有对应的 3.7 镜像**——它已经不跟着 Loki 一起发版了。

所以这篇的定位是：**存量环境的参照物 + 迁移指南**。新部署直接看
[`40-日志-loki-alloy.md`](40-日志-loki-alloy.md)。

---

## 二、Promtail 配置长什么样

和 Alloy 那套功能完全等价的一份（见
[`stacks/loki-promtail/promtail/promtail.yaml`](../stacks/loki-promtail/promtail/promtail.yaml)）：

```yaml
server:
  http_listen_port: 9080
  grpc_listen_port: 0

# 记录每个文件读到哪儿了，重启后接着读
positions:
  filename: /tmp/positions.yaml

clients:
  - url: http://loki:3100/loki/api/v1/push

scrape_configs:
  - job_name: docker
    docker_sd_configs:
      - host: unix:///var/run/docker.sock
        refresh_interval: 5s
    relabel_configs:
      - source_labels: ["__meta_docker_container_name"]
        regex: "/(.*)"
        target_label: container
      - source_labels: ["__meta_docker_container_log_stream"]
        target_label: stream
      - target_label: job
        replacement: docker
    pipeline_stages:
      - regex:
          expression: "(?i)(?P<level>ERROR|WARN|INFO|DEBUG)"
      - labels:
          level:

  - job_name: applog
    static_configs:
      - targets: [localhost]
        labels:
          job: applog
          __path__: /var/log/app/*.log
```

结构是 Prometheus 那套的翻版：`scrape_configs` + `relabel_configs`，
文件路径靠特殊标签 `__path__` 指定。

**实测采集结果和 Alloy 那套完全一致**，同样的标签、同样的流：

```
job 取值: ['applog', 'docker']

{'detected_level': 'error', 'filename': '/var/log/app/demo.log', 'job': 'applog',
 'level': 'ERROR', 'service_name': 'applog'}
  2026-08-13 10:50:05 ERROR 数据库连接失败 trace_id=a1b2c3d4e5f6 container=demo-app
```

「老日志被拒」的 400 报错也一模一样，原因和处理见
[`40`](40-日志-loki-alloy.md) 第六节。

---

## 三、迁移：官方有自动转换工具

**别手抄。** Alloy 自带 `convert`：

```bash
docker run --rm -v $PWD/promtail/promtail.yaml:/p.yaml:ro grafana/alloy:v1.18.1 \
  convert --source-format=promtail /p.yaml
```

实测把上面那份配置完整转了出来：

```alloy
discovery.docker "docker" {
	host             = "unix:///var/run/docker.sock"
	refresh_interval = "5s"
}

discovery.relabel "docker" {
	targets = []
	rule {
		source_labels = ["__meta_docker_container_name"]
		regex         = "/(.*)"
		target_label  = "container"
	}
	rule {
		source_labels = ["__meta_docker_container_log_stream"]
		target_label  = "stream"
	}
	rule {
		target_label = "job"
		replacement  = "docker"
	}
}

loki.source.docker "docker" {
	host             = "unix:///var/run/docker.sock"
	targets          = discovery.docker.docker.targets
	forward_to       = [loki.process.docker.receiver]
	relabel_rules    = discovery.relabel.docker.rules
	refresh_interval = "5s"
}

loki.process "docker" {
	forward_to = [loki.write.default.receiver]
	stage.regex {
		expression = "(?i)(?P<level>ERROR|WARN|INFO|DEBUG)"
	}
	stage.labels {
		values = { level = null }
	}
}

loki.source.file "applog" {
	targets = [{
		__address__ = "localhost",
		__path__    = "/var/log/app/*.log",
		job         = "applog",
	}]
	forward_to = [loki.process.applog.receiver]
	file_match { enabled = true }
	legacy_positions_file = "/tmp/positions.yaml"
}

loki.write "default" {
	endpoint {
		url = "http://loki:3100/loki/api/v1/push"
	}
	external_labels = {}
}
```

两处值得注意的地方：

- 转换器用的是 **`relabel_rules = discovery.relabel.docker.rules`**，
  比手写的 `targets = discovery.relabel.xxx.output` 更直接——
  relabel 规则作为规则传进去，而不是先算出 targets 再传。手写时也推荐这个写法。
- **`legacy_positions_file = "/tmp/positions.yaml"`** —— 它会读你原来的 positions 文件，
  所以**迁移不会重读一遍全部历史日志**。这个字段是平滑切换的关键，别手动删掉。

`convert` 遇到不支持的配置会输出警告并跳过，转完**务必和原配置对一遍**，
别直接上生产。

---

## 四、配置项对照表

| Promtail | Alloy | 说明 |
|---|---|---|
| `clients[].url` | `loki.write "x" { endpoint { url = ... } }` | 出口 |
| `positions.filename` | `loki.source.file` 的 `legacy_positions_file`；新装用 `/var/lib/alloy/data` volume | 读取位置 |
| `scrape_configs[].static_configs` + `__path__` | `local.file_match` + `loki.source.file` | **一个拆成两个组件** |
| `scrape_configs[].docker_sd_configs` | `discovery.docker` + `loki.source.docker` | 同上 |
| `scrape_configs[].kubernetes_sd_configs` | `discovery.kubernetes` + `loki.source.kubernetes` | 同上 |
| `relabel_configs` | `discovery.relabel` 里的 `rule { }` | 字段名基本没变 |
| `pipeline_stages[].regex` | `loki.process` 里的 `stage.regex` | |
| `pipeline_stages[].labels` | `stage.labels { values = {...} }` | |
| `pipeline_stages[].json` | `stage.json` | |
| `pipeline_stages[].timestamp` | `stage.timestamp` | |
| `pipeline_stages[].multiline` | `stage.multiline` | |
| `server.http_listen_port: 9080` | 命令行 `--server.http.listen-addr=0.0.0.0:12345` | 端口默认值也变了 |

思路上的转变：Promtail 是**一份配置里若干个 job**，Alloy 是**一堆组件连成的图**。
同一个 `loki.process` 可以被多个采集源 `forward_to`，复用比 Promtail 方便。

---

## 五、迁移检查清单

1. `alloy convert --source-format=promtail` 生成初版配置，**逐条和原配置对照**。
2. 保留 `legacy_positions_file`，避免重读历史日志。
3. 容器化部署记得 `user: root`（读 `docker.sock`）+ 挂 `/var/lib/alloy/data`。
4. 先在**一台机器**上并行跑 Alloy 和 Promtail，比对 Loki 里两边的流和标签是否一致，
   再全量替换。标签对不上的话看板和告警会全瞎。
5. 内存要多准备一点：实测同样的采集量，**Promtail 88.32 MiB / Alloy 189.5 MiB**。
6. 端口从 9080 变成 12345，监控自身健康的探针记得改。

---

## 六、开销对比（同一批日志、同一个 Loki）

| | 内存 | CPU |
|---|---:|---:|
| promtail | **88.32 MiB** | 0.59% |
| alloy | 189.5 MiB | 0.27% |

Alloy 内存高一倍多，因为它是通用可观测性管道（指标/日志/trace/profile 都收），
不是纯日志采集器。**这是唯一一个 Promtail 还占优的地方**，
但在一个 EOL 组件上省 100 MB 不是个划算的交易。
