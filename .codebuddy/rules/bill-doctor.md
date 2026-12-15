# Bill Doctor 项目规则（WorkBuddy / CodeBuddy 自动加载）

- 总规范与目录索引：仓库根目录 `AGENTS.md`（开始任务前先读）。
- 两个内置 Skill（按 `AGENTS.md` 的分工触发）：
  - `.agents/skills/personal-finance-analysis/SKILL.md`（单年度入账、逐月/分季度复盘）
  - `.agents/skills/personal-finance-yoy-review/SKILL.md`（跨年长期对比与健康度复盘）
- 首次冷启动（零命令行引导）：若用户工作区缺少 `pypdf` 依赖或 `config/rules.json`，按 `personal-finance-analysis/SKILL.md` 的「零命令行冷启动」自动检查环境、安装依赖并通过中文问答生成 `config/rules.json`，不要让普通用户手写 JSON 或手动敲 `venv`/`pip` 命令。
- 隐私红线：可在用户授权下本地运行脚本并分析其个人账单，但**严禁 `git add` / `git commit` / 推送**任何真实个人账单、真实 `config/rules.json`、个人诊断报告与生成的看板 HTML；公开演示或测试只用 `examples/demo-2025`。
- 金额与勾稽以 Python CLI 输出为准，AI 只做解释与确认，不手算覆盖脚本结果。
