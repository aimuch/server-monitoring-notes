# 长期存储：VictoriaMetrics（附 Thanos 对比）

单机 Prometheus 撑不住之后该怎么办。

配套可跑编排：[`stacks/victoriametrics/`](../stacks/victoriametrics/)。

---

## 一、先确认你真的撑不住了

别一看到「长期存储」就上。单机 Prometheus 的实际瓶颈按出现顺序是：

1. **内存**——大头是 head 里的活跃 series，粗略 **每条 active series 约 3~4 KB**。
   100 万 series ≈ 3~4 GB，加上查询时的临时开销。
2. **查询慢**——retention 拉到几个月后，跨大时间范围的查询要扫大量 block。
3. **没有横向扩展**——单机就是单机，也没有原生的高可用。
4. **多集群没有全局视图**——每个集群一个 Prometheus，看板得来回切数据源。

先看自己在哪一档：

```bash
curl -s localhost:9090/api/v1/status/tsdb | python3 -c "
import sys,json;d=json.load(sys.stdin)['data']
print('active series:', d['headStats']['numSeries'])
print('基数最高的 label:', [(x['name'],x['value']) for x in d['seriesCountByLabelName'][:5]])"
```

**series 数在几十万以内、只有一个集群、retention 三个月够用 —— 单机 Prometheus 调调参数就行，
不用引入新组件。** 真正把 series 顶上去的通常不是机器多，是
高基数标签（把 request_id、user_id、完整 URL 塞进 label），先去治那个。

---

## 二、VictoriaMetrics 单机版

最省事的接法：Prometheus 继续抓，把数据**复制**一份写给 VM。

```yaml
# prometheus.yml
remote_write:
  - url: http://victoria-metrics:8428/api/v1/write
    queue_config:
      max_samples_per_send: 10000
      capacity: 20000
      max_shards: 10
```

```yaml
# docker-compose.yml
  victoria-metrics:
    image: victoriametrics/victoria-metrics:v1.149.0
    ports: ["8428:8428"]
    command:
      - -storageDataPath=/victoria-metrics-data
      - -retentionPeriod=1y        # 默认才 1 个月，当长期存储必改
      - -dedup.minScrapeInterval=15s
```

几个要点：

- **镜像别选 `-enterprise` 后缀的**，那是商业版。
- `-retentionPeriod` 单位 `d`/`w`/`y`，**默认只有 1 个月**——不改的话「长期存储」白搭。
- `-dedup.minScrapeInterval` 设成和 `scrape_interval` 一样，能吃掉重复写入
  （两台 Prometheus 抓同一批 target 做高可用时用得上）。
- VM 单机版一个二进制搞定，没有 ZooKeeper/etcd 之类的依赖。要横向扩展才需要
  vminsert/vmselect/vmstorage 的集群版。

### Grafana 侧

数据源类型选 **prometheus**（VM 兼容 Prometheus 的查询 API），URL 指向 VM：

```yaml
  - name: VictoriaMetrics
    type: prometheus
    uid: victoriametrics
    url: http://victoria-metrics:8428/prometheus
```

`/prometheus` 前缀和根路径都通，实测两个都能查。

### 另一条路：让 VM 直接抓

不想留 Prometheus 的话，VM 自己就能按 `prometheus.yml` 抓：

```
-promscrape.config=/etc/prometheus/prometheus.yml
```

少一个组件，但也就没有 Prometheus 的告警规则引擎了（要另配 `vmalert`）。
**已有 Prometheus 的话用 remote_write，改动最小。**

---

## 三、实测：查询结果一致

同一条 PromQL 在两边分别跑（数据攒够之后）：

| 查询 | Prometheus | VictoriaMetrics |
|---|---:|---:|
| `count(up)` | 2 | 2 |
| `count({job="node"})` | 1546 | 1546 |
| 内存使用率 | 35.93 | 35.49 |
| CPU 使用率 `rate(...[2m])` | 1.06 | 1.08 |

小数点后的差是采样时刻不同，不是语义差异。

**但刚起来的头一两分钟别下结论**，实测那会儿两边差了 30 倍：

```
  t+  0s  Prometheus=36.76  VM=1.21     ← 数据没攒够的假象
  t+ 60s  Prometheus=1.08   VM=1.15
  t+180s  Prometheus=1.06   VM=1.08     ← 收敛
```

VM 的查询语言 MetricsQL 是 PromQL 的**超集**，PromQL 直接能用，
额外还有 `rollup_rate()`、`share_le_over_time()` 之类的扩展函数。

---

## 四、踩到的：remote_write 有 14 秒的 WAL 重放

Prometheus 启动后不是立刻开始 remote_write，要先重放 WAL：

```
msg="Replaying WAL" component=remote url=http://victoria-metrics:8428/api/v1/write
msg="Done replaying WAL" duration=14.12615535s
```

这期间去查 VM 会发现 series 数对不上（实测 `count(up)`：Prometheus 2、VM 1），
很容易误判成「remote_write 没配对」。**先看这两个指标再下结论**：

```bash
curl -s 'localhost:9090/api/v1/query?query=prometheus_remote_storage_samples_total'         # 6891
curl -s 'localhost:9090/api/v1/query?query=prometheus_remote_storage_samples_failed_total'  # 0
```

`failed_total` 是 0 就说明链路是通的，剩下的是时间问题。

---

## 五、关于「VM 更省磁盘」

社区里常见「VM 比 Prometheus 省 N 倍磁盘」的说法。本仓库跑了 10 分钟量到的是：

```
VM   /victoria-metrics-data/data  848K   （vm_rows storage/small = 44901 行）
Prom /prometheus                  280K   （其中 wal 260K，chunks_head 0）
```

**这组数字不能用来比压缩率**，反而是 VM 看着更大。原因：Prometheus 的 block
要 2 小时才落一次，此刻数据全在 WAL 里、一个 block 都没生成；VM 已经在落盘并建索引了。

要真比，得让两边跑够**至少几个小时**（跨过 Prometheus 的第一次 compaction）再量：

```bash
docker exec victoria-metrics du -sh /victoria-metrics-data/data
docker exec vm-prometheus     du -sh /prometheus
```

方法记在这儿，**结论请在自己的数据上跑**——压缩率和指标的形态（变化剧烈还是平稳）
强相关，别人的倍数不一定是你的。

---

## 六、什么时候该用 Thanos 而不是 VM

| | VictoriaMetrics | Thanos |
|---|---|---|
| 组件数 | 单机版 1 个二进制 | sidecar + query + store + compact + ruler，至少 4 个 |
| 存储 | 本地磁盘（集群版可分片） | **必须有对象存储**（S3/GCS/MinIO） |
| 接入方式 | `remote_write`，或直接替代 Prometheus 抓取 | sidecar 贴在每个 Prometheus 旁边，**不改抓取链路** |
| 多集群全局视图 | 都写进同一个 VM | Query 层做跨集群聚合，是它的强项 |
| 运维复杂度 | 低 | 高 |
| 当前稳定版 | `v1.149.0` | `v0.42.4` |

**选择建议**

- 想省事、单一团队、数据量中等 → **VictoriaMetrics**，单机版就够。
- 已经在用对象存储、多个集群各有 Prometheus、不想动现有抓取链路 → **Thanos**，
  sidecar 模式对现有部署侵入最小。
- 云厂商托管的 Prometheus 服务也是个正经选项，别为了自建而自建。

Thanos 这套本仓库没起 stack（组件多、还得配 MinIO），只做选型对比。
真要上的话它的 `sidecar` 需要和 Prometheus 共享 `--storage.tsdb.path` 目录，
且 Prometheus 必须开 `--storage.tsdb.min-block-duration=2h --storage.tsdb.max-block-duration=2h`
（关掉本地 compaction，交给 thanos-compact 做）。
