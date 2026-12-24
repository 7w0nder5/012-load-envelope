# Load Envelope · 项目 012

推理压测跑完后，真正要回答的是：**哪些已测试的请求速率，在业务流量构成变化后仍有证据支持达标？** Load Envelope 是一套离线分析工具，不会重新测压。它把失败算进分母，检查每档实际请求速率和重复试验是否充足，再计算请求类别占比区间内的联合 SLO。

[English](README.md)

## 为什么一次通过不能推算容量？

下面两个例子使用不同配置。要找容量边界，先固定系统与流量方案，再逐档检查目标速率及以下的记录。不能把一个系统的通过点和另一个系统的失败点合成容量区间。

[预设方案](data/local/fresh-bound-plan.json) · [通过记录](data/local/fresh-bound-study.json) · [失败记录](data/local/slots-study.json) · [决策测试](tests/test_gate_audit.py)

## 用真实测量复查上线决策

在 CI 中可以把下方命令的 `--format markdown` 换成 `--format decision`。精简 JSON 只列出目标系统从最低档到目标速率的结果，保留输入摘要、判定和阻塞原因。请先看 `gate.status`，低速档缺少证据时，即使目标档通过也不能放行。统计校验依旧用完整实验网格。

需要补测时，逐档查看不完整结果中的 `missing_blocks` 和 `block_gaps`。前者列出缺少的轮次，后者解释已采集的轮次为何无效。一次就能列全目标速率及以下的缺口，`gate.blocker` 仍保留首个阻塞项。

以下两条命令从源码目录运行。第一条核对原始计划和环境文件，4 RPS 通过。第二条返回 `1`：双槽位在 8 RPS 的限制轮次为 `pair-01`，最差配比通过率只有 78%，低于要求的 90%。

```text
python -m load_envelope data/local/fresh-bound-study.json --plan data/local/fresh-bound-plan.json --environment data/local/fresh-bound-environment.json --gate-system fresh-gpu --gate-rate-mrps 4000 --format markdown
python -m load_envelope data/local/slots-study.json --gate-system slot-2 --gate-rate-mrps 8000 --format markdown
```

0.3 版会标出阻止放行的速率、缺失轮次或限制轮次。实测 v2 中完全重复的请求记录会使所有副本失去资格，改 ID 或重排行序也不能增加有效样本。主分析、配对比较和配比检查都可传入单独保管的 `--plan` 与 `--environment`，核验不一致时退出码为 `2`。历史环境文件只绑定环境，不能代替事先固定的计划。

同一到达计划在[新版双槽位复测](docs/local-measurements.md#study-e--paired-replication-with-a-design-bound-protocol)中得到 8/8 达标，与上面的历史实验不同。即使假设各轮独立，按两个配置同时计算的 95% 区间下界也只有 57.82%，不足以确认 90% 的整轮可靠性。两个实验分开保存，不能挑选更好的那批放行。

### 一次复现三种 gate 结果

用已归档的实测数据执行受测试保护的复算：

```sh
python -m examples.decision_walkthrough
```

脚本会三次调用真实 CLI，同时核对决策与进程退出码，生成固定摘要：

```csv
scenario,status,exit_code,blocker_layer,blocker_rate_mrps
observed-pass,pass,0,,
observed-fail,fail,1,observed,8000
reliability-inconclusive,inconclusive,2,reliability,8000
```

这是对仓库内证据的离线重放，不是新的容量测量。集成测试会同时锁定历史通过、实测失败和统计不确定三条路径。

## 导出逐档数据

```sh
python -m load_envelope data/local/slots-study.json --gate-system slot-2 --gate-rate-mrps 8000 --format csv
```

把标准输出保存为 CSV 后按系统和速率筛选。示例返回 `1`。`slot-2` 在 8,000 mRPS 的最不利达标率为 7,800 bps（78%），低于 9,000 bps（90%）目标。每个系统的每档计划速率都占一行，只有本次请求的目标行填写 `gate_status`。`blocker_rate_mrps` 可指出先阻止放行的低速档。未启用可靠性分析或证据不足时区间留空，不能按零处理。

## 合成对照

```text
python -m examples.demo --output demo-study.json
python -m load_envelope demo-study.json --format markdown
python -m examples.mix_shift
```

离线分析需要 Python 3.10+，无需 API 密钥、GPU 或第三方包。上述两个是合成对照；其中一个把 90% 的整体通过率拆成分层证据后，得到允许配比下的 **84%**。另一个说明，负载组合会改变排队，重加权不能代替重新测压。[本机 GPU 实测](docs/local-measurements.md)和[公开 vLLM 复算](docs/public-replay.md)与合成对照分开放置。

生产接入时，用 [v2 统一输入](README.md#study-json-v1-and-v2)保留计划发起时刻、客户端实际发起时刻、缺失发起及失败请求；独立 run 可用 `load_envelope.assemble` 组装。门禁返回 `0` 通过、`1` 明确不达标、`2` 无效、证据不足或统计上未能决断。默认不接受合成数据或只有计划计数的旧版实测报告。公开工件的适配器只支持已列出的固定版本和摘要，不会把缺字段的数据升级为 v2 证据。

可选统计门禁以完整重复运行为试验单位，要求调用方预先声明独立同分布假设，并为整个网格分配误差预算；它不把同一批的请求当独立样本，也不会推翻已观察到的失败。另有同一计划到达序列下的真实配比复测，用于量化重加权误差。[方法与实验协议](docs/methodology.md) · [文献到代码](docs/literature.md)。这些结果不能外推为生产容量保证。资源和输出质量仍需单独验证。

[上线审查接入指南](docs/rollout-check.md)用两份实测工件演示了怎样区分通过、明确失败和证据不足。


---

[全部项目](https://github.com/7w0nder5)　·　[持续集成](https://github.com/7w0nder5/012-load-envelope/actions)
