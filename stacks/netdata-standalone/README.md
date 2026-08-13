# netdata-standalone

单机 Netdata，一个容器起来就有全套图表。对应文档 [`docs/10-netdata-单机.md`](../../docs/10-netdata-单机.md)。

## 起停

```bash
docker compose up -d
docker compose down       # 保留历史数据
docker compose down -v    # 连 dbengine 数据一起删
```

UI：<http://localhost:19999>

## 验证

```bash
# 1. 等就绪（别用 sleep，用 curl 重试）
curl -sf --retry 40 --retry-delay 2 --retry-all-errors localhost:19999/api/v1/info >/dev/null && echo ok

# 2. 看节点名和版本
curl -s localhost:19999/api/v2/nodes | python3 -c "
import sys,json
for n in json.load(sys.stdin)['nodes']:
    print(n['nm'], n['v'], n['labels'].get('_install_type'))"
# netdata-standalone v2.11.0 oci

# 3. 指标确实在采（这条是判断「活没活」最靠谱的）
curl -s 'localhost:19999/api/v1/allmetrics?format=prometheus' | grep -vc '^#'
# 2518
```

> **不要用 `/api/v1/info` 里的 `charts-count` / `metrics-count` 判断死活。**
> v2.11 上这两个字段恒为 `0`，即使指标正在正常采集。用上面第 3 条的 allmetrics 行数。

## macOS + OrbStack 上跑的话

本文件按**真实目标环境（Linux 服务器）**写。在 macOS 上它能起来，但 `/proc`、`/sys`、
`/etc/passwd`、`/etc/os-release` 挂进来的是 **OrbStack Linux 虚拟机**的，不是 macOS 宿主的：

```bash
docker exec netdata cat /host/etc/os-release
# PRETTY_NAME="OrbStack"        ← 所以 UI 里 os_name 显示 unknown
```

即：**在 mac 上你监控的是那台 Linux VM，不是你的 mac。** 验证编排语法和 Netdata 行为够用，
看真实机器指标必须部署到 Linux 服务器上。

## 已知噪音日志

挂了 `docker.sock` 之后，go.d 会自动发现宿主上其它容器里的服务（nginx / postgres / redis …）
并尝试采集，没配密码就会刷：

```
level=error msg="check failed: NOAUTH Authentication required." plugin=go.d collector=redis job=docker_docker-redis-1 config_source=discovered/sd:docker
```

不影响系统指标。要么给这些服务配只读采集账号，要么关掉对应 collector（见文档）。

OrbStack VM 里没有 PSI，所以还会有几条 `Cannot read pressure information from /host/proc/pressure/*`，
Linux 宿主上不会有。

## 开销实测

```
netdata  CPU=3.21%  MEM=299.9MiB
```
