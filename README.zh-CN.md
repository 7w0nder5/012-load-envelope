# Load Envelope · 项目 012

推理压测跑完后，真正要回答的是：**哪些已测试的请求速率，在业务流量构成变化后仍有证据支持达标？** Load Envelope 是一套离线分析工具，不会重新测压。它把失败算进分母，检查每档实际请求速率和重复试验是否充足，再计算请求类别占比区间内的联合 SLO。

```text
python -m examples.demo --output demo-study.json
python -m load_envelope demo-study.json --format markdown
python -m examples.mix_shift
```

离线分析需要 Python 3.10+，无需 API 密钥、GPU 或第三方包。上述两个是合成对照；其中一个把 90% 的整体通过率拆成分层证据后，得到允许配比下的 **84%**。另一个说明，负载组合会改变排队，重加权不能代替重新测压。[本机 GPU 实测](docs/local-measurements.md)和[公开 vLLM 复算](docs/public-replay.md)与合成对照分开放置。

生产接入时，用 [v2 统一输入](README.md#study-json-v1-and-v2)保留计划发起时刻、客户端实际发起时刻、缺失发起及失败请求；独立 run 可用 `load_envelope.assemble` 组装。门禁返回 `0` 通过、`1` 明确不达标、`2` 无效、证据不足或统计上未能决断。默认不接受合成数据或只有计划计数的旧版实测报告。公开工件的适配器只支持已列出的固定版本和摘要，不会把缺字段的数据升级为 v2 证据。

可选统计门禁以完整重复运行为试验单位，要求调用方预先声明独立同分布假设，并为整个网格分配误差预算；它不把同一批的请求当独立样本，也不会推翻已观察到的失败。另有同一计划到达序列下的真实配比复测，用于量化重加权误差。[方法与实验协议](docs/methodology.md) · [文献到代码](docs/literature.md)。这些结果不能外推为生产容量保证。资源和输出质量仍需单独验证。

[上线审查接入指南](docs/rollout-check.md)用两份实测工件演示了怎样区分通过、明确失败和证据不足。
