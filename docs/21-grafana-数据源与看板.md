# Grafana：数据源与看板

Prometheus 自带的界面只够临时查一下，长期要看的图都在 Grafana。

配套可跑编排：[`stacks/prom-grafana/`](../stacks/prom-grafana/)。

---

## 一、数据源用 provisioning，别在 UI 里点

UI 里点出来的数据源存在 Grafana 的 sqlite 里，容器一重建就没了；而且**每次新建
uid 都是随机的**，看板 JSON 里引用的是 uid，换环境重新配一遍就全指向空数据源。

正确做法是声明式配置，放 `/etc/grafana/provisioning/datasources/*.yml`：

```yaml
apiVersion: 1

datasources:
  - name: Prometheus
    type: prometheus
    access: proxy
    uid: prometheus          # ← 关键：写死 uid
    url: http://prometheus:9090
    isDefault: true
    jsonData:
      timeInterval: 15s      # 和 prometheus.yml 的 scrape_interval 保持一致
```

三个容易漏的点：

- **`uid` 一定要写死。** 不写的话 Grafana 自动生成随机 uid，看板一换环境就瞎。
- **`access: proxy`** 表示由 Grafana 后端去请求 Prometheus，所以 `url` 填的是
  **Grafana 容器视角**的地址（compose 里就是服务名 `prometheus`），不是浏览器视角。
  填成 `localhost:9090` 是最常见的错。
- **`timeInterval` 要等于抓取间隔。** 它是 `$__rate_interval` 的计算基准，
  设错会让 `rate()` 在缩放时间范围时出现锯齿或者空洞。

挂进去：

```yaml
volumes:
  - ./grafana/provisioning:/etc/grafana/provisioning:ro
```

Grafana **只在启动时**读 provisioning 目录，改完要重启容器。

---

## 二、密码

```yaml
environment:
  GF_SECURITY_ADMIN_USER: admin
  GF_SECURITY_ADMIN_PASSWORD: admin
  # 关掉「首次登录强制改密码」，否则脚本/API 调用要先过一遍改密流程
  GF_SECURITY_DISABLE_INITIAL_ADMIN_PASSWORD_CHANGE: "true"
```

任何 `grafana.ini` 里的配置都能用环境变量覆盖，规则是
`GF_<SECTION>_<KEY>` 全大写、点和横线换成下划线。

生产环境别把密码写在 compose 里，用 `.env`（已在 `.gitignore` 里）或 secret。

想做只读大屏可以开匿名访问：

```yaml
  GF_AUTH_ANONYMOUS_ENABLED: "true"
  GF_AUTH_ANONYMOUS_ORG_ROLE: Viewer
```

---

## 三、导入看板 1860 —— 以及为什么导入完常常没数据

**Node Exporter Full**（ID `1860`）是机器监控事实上的标准看板，
实测当前是 revision 45（2026-04-11 更新，1.4 亿次下载）。

导入路径：Grafana → Dashboards → New → Import → 填 `1860` → Load。

### 坑：这个看板不会问你要数据源

老版本的社区看板导出时带 `__inputs` 字段，Grafana 导入时会弹一个「选数据源」的下拉。
**1860 的当前版本没有 `__inputs`**，实测：

```bash
curl -s https://grafana.com/api/dashboards/1860/revisions/45/download \
  | python3 -c "import sys,json;print(json.load(sys.stdin).get('__inputs'))"
# []
```

它改用看板内部的**数据源变量** `ds_prometheus`，而导入后存下来的 `current` 是空的：

```bash
curl -su admin:admin localhost:3000/api/dashboards/uid/rYdddlPWk | python3 -c "
import sys,json
for v in json.load(sys.stdin)['dashboard']['templating']['list']:
    if v.get('type')=='datasource': print(v.get('current'))"
# {}
```

**所以导入完要在看板顶部的 Datasource 下拉里手动选一次 Prometheus，然后保存看板。**
只有一个 Prometheus 数据源时页面打开通常会自动落到它上面看着像正常的，
但存的 JSON 里仍然是空的，换个环境重新打开又是一片 No data。

### 为什么本仓库不 provisioning 看板

技术上可以把看板 JSON 放进 `provisioning/dashboards/`，但：

- 看板 JSON 得联网从 grafana.com 拉，塞进仓库就是一份很快过期的快照
  （1860 已经改了 45 版）；
- 社区看板动辄几千行，进 git 之后每次更新都是巨大的 diff。

折中方案就是本仓库的做法：**只 provisioning 数据源并写死 `uid: prometheus`**，
看板从 UI 导入。数据源 uid 稳定，导进来的看板就都能稳定指到它。

自己画的看板另说——那种应该导出 JSON 进仓库版本管理。

---

## 四、验证

```bash
curl -s localhost:3000/api/health
# {"database":"ok","version":"13.1.3","commit":"45a27d64b64a82d666b06aa5c5bb3521587edb0d"}

# provisioning 的数据源进去了没
curl -su admin:admin localhost:3000/api/datasources | python3 -c "
import sys,json
for d in json.load(sys.stdin):
    print(d['name'], d['uid'], d['url'], d['isDefault'])"
# Prometheus prometheus http://prometheus:9090 True

# 数据源真的查得通（这个端点比上面那个有用得多）
curl -su admin:admin localhost:3000/api/datasources/uid/prometheus/health
# {"details":{...},"message":"Successfully queried the Prometheus API.","status":"OK"}
```

最后一条是关键：`/api/datasources` 只能证明**配置**进去了，
`/health` 才能证明 Grafana **连得上** Prometheus。`access: proxy` 的 url 写错时，
前者照样返回正常，后者才会报错。
