# blackbox

blackbox_exporter 拨测：HTTP / TCP / ICMP。对应文档
[`docs/50-拨测-blackbox-exporter.md`](../../docs/50-拨测-blackbox-exporter.md)。

## 起停

```bash
docker compose up -d
docker compose down -v
```

- blackbox_exporter：<http://localhost:9115>
- Prometheus：<http://localhost:9090>
- 靶子 `target-nginx`：只在 compose 网络内，不映射宿主端口

## 验证

直接手工探一次（不经过 Prometheus，调 module 时最方便）：

```bash
curl -s 'localhost:9115/probe?target=http://target-nginx&module=http_2xx' | grep -E '^probe_'
```

实测：

```
probe_dns_lookup_time_seconds 0.000648961
probe_duration_seconds 0.001673091
probe_http_status_code 200
probe_success 1
```

```bash
curl -s 'localhost:9115/probe?target=target-nginx:80&module=tcp_connect' | grep '^probe_success'
# probe_success 1

curl -s 'localhost:9115/probe?target=target-nginx&module=icmp' | grep -E '^probe_success|^probe_icmp'
# probe_icmp_duration_seconds{phase="resolve"} 0.000249043
# probe_icmp_duration_seconds{phase="rtt"} 9.9209e-05
# probe_icmp_duration_seconds{phase="setup"} 4.7792e-05
# probe_icmp_reply_hop_limit 64
# probe_success 1
```

Prometheus 侧七个 target 全 up：

```
  blackbox-exporter    instance=blackbox:9115              health=up
  blackbox-http        instance=http://target-nginx        health=up
  blackbox-http        instance=https://www.baidu.com      health=up
  blackbox-icmp        instance=target-nginx               health=up
  blackbox-icmp        instance=1.1.1.1                    health=up
  blackbox-tcp         instance=target-nginx:80            health=up
  prometheus           instance=localhost:9090             health=up
```

证书到期天数（实测 baidu 还剩 164 天）：

```bash
curl -s --data-urlencode 'query=(probe_ssl_earliest_cert_expiry - time()) / 86400' \
  localhost:9090/api/v1/query
```

## 最大的坑：target `health=up` ≠ 探测成功

`health=up` 只说明 **Prometheus 成功抓到了 blackbox 的 `/probe` 响应**，
探测本身成没成功要看 `probe_success`。实测一个根本不存在的域名：

```bash
curl -s 'localhost:9115/probe?target=http://no-such-host:80&module=http_2xx' | grep '^probe_success'
# probe_success 0        ← 探测失败
```

而这个 target 在 Prometheus 里照样是 `health=up`。**告警必须写 `probe_success == 0`，
不能写 `up == 0`。**

## ICMP 权限：四种组合实测

见文档第四节，结论是「非特权 ICMP socket」和「CAP_NET_RAW」两条路通一条即可：

| capabilities | `net.ipv4.ping_group_range` | `probe_success` |
|---|---|---|
| 默认（Docker 默认含 NET_RAW） | `0 2147483647` | 1 |
| `--cap-drop=ALL` | `0 2147483647` | 1 |
| 默认 | `1 0` | 1 |
| `--cap-drop=ALL` | `1 0` | **0** |
| `--cap-drop=ALL --cap-add=NET_RAW` | `1 0` | 1 |

## 开销实测

```
blackbox       CPU=0.00%  MEM=16.25MiB
bb-prometheus  CPU=0.25%  MEM=77.48MiB
target-nginx   CPU=0.00%  MEM=8.227MiB
```
