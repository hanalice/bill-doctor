#!/usr/bin/env bash
# 提交前隐私防泄密检查脚本：拦截个人账单、真实 rules.json 及本地敏感词黑名单。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

STAGED=$(git diff --cached --name-only --diff-filter=ACM)
if [ -z "$STAGED" ]; then
  exit 0
fi

# 1. 禁止提交敏感文件类型或个人产物
FORBIDDEN_PATTERN='(\.pdf$|\.xlsx$|\.xls$|^config/rules\.json$|^合并财务明细账_|^个人财务状况诊断报告_|^年度财务健康度|^finance_dashboard\.html$|^账单流水)'
BAD_FILES=$(echo "$STAGED" | grep -E "$FORBIDDEN_PATTERN" || true)
if [ -n "$BAD_FILES" ]; then
  echo "[隐私拦截] 检测到禁止提交的个人敏感文件：" >&2
  echo "$BAD_FILES" >&2
  exit 1
fi

# 2. 若存在本地忽略的 .privacy_blocklist（每行一个敏感词），扫描暂存区 diff 内容
if [ -f ".privacy_blocklist" ]; then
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
