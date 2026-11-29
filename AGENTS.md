# AGENTS.md

本文件是本仓库的项目级 agent 协作规范，对在本项目中工作的所有 AI agent（含各级子代理）生效。

## 子代理模型约束（强制）

调用 subagent 委派任务时，必须采用 `dsh-opencode-go/deepseek-v4.1-flash` 模型：

- 必须显式传入 `provider: "dsh-opencode-go"` 与 `model: "deepseek-v4.1-flash"`。
- 不得依赖默认继承、子代理默认值或任何其他模型的回落；未显式指定即视为违反本约束。
- `subagent_fork` 不支持 `provider` / `model` 参数，因此凡需要指定该模型的委派，一律使用 `subagent`，不要使用 `subagent_fork`。
- 若该路由不可用（provider 未授权或模型不可用），先向用户报告并暂停委派，不要自行改用其他模型。
