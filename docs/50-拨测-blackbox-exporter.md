# blackbox_exporter：从外面探活

前面那些 exporter 都是**在机器里面**看资源。blackbox_exporter 反过来——
从外部发请求，看服务到底还能不能用。机器 CPU 内存全绿但接口 502，只有拨测能发现。

配套可跑编排：[`stacks/blackbox/`](../stacks/blackbox/)。

---

## 一、工作方式

和普通 exporter**不一样**：它不暴露自己的状态，而是接受参数、现场发起一次探测：

```
GET /probe?target=<被测目标>&module=<用哪种探测方式>
```

每次请求探一次，返回这次探测的结果指标。所以 Prometheus 那边要用 relabel 把「被测目标」
从 target 列表搬到 URL 参数里（见第三节）。

调试时直接 curl 最方便，不用等 Prometheus 抓：

```bash
curl -s 'localhost:9115/probe?target=http://target-nginx&module=http_2xx' | grep -E '^probe_'
```

```
probe_dns_lookup_time_seconds 0.000648961
probe_duration_seconds 0.001673091
probe_http_status_code 200
probe_success 1
```

加 `&debug=true` 会连探测过程的日志一起返回，排查失败原因时很有用。

---

## 二、module：探测方式定义

`blackbox.yml` 里一个 module 就是「一种探测方式 + 一组判定条件」：

```yaml
modules:
  http_2xx:
    prober: http
    timeout: 5s
    http:
      valid_http_versions: ["HTTP/1.1", "HTTP/2.0"]
      valid_status_codes: []          # 空 = 默认 2xx
      method: GET
      follow_redirects: true
      preferred_ip_protocol: ip4
      ip_protocol_fallback: false
```

**`preferred_ip_protocol: ip4` 建议显式写。** 默认优先 IPv6，很多环境没有 v6，
表现是每次探测都先白等一个超时，`probe_duration_seconds` 平白多几秒。

常用 prober：

| prober | 用途 | 关键配置 |
|---|---|---|
| `http` | 网页/接口探活 | `valid_status_codes`、`fail_if_body_not_matches_regexp`、`headers` |
| `tcp` | 数据库、Redis 这类非 HTTP 服务 | `query_response` 可以做简单的收发校验 |
| `icmp` | 网络连通性 | 权限问题见第四节 |
| `dns` | DNS 解析是否正常 | `query_name`、`query_type`、`validate_answer_rrs` |
| `grpc` | gRPC 健康检查 | |

只探端口通不通往往不够，**要探到「内容是对的」**：

```yaml
  http_2xx_body:
    prober: http
    http:
      valid_status_codes: [200]
      fail_if_body_not_matches_regexp:
        - "(?i)nginx"
```

服务挂成默认错误页时端口还是通的、状态码可能还是 200，只有校验响应体才发现得了。

### 主要指标

| 指标 | 含义 |
|---|---|
| `probe_success` | **0/1，唯一该拿来告警的那个** |
| `probe_duration_seconds` | 整次探测耗时 |
| `probe_http_status_code` | HTTP 状态码 |
| `probe_http_duration_seconds{phase=...}` | 分阶段耗时：`resolve`/`connect`/`tls`/`processing`/`transfer` |
| `probe_ssl_earliest_cert_expiry` | 证书到期的 Unix 时间戳 |
| `probe_icmp_duration_seconds{phase=...}` | ICMP 的 `resolve`/`setup`/`rtt` |

---

## 三、Prometheus 侧的 relabel 四件套

这段是 blackbox 的固定套路，每次都得查文档，抄下来记住：

```yaml
  - job_name: blackbox-http
    metrics_path: /probe
    params:
      module: [http_2xx]
    static_configs:
      - targets:
          - http://target-nginx
          - https://www.baidu.com
    relabel_configs:
      # 1. 把要探测的地址从 __address__ 挪到 URL 查询参数 target
      - source_labels: [__address__]
        target_label: __param_target
      # 2. 让指标上的 instance 显示被测目标，而不是 blackbox 自己
      - source_labels: [__param_target]
        target_label: instance
      # 3. 真正要去连的是 blackbox_exporter
      - target_label: __address__
        replacement: blackbox:9115
```

理解的关键：`static_configs.targets` 里写的**不是要连的地址**，是**要探测的目标**。
relabel 做的就是把它挪到 `__param_target`，再把真正要连的地址（blackbox 自己）填回 `__address__`。

漏掉第 2 步的话，所有探测结果的 `instance` 都是 `blackbox:9115`，
几十个被测目标的指标全糊在一起，根本没法用。

---

## 四、最大的坑：`health=up` 不代表探测成功

**Prometheus 里 target 的 `health=up` 只表示「成功抓到了 blackbox 的响应」**，
和探测本身成没成功是两回事。实测一个根本不存在的域名：

```bash
curl -s 'localhost:9115/probe?target=http://no-such-host:80&module=http_2xx' | grep '^probe_success'
# probe_success 0
```

这个 target 在 Prometheus 里照样 `health=up`。

所以告警规则必须是：

```promql
# 对：探测失败
probe_success == 0

# 错：这只能发现 blackbox_exporter 自己挂了
up{job=~"blackbox-.*"} == 0
```

两条都要有——前者管被测服务，后者管拨测器自己。

---

## 五、ICMP 的权限：四种组合实测

网上普遍说「容器里 ICMP 要加 `CAP_NET_RAW`」，实测下来更准确的说法是
**两条路通一条即可**：

1. **非特权 ICMP socket**（`SOCK_DGRAM` + `IPPROTO_ICMP`）—— 要求内核的
   `net.ipv4.ping_group_range` 覆盖当前进程的 GID；
2. **raw socket** —— 要求 `CAP_NET_RAW`。

blackbox_exporter 先试第 1 条，失败再试第 2 条。实测矩阵：

| capabilities | `net.ipv4.ping_group_range` | `probe_success` |
|---|---|---|
| Docker 默认 | `0 2147483647`（放开） | 1 |
| `--cap-drop=ALL` | `0 2147483647` | 1 ← 靠非特权 socket |
| Docker 默认 | `1 0`（禁止） | 1 ← 靠 NET_RAW |
| `--cap-drop=ALL` | `1 0` | **0** ← 两条路都断 |
| `--cap-drop=ALL --cap-add=NET_RAW` | `1 0` | 1 |

**注意 Docker 的默认 capability 集里本来就含 `NET_RAW`**，所以 compose 里写
`cap_add: [NET_RAW]` 在默认配置下是个 no-op。真会踩到的是**加固环境**：
k8s 里常见的 `securityContext.capabilities.drop: [ALL]` + 宿主 `ping_group_range` 收紧。

两条路都断时的报错长这样：

```
level=ERROR source=icmp.go:178 msg="Unable to do unprivileged listen on socket, will attempt privileged"
  module=icmp target=target-nginx err="socket: permission denied"
level=ERROR source=icmp.go:187 msg="Error listening to socket"
  module=icmp target=target-nginx err="listen ip4:icmp 0.0.0.0: socket: operation not permitted"
level=ERROR source=handler.go:130 msg="Probe failed" module=icmp target=target-nginx
probe_success 0
```

看到 `operation not permitted` 就是这个问题。

---

## 六、常用告警规则

```yaml
- alert: ProbeDown
  expr: probe_success == 0
  for: 2m
  labels: {severity: critical}
  annotations:
    summary: "{{ $labels.instance }} 探测失败"

- alert: ProbeSlow
  expr: probe_duration_seconds > 2
  for: 5m
  labels: {severity: warning}

- alert: SslCertExpiringSoon
  # 证书 30 天内到期
  expr: (probe_ssl_earliest_cert_expiry - time()) / 86400 < 30
  labels: {severity: warning}
  annotations:
    summary: "{{ $labels.instance }} 证书还剩 {{ $value | printf \"%.0f\" }} 天"

- alert: BlackboxExporterDown
  # 拨测器自己挂了 —— 上面三条就全瞎了
  expr: up{job=~"blackbox-.*"} == 0
  for: 2m
  labels: {severity: critical}
```

证书那条实测（`(probe_ssl_earliest_cert_expiry - time()) / 86400`）：

```
  剩余天数 https://www.baidu.com: 164.0
```

告警怎么发见 [`30-告警-alertmanager.md`](30-告警-alertmanager.md)。

---

## 七、目标多了之后

`static_configs` 里手写十几个目标还行，再多就该换 `file_sd_configs`，
和 [`20-prometheus-node-exporter.md`](20-prometheus-node-exporter.md) 里那套一样：

```yaml
    file_sd_configs:
      - files: ["/etc/prometheus/targets/probes/*.yml"]
        refresh_interval: 30s
```

```yaml
# targets/probes/web.yml
- targets: ["https://a.example.com", "https://b.example.com"]
  labels:
    team: web
    env: prod
```

改文件即生效，不用重载 Prometheus。
