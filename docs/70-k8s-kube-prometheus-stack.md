# k8s：kube-prometheus-stack

k8s 上没人手写 `prometheus.yml` —— 一个 helm chart 把 Operator、Prometheus、
Alertmanager、Grafana、kube-state-metrics、node-exporter 和几百条告警规则一次装齐。

配套：[`k8s/values.yaml`](../k8s/values.yaml) + [`k8s/README.md`](../k8s/README.md)。

---

## 一、它到底装了什么

| 组件 | 干什么 |
|---|---|
| **prometheus-operator** | 把 CRD（ServiceMonitor 等）翻译成 Prometheus 配置，热更新 |
| Prometheus | 本体，配置由 Operator 生成，**不要手改** |
| Alertmanager | 见 [`30-告警-alertmanager.md`](30-告警-alertmanager.md) |
| Grafana | 预置 **25 个** 看板（实测 ConfigMap 数量） |
| **kube-state-metrics** | k8s 对象状态：Pod 几个、Deployment 副本对不对、PVC 绑没绑 |
| node-exporter（DaemonSet） | 每个节点的机器指标，和 [`20`](20-prometheus-node-exporter.md) 里那个是同一个 |
| 219 条告警规则 | 30 个规则组，覆盖节点、Pod、apiserver、etcd、Prometheus 自身 |

装完的 CRD（实测 10 个）：

```
alertmanagerconfigs / alertmanagers / podmonitors / probes / prometheusagents
prometheuses / prometheusrules / scrapeconfigs / servicemonitors / thanosrulers
```

**核心心智模型**：你不再写抓取配置，而是**创建 CRD 对象**，Operator 负责把它们
渲染成 Prometheus 配置并 reload。

- `ServiceMonitor` —— 按 Service 抓（最常用）
- `PodMonitor` —— 直接按 Pod 抓（没有 Service 时）
- `PrometheusRule` —— 告警/录制规则
- `Probe` —— 黑盒拨测，配合 [`50`](50-拨测-blackbox-exporter.md) 的 blackbox_exporter
- `ScrapeConfig` —— 抓集群外的东西（老式静态目标）

---

## 二、安装

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update

helm install monitoring prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace \
  --version 88.3.0 \
  -f k8s/values.yaml --timeout 8m
```

**`--version` 一定要钉死。** 这个 chart 迭代非常快（实测当天最新是 88.3.0，
往前翻几页还有 88.2.0、88.1.6…），不钉版本的话下次 `helm install` 装的就是另一套东西。

先看有哪些能改：

```bash
helm show values prometheus-community/kube-prometheus-stack > /tmp/all-values.yaml
```

几千行，但只有下面这些是必须动的。

### values 里真正重要的几项

```yaml
prometheus:
  prometheusSpec:
    retention: 2d
    # ⚠️ 本 chart 第一大坑，见第四节
    serviceMonitorSelectorNilUsesHelmValues: false
    podMonitorSelectorNilUsesHelmValues: false
    ruleSelectorNilUsesHelmValues: false
    # 本地用 emptyDir，Pod 一删数据就没。生产必须挂 PVC
    storageSpec: {}

# 托管集群（EKS/GKE/ACK）上控制面组件不归你管，指标端口也不对外，
# 开着只会得到一堆永远 down 的 target
kubeControllerManager: {enabled: false}
kubeScheduler:         {enabled: false}
kubeEtcd:              {enabled: false}
kubeProxy:             {enabled: false}
```

最后那四个开关是**装完一看一堆红色 target** 的标准原因。OrbStack 这种本地单节点集群
同理：etcd / scheduler / controller-manager 的指标端口默认只监听 `127.0.0.1`。

生产集群的持久化要写成：

```yaml
    storageSpec:
      volumeClaimTemplate:
        spec:
          storageClassName: gp3
          accessModes: ["ReadWriteOnce"]
          resources: {requests: {storage: 100Gi}}
```

---

## 三、验证

```bash
kubectl -n monitoring get pods
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 19090:9090
```

```bash
curl -s localhost:19090/api/v1/targets | python3 -c "
import sys,json
from collections import Counter
ts=json.load(sys.stdin)['data']['activeTargets']
for (j,h),n in sorted(Counter((t['labels']['job'],t['health']) for t in ts).items()):
    print(f'  {j:40} {h:8} x{n}')"
```

实测 16 个 target 全 up：

```
  apiserver                                up       x1
  coredns                                  up       x1
  kube-state-metrics                       up       x1
  kubelet                                  up       x6
  monitoring-grafana                       up       x1
  monitoring-kube-prometheus-alertmanager  up       x2
  monitoring-kube-prometheus-operator      up       x1
  monitoring-kube-prometheus-prometheus    up       x2
  node-exporter                            up       x1
```

kubelet 为什么是 6 个：3 个 metrics 路径（`/metrics`、`/metrics/cadvisor`、`/metrics/probes`）
× IPv4 / IPv6 两个地址族。

> **`Watchdog` 这条告警一直在 firing 是正常的。** 它是 dead man's switch——
> 一条永远触发的告警，用来验证「告警通路本身还活着」。
> 正确用法是在外部系统里监控「**收不到** Watchdog 就报警」。

---

## 四、坑一：ServiceMonitor 不打 `release` 标签就是采不到

**这是这个 chart 最常见的问题**，表现是「YAML 写了、apply 了、Prometheus 里啥也没有」。

chart 默认让 Prometheus 只认带 `release=<helm release 名>` 标签的 ServiceMonitor。
实测（先把 selector 改回默认）：

```bash
kubectl -n monitoring patch prometheus monitoring-kube-prometheus-prometheus --type=merge \
  -p '{"spec":{"serviceMonitorSelector":{"matchLabels":{"release":"monitoring"}}}}'
#   → demo-app 的 target 消失

kubectl -n default label servicemonitor demo-app release=monitoring --overwrite
#   → target 回来了，health=up
```

两条路：

1. **老实打标签**（推荐，生产用）：

   ```yaml
   apiVersion: monitoring.coreos.com/v1
   kind: ServiceMonitor
   metadata:
     name: my-app
     labels:
       release: monitoring        # ← 就是这一行
   spec:
     selector:
       matchLabels: {app: my-app}
     endpoints:
       - port: metrics            # ← 必须是 Service 里**端口的名字**，不是端口号
         interval: 15s
   ```

2. **关掉筛选**（本地图省事）：values 里三个 `*SelectorNilUsesHelmValues: false`，
   Prometheus CR 上的 selector 就变成 `{}`，等于全都要。

排查顺序：

```bash
# 1. Operator 认不认这个 ServiceMonitor
kubectl -n monitoring logs deploy/monitoring-kube-prometheus-operator | tail -30
# 2. CR 上的 selector 到底是什么
kubectl -n monitoring get prometheus monitoring-kube-prometheus-prometheus \
  -o jsonpath='{.spec.serviceMonitorSelector}'
# 3. 生成出来的配置里有没有它
kubectl -n monitoring get secret prometheus-monitoring-kube-prometheus-prometheus \
  -o jsonpath='{.data.prometheus\.yaml\.gz}' | base64 -d | gunzip | grep -A5 my-app
```

第 3 条最直接：Operator 生成的配置是存在 Secret 里的一个 gzip，
里面没有就说明 Operator 压根没选中它。

另一个常见错：`endpoints[].port` 写成了数字。**它要的是 Service 里 `ports[].name`**，
Service 端口没起名字就先去补上。

---

## 五、坑二：target `up` ≠ 有数据（OrbStack 上没有容器指标）

实测在 OrbStack 上，`/metrics/cadvisor` 这个 target 健康得很，但里面
**一条 `container_*` 指标都没有**：

```bash
kubectl get --raw "/api/v1/nodes/orbstack/proxy/metrics/cadvisor" | grep -c .
# 25            ← 只有 machine_cpu_cores 之类
kubectl get --raw "/api/v1/nodes/orbstack/proxy/metrics" | grep -c .
# 32775         ← 普通 /metrics 完全正常
```

```
count(container_memory_working_set_bytes)  →  NO DATA
count(kube_pod_info)                       →  8
count(count by (instance) (node_cpu_seconds_total))  →  1
```

后果：Grafana 里所有「Pod / 容器 CPU、内存」的看板都是空的，节点级和
kube-state-metrics 的看板正常。**这是 OrbStack 的 kubelet 实现问题，真集群上不会有。**

这条和本仓库反复出现的那个主题是一回事：
[Prometheus 的 `health=up` 只代表抓取成功](20-prometheus-node-exporter.md)、
[blackbox 的 target up 不代表探测成功](50-拨测-blackbox-exporter.md)——
**永远要再查一条实际指标才算验证完。**

---

## 六、接自己的应用

```yaml
apiVersion: v1
kind: Service
metadata:
  name: my-app
  labels: {app: my-app}
spec:
  selector: {app: my-app}
  ports:
    - name: metrics        # ← 一定要起名字
      port: 8080
---
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: my-app
  labels: {release: monitoring}
spec:
  selector:
    matchLabels: {app: my-app}
  # 跨 namespace 抓的话加这个
  namespaceSelector:
    matchNames: [default]
  endpoints:
    - port: metrics
      path: /metrics
      interval: 15s
```

告警规则同样是 CRD，语法和 [`30`](30-告警-alertmanager.md) 里的一模一样：

```yaml
apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: my-app-rules
  labels: {release: monitoring}
spec:
  groups:
    - name: my-app
      rules:
        - alert: MyAppDown
          expr: up{job="my-app"} == 0
          for: 2m
          labels: {severity: critical}
```

---

## 七、开销

pod 实际内存（读 cgroup，OrbStack 上没装 metrics-server 所以 `kubectl top` 用不了）：

```
monitoring-grafana                 384 MiB
monitoring-kube-prometheus-operator 78 MiB
alertmanager-...-0                  48 MiB
```

整套在小集群上大约要 **1~1.5 GB**。节点少（<5）、Pod 少的场景，
用 [`stacks/prom-grafana/`](../stacks/prom-grafana/) 那种 compose 部署 + 手写抓取配置反而更轻。
**kube-prometheus-stack 的价值在于 CRD 化的自助接入**——
应用团队自己提交 ServiceMonitor 就能接监控，不用找人改中心配置。

---

## 八、清理

```bash
helm uninstall monitoring -n monitoring
kubectl delete ns monitoring
# CRD 是 helm 删不掉的，得手动
kubectl get crd | grep monitoring.coreos.com | awk '{print $1}' | xargs kubectl delete crd
```

OrbStack 的 k8s 不用了就关掉，省几百 MB：

```bash
orb config set k8s.enable false && orb stop && orb start
```

> `orb restart` 是给 machine 用的，**改引擎配置必须 `orb stop` + `orb start`**，
> 直接 `orb restart` 会打印 usage 然后什么也不做。
