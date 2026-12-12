# 参与贡献（Contributing）

感谢你关注 **Bill Doctor（账单医生）**！欢迎通过 Issue 和 Pull Request 一起完善这个本地离线个人财务诊断工具。

---

## 欢迎的贡献方向

* **新增银行/平台解析器**：在 [scripts/finance_pipeline/parsers.py](../scripts/finance_pipeline/parsers.py) 中扩展工行、建行、农行、中行、交行、广发、浦发、云闪付等账单解析支持。
* **扩充通用分类词库**：向 [config/rules.base.json](../config/rules.base.json) 补充高频通用商户关键词、常见银行摘要，或优化匹配优先级与防误杀词。
* **优化看板与诊断工作流**：改进 [scripts/build_dashboard.py](../scripts/build_dashboard.py) 的离线图表与交互体验，或完善 `.agents/skills/` 下的分析规范。
* **缺陷修复与边界兼容**：修复不同年份/版本导出的账单格式变更或跨账单去重边界问题。

---

## 隐私红线（必读）

本仓库为开源项目，**严禁提交任何个人真实财务数据**：

* 禁止提交真实账单（`.pdf` / `.xlsx` / `.xls` / `.csv`）、真实 `config/rules.json`、个人诊断报告（`个人财务状况诊断报告_*.md` / `年度财务健康度*.md`）或生成的 `finance_dashboard.html`。
* 测试用例、规则模板与文档示例必须完全脱敏，不得包含真实姓名、卡号、公司名或亲友信息。

### 推荐：代码与个人数据物理分离

建议贡献者将个人真实账本存放在独立私有目录（如 `~/finance`），通过软链接复用开源仓库的脚本与 Skill，从源头杜绝误提交个人数据：

```bash
mkdir -p ~/finance/.agents
cd ~/finance
ln -s ~/bill-doctor/scripts ./scripts
ln -s ~/bill-doctor/.agents/skills ./.agents/skills
```

此后在 `~/finance` 中运行分析命令会自动读取 `~/finance/config/rules.json` 与个人流水，开源仓库目录始终保持干净。

### 双重隐私防泄密门禁

1. **本地提交前钩子（`pre-commit`）**

   首次克隆仓库后，请启用仓库内置的 Git 钩子（零外部依赖，每次 `git commit` 自动调用 [scripts/check_privacy.sh](../scripts/check_privacy.sh)，不通过直接阻止提交并输出排查提示）：

   ```bash
   git config core.hooksPath .githooks
   ```

   你也可以在本地根目录创建 `.privacy_blocklist`（已被 `.gitignore` 忽略，每行写入一个个人敏感词），作为本地暂存区 diff 的兜底扫描。

2. **远端 GitHub Actions 门禁**

   每次 `push` 与 Pull Request 都会自动触发 [.github/workflows/privacy-check.yml](../.github/workflows/privacy-check.yml)，执行全仓库隐私扫描（`bash scripts/check_privacy.sh --all`）、`config/rules.base.json` 与 `config/rules.example.json` JSON 校验以及 `scripts/` Python 语法检查。

---

## 提交 Pull Request 流程

1. Fork 本仓库并从主分支创建功能分支（如 `feat/icbc-parser` 或 `fix/wechat-refund`）。
2. 完成代码或规则修改，并在本地完成脱敏验证：

   ```bash
   bash scripts/check_privacy.sh
   bash scripts/check_privacy.sh --all
   python3 -m json.tool config/rules.base.json > /dev/null
   python3 -m json.tool config/rules.example.json > /dev/null
   python3 -m py_compile scripts/*.py scripts/finance_pipeline/*.py
   ```

3. 提交代码并发起 Pull Request，在描述中说明**变更目的、适用账单类型/场景与验证方式**，并确保远端 CI 检查全部通过。
