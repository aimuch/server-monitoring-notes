# Netdata 单机

装完就有几百张 1 秒粒度的图，是所有监控方案里「装完到能看」最短的一个。

配套可跑编排：[`stacks/netdata-standalone/`](../stacks/netdata-standalone/)。

---

## 一、裸机安装（Linux 服务器）

> 下面这节在 macOS 上没法实测，命令按官方 kickstart 的实际参数写
> （参数表是从 `https://get.netdata.cloud/kickstart.sh` 脚本本身抓的，2026-08-13 核对）。

```bash
# 稳定版，非交互
wget -O /tmp/netdata-kickstart.sh https://get.netdata.cloud/kickstart.sh
sh /tmp/netdata-kickstart.sh --stable-channel --non-interactive --disable-telemetry
```

**不要写死版本号。** `kickstart.sh` 这个 URL 本身是稳定的，版本由 `--stable-channel`
（稳定版）/ `--nightly-channel`（每夜构建）决定。真要钉死某个版本用
`--install-version 2.11.0`。

常用参数：

| 参数 | 干什么 |
|---|---|
| `--stable-channel` | 装稳定版（默认是 nightly，生产环境务必加） |
| `--non-interactive` | 不问问题，脚本里用 |
| `--dont-start-it` | 装完不启动，留时间先改配置 |
| `--disable-telemetry` | 关匿名统计上报 |
| `--native-only` | 只用发行版包（deb/rpm），不回退到源码编译 |
| `--uninstall` | 卸载 |
| `--dry-run` | 只打印会做什么，不执行 |

装完的目录布局：

| 路径 | 内容 |
|---|---|
| `/etc/netdata/` | 用户配置。`netdata.conf`、`stream.conf`、`go.d/*.conf` |
| `/usr/lib/netdata/conf.d/` | **stock 配置**（官方默认值）。别改这里，改了升级会覆盖 |
| `/var/lib/netdata/` | dbengine 数据 + registry（machine GUID 在这） |
| `/var/cache/netdata/` | 运行时缓存 |
| `/usr/libexec/netdata/plugins.d/` | 各个采集插件 |

改配置的正确姿势是 `edit-config`，它会从 stock 复制一份到 `/etc/netdata` 再打开：

```bash
cd /etc/netdata && ./edit-config netdata.conf
systemctl restart netdata
systemctl status netdata
```

卸载：

```bash
sh /tmp/netdata-kickstart.sh --uninstall
```

---

## 二、Docker 方式

编排文件见 [`stacks/netdata-standalone/docker-compose.yml`](../stacks/netdata-standalone/docker-compose.yml)。
下面逐项解释里面那堆看着莫名其妙的挂载和权限——**删掉哪个会丢什么，都是实测的**。

### 权限

```yaml
pid: host
cap_add: [SYS_PTRACE, SYS_ADMIN, DAC_READ_SEARCH]
security_opt: [apparmor:unconfined]
```

- `pid: host` —— 让容器看到宿主的完整进程树。没有它，`apps.plugin` 按应用分组的
  CPU/内存图里只有 netdata 自己。
- `SYS_PTRACE` —— `apps.plugin` 读 `/proc/<pid>/io` 之类需要。
- `SYS_ADMIN` —— ebpf / cgroup 采集需要。
- `DAC_READ_SEARCH` —— **官方 compose 示例里常漏掉这个。** 不加的话日志里会一直刷：

  ```
  comm=apps.plugin  level=error  msg="apps.plugin should run with CAP_DAC_READ_SEARCH."
  comm=debugfs.plugin  level=error  msg="debugfs.plugin should run with CAP_DAC_READ_SEARCH."
  ```

  加上之后实测这两条归零。

### 挂载

| 挂载 | 没有它会怎样 |
|---|---|
| `/proc:/host/proc:ro`、`/sys:/host/sys:ro` | CPU/内存/磁盘/网络**全部指标的来源**，没有就基本啥也采不到 |
| `/etc/os-release:/host/etc/os-release:ro` | UI 上「操作系统」显示 `unknown` 而不是宿主发行版 |
| `/etc/passwd`、`/etc/group`（都 `:ro`） | 按用户分组的图里只有 UID 数字，没有用户名 |
| `/etc/localtime:/etc/localtime:ro` | 图表时间轴跟宿主时区对不上 |
| `/var/log:/host/var/log:ro` | 采不到 systemd journal / syslog |
| `/var/run/docker.sock:ro` | 看不到容器列表和每容器的资源占用 |
| `netdataconfig` / `netdatalib` / `netdatacache` 三个 volume | 容器一重建，历史数据和 machine GUID 全丢，UI 里变成一个新节点 |

### 坑：在 macOS 上跑，你监控的不是 mac

macOS 没有 `/proc`、`/sys`。用 OrbStack / Docker Desktop 时这些路径挂进来的是
**它底下那台 Linux 虚拟机**的，实测：

```bash
docker exec netdata cat /host/etc/os-release
# PRETTY_NAME="OrbStack"
```

因为这个文件只有 `PRETTY_NAME` 一行、没有 `ID` / `VERSION_ID`，netdata 报的 `os_name`
就是 `unknown`。**mac 上验证编排和 Netdata 行为可以，看真实机器指标必须部署到 Linux。**

### 坑：挂了 docker.sock 之后日志会刷一堆采集失败

go.d 的服务发现会自动扫宿主上其它容器里的服务并尝试采集，没配账号密码就报错：

```
level=error msg="check failed: NOAUTH Authentication required." plugin=go.d collector=redis job=docker_docker-redis-1 config_source=discovered/sd:docker
level=error msg="check failed: ... password authentication failed for user \"netdata\"" plugin=go.d collector=postgres ...
```

不影响系统指标。两种处理：给这些服务建只读采集账号，或者关掉对应 collector——
在 `/etc/netdata/go.d.conf` 里把不要的模块设成 `no`。

---

## 三、常改的配置

### 先记住这条：**唯一可信的键名来源是 `curl -s localhost:19999/netdata.conf`**

Netdata 把**当前生效的完整配置**连同所有默认值一起从这个端点吐出来，注释掉的行就是默认值：

```bash
curl -s localhost:19999/netdata.conf | sed -n '/^\[db\]/,/^\[/p'
```

**在这份输出里搜不到的键名就是不存在的键名**，写进配置文件不会报错，只是被忽略。
v2.x 大改过配置结构，网上 v1 时代的教程（包括本文最初写的版本）踩的就是这个。

### `netdata.conf` 里最常动的几处

```ini
[db]
    # dbengine 存磁盘（默认）；ram 只在内存里，child 节点常用
    db = dbengine
    # 分层保留：tier 0 是原始 1 秒数据，tier 1/2 是降采样后的长周期数据
    # 时间和容量哪个先到算哪个
    dbengine tier 0 retention time = 14d
    dbengine tier 0 retention size = 1024MiB
    dbengine tier 1 retention time = 3mo
    dbengine tier 2 retention time = 2y

[web]
    # 默认 bind to = *（0.0.0.0），公网机器务必收窄
    bind to = 127.0.0.1:19999

[plugins]
    # 关掉用不上的采集器降开销
    perf = no
    ioping = no
    network-viewer = no
```

改完 `systemctl restart netdata`（容器则 `docker compose restart`）。

### 坑：v1 的保留时长键名在 v2.11 里根本不存在

| v1 写法 | v2.11 |
|---|---|
| `[global] memory mode = dbengine` | `[db] db = dbengine` |
| `[db] retention = 86400` | **没这个键**，改用 `dbengine tier N retention time` |
| `[db] dbengine multihost disk space = 4096` | **没这个键**，改用 `dbengine tier N retention size` |
| `[plugins] ebpf = no` | OCI 镜像里**没有 ebpf 插件**，`/netdata.conf` 的 `[plugins]` 段里查得到的才是真的 |

`[db]` 段实际支持的保留相关键（从 `/netdata.conf` 默认值抓的）：

```
storage tiers = 3
dbengine tier 0 retention size = 1024MiB      dbengine tier 0 retention time = 14d
dbengine tier 1 retention size = 1024MiB      dbengine tier 1 retention time = 3mo
dbengine tier 2 retention size = 1024MiB      dbengine tier 2 retention time = 2y
```

### 坑：`#| >>> [段].键 <<<` 不是报错

`/netdata.conf` 的输出里，你自己设过的键上面会多一行：

```
	#| >>> [web].bind to <<<
	bind to = 127.0.0.1:19999
```

看着像「这个键有问题」，其实只是标记「这行来自你的配置文件而非默认值」。
**它和键名对不对无关** —— 实测拿一个胡编的 `totally bogus key` 和真键
`[web] bind to` 去试，两个都带这个标记，但 `bind to` 是真生效的：

```bash
# 设成 127.0.0.1 之后
docker exec netdata ss -ltnp | grep 19999
# LISTEN 0 4096 127.0.0.1:19999 ...   ← 只听回环了
curl -o /dev/null -w '%{http_code}\n' localhost:19999/api/v1/info   # 宿主：000，连不上
```

所以**判断键名有没有效，看它在不在默认值列表里，不看这个标记。**

---

## 四、验证：别用 charts-count

**这是个真坑。** v2.11 上 `/api/v1/info` 返回的 `charts-count` 和 `metrics-count`
**恒为 0**，哪怕指标正在正常采集：

```bash
curl -s localhost:19999/api/v1/info | python3 -c "import sys,json;d=json.load(sys.stdin);print(d['charts-count'], d['metrics-count'])"
# 0 0

# 但同一时刻实际有 2518 条指标
curl -s 'localhost:19999/api/v1/allmetrics?format=prometheus' | grep -vc '^#'
# 2518
```

判断「活没活」用这两个之一：

```bash
# 指标行数
curl -s 'localhost:19999/api/v1/allmetrics?format=prometheus' | grep -vc '^#'

# v2 的节点 API
curl -s localhost:19999/api/v2/nodes | python3 -c "
import sys,json
for n in json.load(sys.stdin)['nodes']:
    print(n['nm'], n['v'], n['labels'].get('_install_type'))"
# netdata-standalone v2.11.0 oci
```

等就绪用 `curl --retry`，别 `sleep`：

```bash
curl -sf --retry 40 --retry-delay 2 --retry-all-errors localhost:19999/api/v1/info >/dev/null && echo ok
```
