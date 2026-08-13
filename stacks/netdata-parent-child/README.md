# netdata-parent-child

1 个 parent + 2 个 child 的流式复制集群，只有 parent 暴露 19999，在一个 UI 里看全部节点。
对应文档 [`docs/11-netdata-集群-parent-child.md`](../../docs/11-netdata-集群-parent-child.md)。

## 起停

```bash
docker compose up -d
docker compose down -v
```

UI：<http://localhost:19999> —— 左上角节点下拉里应能切换 `nd-parent` / `nd-child1` / `nd-child2`。

## 验证

**child 大约在 parent 就绪后 10~15 秒才接上**，所以不能只等 parent 起来就断言，要轮询节点数：

```bash
# 轮询到 3 个节点为止（不用 sleep）
until [ "$(curl -s localhost:19999/api/v2/nodes | python3 -c 'import sys,json;print(len(json.load(sys.stdin)["nodes"]))' 2>/dev/null)" = 3 ]; do
  curl -s --retry 1 --retry-delay 2 --retry-all-errors --max-time 3 http://127.0.0.1:1/ -o /dev/null 2>/dev/null
done

curl -s localhost:19999/api/v1/info | python3 -c "
import sys,json
for h in json.load(sys.stdin)['mirrored_hosts_status']:
    print(h['hostname'], 'hops=', h['hops'], 'reachable=', h['reachable'])"
```

实测输出：

```
nd-parent hops= 0 reachable= True
nd-child2 hops= 1 reachable= True
nd-child1 hops= 1 reachable= True
```

`hops=0` 是 parent 自己，`hops=1` 是直连上来的 child。parent 的节点标签里 `_is_parent=true`。

## 踩过的坑

**1. v2.x 改了 stream.conf 的键名，照抄 v1 教程会静默不生效**

| v1（网上大多数教程） | v2.11 |
|---|---|
| `default memory mode = dbengine` | `db = dbengine` |
| `default history = 3600` | `retention = 3600` |
| `health enabled by default = auto` | `health enabled = auto` |

parent 段还多了个 `type = api`。用错旧键名**不报错**，只是不生效。

**2. API key 不匹配的报错长这样**（child 侧，parent 侧只留一条 403 访问日志）：

```
level=error thread=SNDR-CN[0] node=nd-badkey code=403
msg="STREAM CONNECT 'nd-badkey' [to parent:19999]: remote server denied access, probably we don't have the right API key? - will retry in 60 secs, at 2026-08-13T00:59:48Z"
```

注意**重试间隔 60 秒**，改完配置别急着看日志。

**3. 每个 child 必须有独立的 `/var/lib/netdata` volume。**
machine GUID 存在 `/var/lib/netdata/registry/netdata.public.unique.id`，共用 volume 会让两个
child 拿到同一个 GUID，parent 上就只剩一个节点。同理 `hostname:` 必须显式写，否则是容器 ID。

**4. 两条可以无视的噪音日志：**

- `STREAM PARENTS ...: failed to extract fields from JSON stream info response ... status reported (404)`
  —— child 首次连接前探测 `/api/v3/stream_info`，parent 还不认识它，**连接成功的 child 也有这条**。
- `DISKSPACE: Mount point '/etc/netdata/stream.conf' ... is not a directory`
  —— 单文件 bind mount 被 diskspace 采集器当成挂载点了。要消掉就改成挂整个目录。

## 开销实测

```
nd-parent  CPU=3.06%  MEM=147.3MiB
nd-child1  CPU=6.58%  MEM=121.7MiB
nd-child2  CPU=2.83%  MEM=106.4MiB
```

child 这里仍然用了默认的 `db = dbengine`（本地也存一份）。真实环境里 child 可以在
`netdata.conf` 里设 `[db] db = ram` 只做中转，进一步降内存和磁盘。
