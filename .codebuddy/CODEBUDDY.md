# Bill Doctor · WorkBuddy 项目配置

本项目的 AI 协作规范与两个内置 Skill 统一维护在仓库根目录：

- 规范：`AGENTS.md`
- 双 Skill：`.agents/skills/personal-finance-analysis/SKILL.md`、`.agents/skills/personal-finance-yoy-review/SKILL.md`

在 WorkBuddy 中打开本仓库时：先读 `AGENTS.md`，按其中「内置双 Skill 分工」匹配任务并读取对应 `SKILL.md` 后执行；
若用户是首次使用且尚未配置环境或 `config/rules.json`，直接按 `personal-finance-analysis/SKILL.md` 中的冷启动流程替用户自动完成；
隐私红线（严禁 git 提交或推送真实账单/真实 `config/rules.json`/个人报告/看板）同样适用于本会话。
