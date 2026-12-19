# 从压测工件到上线审查

Load Envelope 适合做离线 CI 门禁。它不会部署服务，也不会替团队决定流量上限。

1. **先固定设计。** 写清模型与运行时版本、调度配置、预热与运行时长、开放环到达顺序、类别占比范围、SLO、必测 RPS 和重复块。在实际部署流量不同的情况下，把关键配比留给独立复测。决定是否使用统计门禁；使用时要解释为何重复块可当作独立同分布的试验，提前用 `load_envelope.plan_reliability` 算预算。
2. **保留失败和未发起请求。** 按 [v2 输入](../README.md#study-json-v1-and-v2) 写出每个已采集块，再用 `load_envelope.assemble --plan` 合并。原始计划和块留在压测系统；报告保留规范化设计和聚合工件 SHA-256。临时重测不要覆盖第一次的结果，也不要把缺少的块记作达标。
3. **把证据不足和实际不达标分开处理。** CI 必须检查进程退出码。返回 `1` 时读限制块和分层结果，查明延迟或输出预算瓶颈；返回 `2` 时先查证据类型、缺块、计划偏差或统计区间，补采后再判断；无门禁的成功分析不是上线许可。

用发行版附带的两份实测工件验证 CI 接线。在第一条命令中，`4000` 是 4 RPS，每个完整块使用 90% 的请求级联合 SLO，额外要求整块运行的达标概率下界至少 90%。它在文档所述且未验证的 IID 假设下返回 `0`。第二条命令返回 `1`：双槽位在 8 RPS 比单槽位更好，但不能据此放行。

```text
python -m load_envelope data/local/fresh-study.json --gate-system fresh-gpu --gate-rate-mrps 4000 --block-reliability-bps 9000 --assume-independent-repeats
python -m load_envelope data/local/slots-study.json --gate-system slot-2 --gate-rate-mrps 8000
```

即使返回 `0`，仍应单独验证线上流量、输出质量、资源余量和故障时的回退。这里的 dispatch 时钟是客户端观测，不替代服务端 trace。参见[本机结果](local-measurements.md)和[方法限制](methodology.md)。

## 样本量并非越大越好

用 `python -m load_envelope.plan_reliability --target-bps 9000 --cells 6 --true-pass-bps 9900 4 53 100` 可以复算一个具体情景：六个计划单元共用 5% 的误差预算，假设某一个单元每次完整运行有 99% 的达标概率。每个单元重复 53 次，需要 53 次全过，综合门禁的单元放行概率为 58.70%。重复 100 次时，可靠性层只需要 98 次通过，单独看它有 92.06% 的放行概率；原有经验门禁仍要求全过，因此综合概率反而只有 36.60%。这些是模型下单个单元的概率，不是整个网格通过的概率，也不是对真实系统通过率的估计。不要为了改善结果在采集后改门禁或追加样本。
