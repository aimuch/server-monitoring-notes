# Netdata 集群：parent / child 流式复制

每台机器都开个 19999 端口挨个点着看，超过三五台就不现实了。Netdata 的解法是
**streaming**：业务机（child）把指标实时推给一台监控机（parent），在 parent 一个 UI 里看全部。

配套可跑编排：[`stacks/netdata-parent-child/`](../stacks/netdata-parent-child/)（1 parent + 2 child）。

---

## 一、原理

```
child1 ──┐
child2 ──┼──► parent (19999)  ──►  一个 UI 看全部节点
child3 ──┘     存所有人的数据
               对所有人跑告警
```

- child 照常采集，但可以**不落盘**（`db = ram`），只把指标流给 parent；
- parent 用自己的 dbengine 存下所有 child 的数据，UI 左上角下拉切节点；
- 断线时 child 会缓存并在重连后**补传**（replication），不会断一个洞；
- parent 还能再往上一级 parent 转发，做多级汇聚（本文不展开）。

只有 parent 需要暴露端口，child 的 19999 可以只监听 `127.0.0.1`。

---

## 二、配置

两侧都改 `stream.conf`（`cd /etc/netdata && ./edit-config stream.conf`）。

先生成一个 API key，两侧必须一致：

```bash
uuidgen
# dd872aac-b361-4aff-b7f0-12231f776c41
```

### child 侧（发送端）

```ini
[stream]
    enabled = yes
    # 格式 [PROTOCOL:]HOST[:PORT]，多个用空格隔开，取第一个连得上的
    destination = 10.0.0.10:19999
    api key = dd872aac-b361-4aff-b7f0-12231f776c41
```

想让 child 完全不落盘（省内存和磁盘），再在 `netdata.conf` 里：

```ini
[db]
    db = ram
```

实测生效后 netdata 启动日志里会写 `memory mode ram, history entries 4096`，
`/api/v1/info` 的 `memory-mode` 也变成 `ram`。

### parent 侧（接收端）

```ini
[stream]
    enabled = no          # parent 自己不往上游转发

[dd872aac-b361-4aff-b7f0-12231f776c41]
    type = api
    enabled = yes
    allow from = 10.0.0.*   # 生产环境务必收窄，别用 *
    db = dbengine
    retention = 3600
    health enabled = auto
```

**段名就是 API key。**

---

## 三、坑一：v2.x 改了键名，照抄老教程会静默失效

网上绝大多数 parent/child 教程是 v1 时代写的。v2.11 的 stock `stream.conf` 里
（`/usr/lib/netdata/conf.d/stream.conf`，实际有效行只有下面这些）：

```ini
[stream]
    enabled = no
    destination =
    api key =
[API_KEY]
    type = api
    enabled = no
[MACHINE_GUID]
    type = machine
    enabled = no
```

对照表：

| v1（老教程里的写法） | v2.11 |
|---|---|
| `default memory mode = dbengine` | `db = dbengine` |
| `default history = 3600` | `retention = 3600` |
| `health enabled by default = auto` | `health enabled = auto` |
| （无） | `type = api`（parent 段新增） |

**用旧键名不会报错**，netdata 直接忽略，落回默认值。表现就是「配了但没生效」，很难查。

---

## 四、坑二：API key 不匹配的报错长这样

实测用一个错的 key 去连，**child 侧**日志：

```
level=error thread=SNDR-CN[0] node=nd-badkey code=403
msg="STREAM CONNECT 'nd-badkey' [to parent:19999]: remote server denied access,
     probably we don't have the right API key? - will retry in 60 secs, at 2026-08-13T00:59:48Z"
```

parent 侧只有一条 403 的访问日志，没有专门的告警。所以**排查要看 child 的日志，不是 parent 的**。

注意那个 **`will retry in 60 secs`**：改完配置重启 child 之后，别盯着日志三秒钟就以为没救了。

---

## 五、坑三：每个 child 必须有独立的身份

Netdata 用 **machine GUID** 区分节点，存在
`/var/lib/netdata/registry/netdata.public.unique.id`，首次启动时生成。

- 容器化部署时**每个 child 用独立的 `/var/lib/netdata` volume**。共用的话两个 child
  拿到同一个 GUID，parent 上就只剩一个节点，两台机器的数据混在一起。
- 用镜像/快照批量克隆虚拟机时同理——克隆出来的机器带着同一个 GUID。
  解决办法：克隆后删掉那个文件让它重新生成。
- `hostname` 也要显式设。容器不设的话就是容器 ID，每次重建 UI 里都多出一个新节点。

---

## 六、验证

**child 大约在 parent 就绪后 10~15 秒才接上**，所以「parent 起来了」不等于「集群好了」，
要轮询节点数：

```bash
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

`hops=0` 是 parent 自己，`hops=1` 是直连的 child（多级汇聚时会有 2、3）。
parent 节点的标签里 `_is_parent=true`。

握手成功时 parent 日志里能看到：

```
msg="STREAM RCV 'nd-child1' [from [192.168.117.4]:46920]: connected and ready to receive data, new node NEVER CONNECTED"
```

（`NEVER CONNECTED` 是说这个节点以前没连过，不是错误。）

### 两条可以无视的噪音

- ```
  level=warning msg="STREAM PARENTS 'nd-child1': failed to extract fields from JSON stream info
  response from 'parent:19999': status reported (404) is not OK (200)"
  ```
  child 首次连接前会探测 `/api/v3/stream_info`，parent 还不认识它所以回 404。
  **连接成功的 child 也有这条**，不用管。

- ```
  level=error msg="DISKSPACE: Mount point '/etc/netdata/stream.conf' ... is not a directory."
  ```
  单文件 bind mount 被 diskspace 采集器当成挂载点了。要消掉就改成挂整个目录。

---

## 七、parent 的磁盘怎么估

parent 要存所有 child 的数据，磁盘按

```
child 数 × 每台的指标数 × 保留秒数 × 每点字节数
```

粗算。实测一个空转的 netdata 节点约 **1700 条指标**（`db = ram` 的 child 也一样，
因为指标数跟落不落盘无关）。dbengine 压缩后每点大约 1 字节量级，所以

> 10 台 child × 1700 指标 × 1 天（86400s）≈ 1.5 GB 量级

用 `netdata.conf` 的 `[db] dbengine tier 0 retention size`（默认 1024MiB）设上限，
写满了自动淘汰最老的。**注意不是 v1 的 `dbengine multihost disk space`，那个键在
v2.11 里不存在**（见 [`10-netdata-单机.md`](10-netdata-单机.md) 第三节）。
别指望默认值够用——child 一多就得手动调。

## 八、开销实测

```
nd-parent  CPU=3.06%  MEM=147.3MiB
nd-child1  CPU=6.58%  MEM=121.7MiB
nd-child2  CPU=2.83%  MEM=106.4MiB
```

这里 child 用的还是默认 `db = dbengine`（本地也存一份）。改成 `db = ram` 能再降一截。
