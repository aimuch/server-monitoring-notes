# k8s

kube-prometheus-stack 的 helm values 覆盖。**不是 compose stack**，所以放在 `stacks/` 外面。
对应文档 [`docs/70-k8s-kube-prometheus-stack.md`](../docs/70-k8s-kube-prometheus-stack.md)。

## 前置

```bash
brew install helm                    # 实测 v4.2.3
orb config set k8s.enable true       # OrbStack 内置 k8s
orb stop && orb start                # 必须重启引擎才生效（orb restart 是给 machine 用的）
kubectl get nodes
# NAME       STATUS   ROLES           AGE   VERSION
# orbstack   Ready    control-plane   4s    v1.35.6+orb1
```

## 安装

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update

helm install monitoring prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace \
  --version 88.3.0 \
  -f values.yaml --timeout 8m
```

实测 chart `88.3.0` / appVersion `v0.93.0`（2026-08-13）。

```bash
kubectl -n monitoring get pods
```

```
alertmanager-monitoring-kube-prometheus-alertmanager-0   2/2   Running
monitoring-grafana-67446589cd-8gvfq                      3/3   Running
monitoring-kube-prometheus-operator-54754cf8cc-ntr8q     1/1   Running
monitoring-kube-state-metrics-8f6b66b6-gzmkg             1/1   Running
monitoring-prometheus-node-exporter-jk6xk                1/1   Running
prometheus-monitoring-kube-prometheus-prometheus-0       2/2   Running
```

## 访问

```bash
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 19090:9090
kubectl -n monitoring port-forward svc/monitoring-grafana 13000:80
# Grafana: admin / admin（values.yaml 里设的）
```

## 验证

```bash
curl -sf --retry 40 --retry-delay 2 --retry-all-errors localhost:19090/-/ready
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

> kubelet 是 6 个：3 个 metrics 路径（`/metrics`、`/metrics/cadvisor`、`/metrics/probes`）
> × IPv4/IPv6 两个地址族。

数据抽查：

| 查询 | 实测 |
|---|---|
| `count(kube_pod_info)` | 8 |
| `count(count by (instance) (node_cpu_seconds_total))` | 1 |
| `sum(rate(apiserver_request_total[5m]))` | 0.46 |
| `100 - avg(rate(node_cpu_seconds_total{mode="idle"}[5m]))*100` | 82.18 |
| **`count(container_memory_working_set_bytes)`** | **NO DATA** ← 见下 |

## 两个必须知道的坑

### 1. OrbStack 上没有容器级指标

`/metrics/cadvisor` 这个 target 是 `up` 的，但里面**一条 `container_*` 都没有**：

```bash
kubectl get --raw "/api/v1/nodes/orbstack/proxy/metrics/cadvisor" | grep -c .
# 25          ← 只有 machine_cpu_cores 这类，没有任何 container_*
kubectl get --raw "/api/v1/nodes/orbstack/proxy/metrics" | grep -c .
# 32775       ← 普通 /metrics 是正常的
```

后果：Grafana 里所有「Pod / 容器 CPU、内存」的看板全是空的。节点级、
apiserver、kube-state-metrics 的看板都正常。真集群上不会有这个问题。

### 2. ServiceMonitor 不打 `release` 标签就采不到

chart 默认只认带 `release=<helm release 名>` 标签的 ServiceMonitor。实测：

```bash
# selector 设成 chart 默认
kubectl -n monitoring patch prometheus monitoring-kube-prometheus-prometheus --type=merge \
  -p '{"spec":{"serviceMonitorSelector":{"matchLabels":{"release":"monitoring"}}}}'
#   → demo-app 的 target 消失

kubectl -n default label servicemonitor demo-app release=monitoring --overwrite
#   → target 回来了，health=up
```

本仓库的 `values.yaml` 里把 `serviceMonitorSelectorNilUsesHelmValues` 设成了 `false`
（selector 变成 `{}` = 全都要），本地图省事。生产集群建议保持默认并老实打标签。

## 清理

```bash
helm uninstall monitoring -n monitoring
kubectl delete ns monitoring
# CRD 不会被 helm 删掉，要手动清
kubectl get crd | grep monitoring.coreos.com | awk '{print $1}' | xargs kubectl delete crd

# 不再用 k8s 就关掉，省内存
orb config set k8s.enable false && orb stop && orb start
```
