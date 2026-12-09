# 2026-12-10 批量新鲜度复核候选

当前候选状态见文末「第二轮复核结果」。前面的记录保留为第一轮审计基线。

审阅范围为预计于 2026-12-14 09:17 UTC 检查时超期的 41 条模型，优先核实香港时间 12-10 当天触线的 33 条。

基线为 Dataset `defe735ba0295cae6b39ce3e68d671897667420e`，分支 `codex/freshness-20261210`。已审阅 41 条，其中 29 条完整确认、12 条保留原时间。

## 候选改动

- canonical 仅更新 29 条模型的 accessed_at / last_verified_at，以及其中 40 条已核实 price_records 的 checked_at / verified_at。
- 价格数值、单位、模式、档位、访问条件、上下文、别名、生命周期、备注及事件内容均与基线相同。
- 验证日期采用官方页面实际抓取的 UTC 时间。报告按香港日期命名，捕获文件名可能属于前一 UTC 日期。
- 12 条暂缓记录及范围外 169 条记录与基线完整相同。

## 本地验证

- LOCAL VERIFIED：canonical 格式、schema 文件、模型校验、价格事件校验通过。
- 8 项针对性测试通过，分别验证新鲜度豁免和证据采集工具。
- 补丁断言通过：仅 29 条模型及所列验证时间字段变化。
- CI VERIFIED / PRODUCTION VERIFIED 待执行。候选处于未提交状态。
- 按候选计算，下次检查仍会有 12 条未豁免记录超期，名单如下。

## 暂缓项目

| 模型 | 原因 |
| --- | --- |
| `aws/bedrock-claude-fable-5-2` | 现有说明把 10% 加价归为无跨区 Profile 的 In-Region，官方列 US Geo/Global，In-Region 不可用。Global 价格匹配。 |
| `aws/bedrock-claude-mythos-5-2` | In-Region 描述与官方 US Geo/Global 不一致，官方还有 Preview/Beta 访问范围，canonical 标 stable。Global 价格匹配。 |
| `google-cloud/vertex-claude-fable-5-2` | 现有区域端点已收录，data_residencies 仅列 global，官方支持 US/EU 多区域驻留。基础价和 10% 调整匹配。 |
| `minimax/minimax-m3` | 四档费率一致。缓存命中是否计入 512K 档位、跨档后是否对整请求使用高档价，尚无明确的模型级依据。 |
| `mistral-ai/codestral-2508` | 官方于 2026-11-30 弃用，计划 2026-12-31 退役，canonical 仍为 active/stable。 |
| `mistral-ai/ministral-14b-2512` | 官方载荷 contextWindow=256000，canonical 为 262144。价格匹配。 |
| `mistral-ai/ministral-3b-2512` | 官方载荷 contextWindow=256000，canonical 为 262144。价格匹配。 |
| `mistral-ai/ministral-8b-2512` | 官方载荷 contextWindow=256000，canonical 为 262144。价格匹配。 |
| `mistral-ai/mistral-medium-3-5` | 官方载荷 contextWindow=256000，canonical 为 262144。价格匹配。 |
| `mistral-ai/mistral-small-2603` | 官方载荷 contextWindow=256000，canonical 为 262144。价格匹配。 |
| `mistral-ai/voxtral-mini-tts-3-0` | REST 每百万字符 13 美元及 Preview 均匹配，现有 billing_note 把实时模式归给另一个 ID，官方现在用同一 ID 支持 REST/WebSocket。 |
| `openai/gpt-5.1` | 官方当前推荐 gpt-6.2-sol，canonical 仍是 gpt-6-sol。 |

## 全量审阅与证据

逐记录断言和来源原文位于 `.release-logs/freshness-20261210/`，合并结果为 `combined-verdict.json`。

| 模型 | 结果 | 已核实现价记录/组件 ID 数 | 本次应用 UTC 时间 | 证据 |
| --- | --- | ---: | --- | --- |
| `amazon-nova/nova-2-5-sonic` | confirmed | 1 | 2026-12-09T18:23:07Z | [证据1](price-evidence/amazon-nova/nova-2-5-sonic/20261209T182307Z.json) |
| `amazon-nova/nova-2-sonic` | confirmed | 1 | 2026-12-09T18:23:07Z | [证据1](price-evidence/amazon-nova/nova-2-sonic/20261209T182307Z.json) |
| `anthropic/claude-fable-5-1` | confirmed | 2 | 2026-12-09T18:23:47Z | [证据1](price-evidence/anthropic/claude-fable-5-1/20261209T182304Z.json) · [证据2](price-evidence/anthropic/claude-fable-5-1/20261209T182347Z.json) |
| `anthropic/claude-fable-5-2` | confirmed | 3 | 2026-12-09T18:23:47Z | [证据1](price-evidence/anthropic/claude-fable-5-2/20261209T182302Z.json) · [证据2](price-evidence/anthropic/claude-fable-5-2/20261209T182347Z.json) |
| `anthropic/claude-mythos-5-1` | confirmed | 2 | 2026-12-09T18:23:47Z | [证据1](price-evidence/anthropic/claude-mythos-5-1/20261209T182259Z.json) · [证据2](price-evidence/anthropic/claude-mythos-5-1/20261209T182347Z.json) |
| `anthropic/claude-mythos-5-2` | confirmed | 3 | 2026-12-09T18:23:47Z | [证据1](price-evidence/anthropic/claude-mythos-5-2/20261209T182302Z.json) · [证据2](price-evidence/anthropic/claude-mythos-5-2/20261209T182347Z.json) |
| `anthropic/claude-sonnet-5-5` | confirmed | 2 | 2026-12-09T18:23:47Z | [证据1](price-evidence/anthropic/claude-sonnet-5-5/20261209T182259Z.json) · [证据2](price-evidence/anthropic/claude-sonnet-5-5/20261209T182347Z.json) |
| `aws/bedrock-claude-fable-5-2` | held | 0 | 保留原值 | [证据1](price-evidence/aws/bedrock-claude-fable-5-2/20261209T182307Z.json) |
| `aws/bedrock-claude-mythos-5-2` | held | 0 | 保留原值 | [证据1](price-evidence/aws/bedrock-claude-mythos-5-2/20261209T182307Z.json) |
| `cohere/command-a-plus` | confirmed | 0 | 2026-12-09T18:22:49Z | [证据1](price-evidence/cohere/command-a-plus/20261209T182249Z.json) |
| `cohere/embed-v5.0-fast` | confirmed | 1 | 2026-12-09T18:22:48Z | [证据1](price-evidence/cohere/embed-v5.0-fast/20261209T182248Z.json) |
| `cohere/embed-v5.0-pro` | confirmed | 1 | 2026-12-09T18:22:48Z | [证据1](price-evidence/cohere/embed-v5.0-pro/20261209T182248Z.json) |
| `google-cloud/vertex-claude-fable-5-2` | held | 0 | 保留原值 | [证据1](price-evidence/google-cloud/vertex-claude-fable-5-2/20261209T182307Z.json) |
| `google-gemini/gemini-2.5-flash-image` | confirmed | 0 | 2026-12-09T18:24:58Z | [证据1](price-evidence/google-gemini/gemini-2.5-flash-image/20261209T182458Z.json) |
| `google-gemini/gemini-nano-banana-2.1` | confirmed | 2 | 2026-12-09T18:25:00Z | [证据1](price-evidence/google-gemini/gemini-nano-banana-2.1/20261209T182500Z.json) |
| `minimax/image-01` | confirmed | 1 | 2026-12-09T18:23:31Z | [证据1](price-evidence/minimax/image-01/20261209T182249Z.json) · [证据2](price-evidence/minimax/image-01/20261209T182331Z.json) |
| `minimax/minimax-m3` | held | 0 | 保留原值 | [证据1](price-evidence/minimax/minimax-m3/20261209T182249Z.json) · [证据2](price-evidence/minimax/minimax-m3/20261209T182332Z.json) |
| `minimax/minimax-m3.1-flash` | confirmed | 1 | 2026-12-09T18:23:32Z | [证据1](price-evidence/minimax/minimax-m3.1-flash/20261209T182249Z.json) · [证据2](price-evidence/minimax/minimax-m3.1-flash/20261209T182332Z.json) |
| `minimax/speech-2.8-hd` | confirmed | 1 | 2026-12-09T18:22:49Z | [证据1](price-evidence/minimax/speech-2.8-hd/20261209T182249Z.json) |
| `minimax/speech-2.8-turbo` | confirmed | 1 | 2026-12-09T18:22:49Z | [证据1](price-evidence/minimax/speech-2.8-turbo/20261209T182249Z.json) |
| `mistral-ai/codestral-2508` | held | 0 | 保留原值 | [证据1](price-evidence/mistral-ai/codestral-2508/20261209T182454Z.json) |
| `mistral-ai/ministral-14b-2512` | held | 2 | 保留原值 | [证据1](price-evidence/mistral-ai/ministral-14b-2512/20261209T182454Z.json) |
| `mistral-ai/ministral-3b-2512` | held | 2 | 保留原值 | [证据1](price-evidence/mistral-ai/ministral-3b-2512/20261209T182454Z.json) |
| `mistral-ai/ministral-8b-2512` | held | 2 | 保留原值 | [证据1](price-evidence/mistral-ai/ministral-8b-2512/20261209T182454Z.json) |
| `mistral-ai/mistral-large` | confirmed | 2 | 2026-12-09T18:24:54Z | [证据1](price-evidence/mistral-ai/mistral-large/20261209T182454Z.json) |
| `mistral-ai/mistral-medium-3-5` | held | 2 | 保留原值 | [证据1](price-evidence/mistral-ai/mistral-medium-3-5/20261209T182454Z.json) |
| `mistral-ai/mistral-small-2603` | held | 2 | 保留原值 | [证据1](price-evidence/mistral-ai/mistral-small-2603/20261209T182454Z.json) |
| `mistral-ai/voxtral-mini-transcribe-3-0` | confirmed | 1 | 2026-12-09T18:24:54Z | [证据1](price-evidence/mistral-ai/voxtral-mini-transcribe-3-0/20261209T182454Z.json) |
| `mistral-ai/voxtral-mini-transcribe-realtime-3-0` | confirmed | 1 | 2026-12-09T18:24:54Z | [证据1](price-evidence/mistral-ai/voxtral-mini-transcribe-realtime-3-0/20261209T182454Z.json) |
| `mistral-ai/voxtral-mini-tts-3-0` | held | 1 | 保留原值 | [证据1](price-evidence/mistral-ai/voxtral-mini-tts-3-0/20261209T182454Z.json) |
| `mistral-ai/voxtral-small-transcribe-3-0` | confirmed | 1 | 2026-12-09T18:24:54Z | [证据1](price-evidence/mistral-ai/voxtral-small-transcribe-3-0/20261209T182454Z.json) |
| `openai/gpt-4.1` | confirmed | 0 | 2026-12-09T18:24:52Z | [证据1](price-evidence/openai/gpt-4.1/20261209T182452Z.json) |
| `openai/gpt-4o-mini-tts-2025-03-20` | confirmed | 0 | 2026-12-09T18:24:52Z | [证据1](price-evidence/openai/gpt-4o-mini-tts-2025-03-20/20261209T182452Z.json) |
| `openai/gpt-4o-mini-tts-2025-12-15` | confirmed | 0 | 2026-12-09T18:24:52Z | [证据1](price-evidence/openai/gpt-4o-mini-tts-2025-12-15/20261209T182452Z.json) |
| `openai/gpt-5.1` | held | 0 | 保留原值 | [证据1](price-evidence/openai/gpt-5.1/20261209T182452Z.json) |
| `openai/gpt-5.4-nano` | confirmed | 0 | 2026-12-09T18:24:51Z | [证据1](price-evidence/openai/gpt-5.4-nano/20261209T182451Z.json) |
| `xai/grok-4.20-0309-non-reasoning` | confirmed | 4 | 2026-12-09T18:23:47Z | [证据1](price-evidence/xai/grok-4.20-0309-non-reasoning/20261209T182302Z.json) · [证据2](price-evidence/xai/grok-4.20-0309-non-reasoning/20261209T182347Z.json) |
| `xai/grok-4.20-0309-reasoning` | confirmed | 4 | 2026-12-09T18:23:47Z | [证据1](price-evidence/xai/grok-4.20-0309-reasoning/20261209T182302Z.json) · [证据2](price-evidence/xai/grok-4.20-0309-reasoning/20261209T182347Z.json) |
| `xai/grok-4.20-multi-agent-0309` | confirmed | 4 | 2026-12-09T18:23:47Z | [证据1](price-evidence/xai/grok-4.20-multi-agent-0309/20261209T182302Z.json) · [证据2](price-evidence/xai/grok-4.20-multi-agent-0309/20261209T182347Z.json) |
| `xai/grok-voice-2.0` | confirmed | 1 | 2026-12-09T18:23:50Z | [证据1](price-evidence/xai/grok-voice-2.0/20261209T182303Z.json) · [证据2](price-evidence/xai/grok-voice-2.0/20261209T182350Z.json) |
| `xai/grok-voice-3.0` | confirmed | 1 | 2026-12-09T18:23:50Z | [证据1](price-evidence/xai/grok-voice-3.0/20261209T182303Z.json) · [证据2](price-evidence/xai/grok-voice-3.0/20261209T182350Z.json) |

## 候选身份与后续

canonical SHA256 为 `a519e8cf527dc25e156e88e0019836c15ae4bc83275abee5f1a066d114abfefd`。

canonical 补丁 SHA256 为 `ab2d59403d22ae1cb3cc9397a0122c1c045144e8830ee6ba2552591a774bee47`，补丁保存在 `.release-logs/freshness-20261210/canonical.patch`。

本轮已完成取证和可审阅补丁。12 条差异可据上述原文继续修正或补证，之后按站主锁定候选授权流程准备正式发布。

## 第二轮复核结果

累计复核 41 条模型，刷新 35 条模型和 51 条价格记录的验证时间。39 条模型有候选改动。价格金额、单位、档位规则及事件文件均与基线一致。

- GPT-5.1 的官方推荐替代改为 `gpt-6.2-sol`。
- Mistral Medium 3.5、Small 4 和三款 Ministral 3 的上下文上限修正为 256,000 tokens。
- Voxtral Mini TTS 3.0 保留原 REST 价格，说明相同 ID 也用于 WebSocket。
- Codestral 25.08 已弃用，退役日期为 2026-12-31，上下文修正为 128,000 tokens。
- 两条 Amazon Bedrock Claude 记录的 10% 加价说明改为 US Geo 跨区域推理。

预计在 2026-12-14 09:17 UTC 检查时仍有 6 条超期记录。

| 模型 | 保留旧模型验证时间的原因 |
| --- | --- |
| `minimax/minimax-m3` | 四档金额已核对，512K 档位的缓存计入与整请求规则缺少明确的型号级依据。 |
| `mistral-ai/mistral-medium-3-5` | 价格复核通过，旧别名 `mistral-medium-3` 未由当前型号页确认。 |
| `mistral-ai/codestral-2508` | 生命周期日期已确认，当前公开价格表缺少该型号。 |
| `aws/bedrock-claude-fable-5-2` | US Geo 和 Global 文档已核对，结构化选择器仍需验证。 |
| `aws/bedrock-claude-mythos-5-2` | US Geo 和 Global 文档已核对，结构化选择器和 Preview 访问阶段仍需验证。 |
| `google-cloud/vertex-claude-fable-5-2` | US/EU 多区域驻留选择仍需核对消费者行为。 |

本地 schema、canonical 模型、价格事件校验和 8 项针对性测试通过。Website 投影、正式 CI 和生产验收待执行。

当前 canonical SHA256 为 `7387d1b1a02174c6946a075b36b43ee3d1c19fa11d9ac0fb54d0142769d04b5b`。跟踪文件补丁 SHA256 为 `9538204f8edae58b85840cc6bc018d2efbf654f36db2629179d21895be4b1ebe`。
