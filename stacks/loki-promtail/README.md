# loki-promtail

Loki + Promtail。**存量环境的参照物**，新部署请用 [`../loki-alloy/`](../loki-alloy/)。
对应文档 [`docs/41-日志-promtail-与迁移.md`](../../docs/41-日志-promtail-与迁移.md)。

> ⚠️ **Promtail 已于 2026-03-02 官方 EOL。** 镜像冻结在 `3.6.11`（2026-05-13），
> 而 Loki 本体已经到 `3.7.6`。官方原话：
> 「All future feature development will occur in Grafana Alloy.」

> 和 `loki-alloy` 端口冲突（3100/3000），**一次只能起一套**。

## 起停

```bash
docker compose up -d
docker compose down -v
```

- Loki：<http://localhost:3100>
- Promtail：<http://localhost:9080>
- Grafana：<http://localhost:3000>（admin/admin）

Loki 配置和文件采集目录都**复用 `loki-alloy` 那一份**，保证两套对比时只有采集端不同。

## 验证

```bash
curl -sf --retry 50 --retry-delay 2 --retry-all-errors localhost:3100/ready
curl -sf --retry 40 --retry-delay 2 --retry-all-errors localhost:9080/ready
```

采集结果和 Alloy 那套**完全一致**：

```
job 取值: ['applog', 'docker']

{'detected_level': 'error', 'filename': '/var/log/app/demo.log', 'job': 'applog',
 'level': 'ERROR', 'service_name': 'applog'}
  2026-08-13 10:50:05 ERROR 数据库连接失败 trace_id=a1b2c3d4e5f6 container=demo-app

{'container': 'docker-sandbox-1', 'detected_level': 'unknown', 'job': 'docker',
 'service_name': 'docker-sandbox-1', 'stream': 'stdout'}
```

同样会刷「老日志被拒」的 400，原因和处理完全一样，见
[`loki-alloy/README.md`](../loki-alloy/README.md)。

## 自动转成 Alloy 配置

```bash
docker run --rm -v $PWD/promtail/promtail.yaml:/p.yaml:ro grafana/alloy:v1.18.1 \
  convert --source-format=promtail /p.yaml
```

实测能完整转换本目录这份配置，输出见
[`docs/41-日志-promtail-与迁移.md`](../../docs/41-日志-promtail-与迁移.md) 第三节。

## 开销实测（同一批日志、同一个 Loki）

| | 内存 | CPU |
|---|---:|---:|
| promtail | **88.32 MiB** | 0.59% |
| alloy | 189.5 MiB | 0.27% |

Alloy 内存明显更高——它是个通用的可观测性数据管道（还能收指标、trace、profile），
不是纯日志采集器。**只收日志的场景，这部分内存是为用不上的能力付的钱**，
但 Promtail 已经 EOL，这不构成继续用它的理由。
