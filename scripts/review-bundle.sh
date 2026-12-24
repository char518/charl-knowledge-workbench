#!/usr/bin/env bash
# 生成「外部高阶模型评审」上下文包（只读，不修改项目）
# 用法: bash scripts/review-bundle.sh [--with-tests] > /tmp/rag-review-bundle.md
set -euo pipefail
cd "$(dirname "$0")/.."
WITH_TESTS=0
[ "${1:-}" = "--with-tests" ] && WITH_TESTS=1

echo "# charl 的知识工作台 评审上下文包"
echo
echo "- 生成时间: $(date '+%Y-%m-%d %H:%M %Z')"
echo "- 生成命令: bash scripts/review-bundle.sh $([ $WITH_TESTS = 1 ] && echo --with-tests)"
echo
echo "## 1. 代码结构（排除依赖/构建/数据目录）"
echo '```'
find backend/app frontend/src scripts docs -type f \
  \( -name '*.py' -o -name '*.vue' -o -name '*.js' -o -name '*.css' -o -name '*.md' -o -name '*.sh' -o -name '*.mjs' \) \
  | grep -v __pycache__ | sort
echo '```'
echo
echo "## 2. 规模统计"
echo '```'
echo "backend/app Python 行数: $(find backend/app -name '*.py' | grep -v __pycache__ | xargs wc -l | tail -1 | awk '{print $1}')"
echo "frontend/src 行数: $(find frontend/src -type f | xargs wc -l | tail -1 | awk '{print $1}')"
echo "测试文件: $(ls backend/tests/test_*.py | wc -l | tr -d ' ') 个后端 / $(ls frontend/tests/*.test.mjs | wc -l | tr -d ' ') 个前端"
echo '```'
echo
echo "## 3. 整改台账（最近 20 条，完整见 docs/engineering-review-and-onboarding.md §7.7）"
echo '```'
grep -E '^\| R-[0-9]+ \|' docs/engineering-review-and-onboarding.md | tail -20
echo '```'
echo
echo "## 4. 产品差距清单状态（完整见 docs/product-gap-analysis.md）"
echo '```'
grep -E '^\| G-[0-9]+ \|' docs/product-gap-analysis.md | cut -c1-160
echo '```'
echo
echo "## 5. 后端路由清单"
echo '```'
grep -rhoE '@router\.(get|post|patch|put|delete)\("[^"]*"\)' backend/app/routers | sort | uniq -c | sort -rn | head -60
echo '```'
echo
echo "## 6. 设计令牌（Quiet Indigo）"
echo '```'
sed -n '/:root {/,/^}/p' frontend/src/styles/base.css
echo '```'
if [ "$WITH_TESTS" = 1 ]; then
  echo
  echo "## 7. 测试基线（本次实测）"
  echo '```'
  (cd backend && PYTHONPYCACHEPREFIX=/tmp/rag-pycache .venv/bin/python -m pytest -q -p no:warnings 2>&1 | tail -3)
  npm run test:frontend 2>&1 | grep -E '^ℹ (tests|pass|fail)'
  echo '```'
fi
echo
echo "## 8. 评审者须知（环境约束）"
cat <<'NOTE'
- 开发态 Embedding 为 hash 降级向量（readiness 会 FAIL），生产需接真实向量模型；评审时勿把 hash 降级当作实现缺陷，但可评审其降级提示与切换路径。
- Milvus Lite 单进程文件锁，官方支持形态为单节点；多节点需远程 Milvus + Postgres（台账 R-55 待办）。
- 前端为 Vue3 + 原生 JS（无 TS），设计系统为 CSS 令牌 + 分层覆盖（styles/ 按 cascade 顺序 @import）。
- 单容器交付：FastAPI 托管 frontend/dist（SPA fallback 中间件），/api 同源。
- 浏览器自动化不稳定（沙箱进程回收），UI 证据以人工截图为准；评审 UI 时请索取截图而非假设渲染结果。
NOTE
