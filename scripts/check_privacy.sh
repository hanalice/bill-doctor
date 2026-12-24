#!/usr/bin/env bash
# 提交前 / CI 隐私防泄密检查脚本：拦截个人账单、真实 rules.json 及本地敏感词黑名单。
# 用法：
#   bash scripts/check_privacy.sh        # 默认检查 Git 暂存区（供 pre-commit 钩子调用）
#   bash scripts/check_privacy.sh --all  # 检查仓库全部已跟踪文件（供 GitHub Actions CI 调用）
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

MODE="${1:-staged}"

# 1. 禁止提交敏感文件类型或个人产物（本地与 CI 共用同一套规则）
FORBIDDEN_PATTERN='(\.pdf$|\.xlsx$|\.xls$|^config/rules\.json$|^合并财务明细账_|^个人财务状况诊断报告_|^年度财务健康度|^finance_dashboard\.html$|^finance_summary\.json$|^账单流水)'

if [ "$MODE" = "--all" ]; then
  FILES=$(git ls-files)
else
  FILES=$(git diff --cached --name-only --diff-filter=ACM)
fi

if [ -z "$FILES" ]; then
  exit 0
fi

BAD_FILES=$(echo "$FILES" | grep -E "$FORBIDDEN_PATTERN" || true)
if [ -n "$BAD_FILES" ]; then
  echo "[隐私拦截] 检测到禁止提交的个人敏感文件：" >&2
  echo "$BAD_FILES" >&2
  exit 1
fi

# 2. 若在暂存区模式且存在本地忽略的 .privacy_blocklist（每行一个敏感词），扫描暂存区 diff 内容
if [ "$MODE" != "--all" ] && [ -f ".privacy_blocklist" ]; then
  while IFS= read -r kw; do
    [ -z "$kw" ] && continue
    [[ "$kw" == \#* ]] && continue
    if git diff --cached | grep -Fq "$kw"; then
      echo "[隐私拦截] 暂存区内容命中本地敏感词黑名单（请检查 .privacy_blocklist）！" >&2
      exit 1
    fi
  done < ".privacy_blocklist"
fi

exit 0
