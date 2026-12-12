# AGENT_BOOTSTRAP · 本地 AI Agent 接线说明

本文件面向在本仓库内工作的本地 AI Agent（Claude Code / Cursor / Qoder 等）。
开始任何改动前，请按顺序完成以下步骤。

## 1. 先读契约

1. `docs/data-contracts.md`：工作区存放规范与全部文件 Schema（唯一事实来源）。
2. `README.md`：仓库边界与快速开始。
3. `examples/demo_workspace/`：一切字段的最小可运行样例。

## 2. 硬性不变量（违反即拒绝提交）

1. **上游只读**：`core_output` 与兼容的 `flat_dir` 是只读挂载；任何代码都不得
   在扫描/入库过程中写入、移动或删除上游目录中的文件。
2. **写入范围**：只允许写入 `<data_dir>/`（工作区根与 `courses/<course_slug>/`）
   和仓库源码；绝不回写上游、绝不跨课程目录写文件。
3. **原子写**：所有 JSON / Markdown 落盘必须走 `src/common/atomic.py`；
   需要并发互斥的位置使用 `src/common/locking.py` 的 `FileLock`。
   `cheatsheets/` 只允许契约规定的固定文件名，禁止新增多版本目录。
4. **速查表编译**：PDF 必须先在同一卷临时目录编译成功，再原子覆盖旧文件；
   无 TeX 或编译失败时必须保留原有可用 PDF，并输出 Markdown 降级版。
5. **虚构数据**：仓库内不得出现任何真实高校名、校内域名、真实课程号、
   教师/学生姓名、学号、Cookie、令牌或私有账号内容。示例一律使用
   `example.edu` 等保留域名与虚构人名。
6. **字段向后兼容**：加载上游 JSON 时忽略未知字段、回填缺失默认值；
   不得因上游新增字段而崩溃。契约字段以 `src/contracts/models.py` 为准。
7. **可选 LLM**：任何 LLM 调用都必须是可失败、可降级的外部回调；
   未配置 `workspace.json` 的 `llm` 时不得发起任何网络请求。
8. **公开数据源红线**：`src/watchers/` 只允许 RSS / 公开 GitHub API /
   无需登录的公开网页；禁止加入 Cookie、扫码、账号登录或私有站点抓取。
9. **通知红线**：`src/notifier/` 只实现标准 HTTP / SMTP 通道；
   禁止任何桌面聊天客户端 UI 自动化或窗口操控。
10. **凭证**：Gist 同步令牌只从环境变量读取；通知通道凭证优先读取环境变量，
    不得把真实 token / 密码写进仓库或示例数据。
11. **网关与 Web 安全**：默认只绑定 `localhost`；`--lan` 必须启用 Token
    （`state/web_token.txt`），网关非本机监听必须配置 Bearer Token；
    不得把控制台部署到公网。
12. **行尾**：全仓库 LF；`.ps1` / `.bat` / `.cmd` 为 CRLF（见 `.gitattributes`）。
13. **标准导入边界**：`POST /api/v1/import/bundle` 只写
    `courses/<slug>/imports/<import_id>/`；课程不存在时自动注册只读
    `imported-bundles` 源；知识砖只存档，禁止自动合并进 `bricks/` 或
    `mastery.json`，避免污染复习状态；`questions` 由插件导入钩子写入题库。
    目标空间 `category` 为 `life` / `project` / `work` 时只做轻量文档与
    原始载荷归档，**不得触发学习钩子**；`study`（或未分类的历史工作区）
    才在 Study Pack 启用时触发。
14. **微内核边界**：宿主固定「概览 / 空间与资料 / 事务与监控」三个标签；
    插件代码安装到 `plugins/<plugin_id>/`（git 忽略，克隆后为空），
    官方包源在 `registry/bundles/`，`src/bricks`、`src/exam`、
    `src/compendium` 只是兼容转发层；
    插件清单必须声明 `host_api`（当前 `1.6`），不兼容时拒绝加载并提示；
    插件启停状态只写 `<工作区>/state/plugins.json`，停用绝不清删任何数据；
    插件未启用时不得暴露其接口（404）或网关指令（`plugin_disabled`）；
    单个插件的清单 / 模块 / 卡片 / 接口 / 指令异常必须被隔离，
    不得拖垮核心三标签与其它插件。
15. **插件选择权**：安装任何插件前必须先读取 `registry/catalog.json` 并向用户
    展示可安装清单（名称、分类、来源、简介），得到明确选择后才安装；
    **禁止未经询问默认全量安装**。第三方来源优先使用
    `python tools/plugin_manager.py install-url`（自带路径穿越拦截与
    `host_api` 校验）；插件私有数据只写 `<工作区>/plugin_data/<id>/`。
    新插件先用 `tools/create_plugin.py` 脚手架，并遵循
    `docs/plugin-guide.md` 的清单 / 钩子 / 数据隔离规范。
16. **双模式验收**：任何改动必须分别验证「纯空工作区（插件关闭）」
    与「含历史学习数据（自动启用）/ 多插件并存」形态；外部桥接脚本使用的
    `/api/overview`、`/api/sprint`、`/api/recall`、`/api/board`、
    `/api/action`、`/api/bot/command` 契约字段不得改变。
17. **隐私字面量**：仓库内统一使用 `localhost`，禁止写入具体回环 IP
    字面量；测试客户端如需回环地址应在运行时动态拼装。

## 3. 验证门禁（提交前必跑）

```bash
python -m unittest discover -s tests -p "test_*.py" -v
python tools/check_privacy.py --rules tools/privacy_patterns.ci.txt
```

- 两条命令必须全绿（隐私扫描 0 命中）；
- 新增二进制资产必须在 `tools/privacy_patterns.ci.txt` 里以 `allow_binary`
  登记并写明理由；
- 不允许以删除测试或放宽隐私规则来「通过」验收。

## 4. 常用入口

```bash
# Web 控制台（8765）与网关（8766）
python -m src.web --data-dir <dir> --port 8765
python -m src.gateway --data-dir <dir> --serve --port 8766

# 插件中心 API（清单 / 热切换 / Note Studio 状态）
curl -s http://localhost:8765/api/plugins
curl -s -X POST http://localhost:8765/api/plugins/study_pack/toggle -d "{}"

# 插件市场与初始化向导（Web 8765 与网关 8766 同路径）
curl -s http://localhost:8765/api/v1/plugins/catalog
curl -s http://localhost:8765/api/v1/setup/status
python tools/setup.py --data-dir <dir>                       # 交互向导（默认全不勾选）
python tools/plugin_manager.py list                          # 清单与安装状态
python tools/plugin_manager.py install <id...> --data-dir <dir>
python tools/plugin_manager.py install-url <repo或zip> --ref main --subdir plugins/demo

# 一键生成插件骨架（清单 / 入口 / 前端脚本 / 基础测试）
python tools/create_plugin.py <plugin_id> --name "<显示名>"
# 规范见 docs/plugin-guide.md；官方包源示例：registry/bundles/habit_pulse/

# 下游 Note Studio（另一个仓库，localhost:8768）
# 空间的「Note Studio」按钮会打开它；推送走 /api/v1/import/bundle

# 初始化课程（可重复执行，幂等）
python -m src.ingest init-course --data-dir <dir> --slug <slug> --name "<显示名>" \
  --source "source_id=..;kind=lecture;layout=core_output;root=..;prefix=.."

# 导入题库（Markdown / JSON），并重建 FTS5 索引
python -m src.ingest import-questions --data-dir <dir> --course <slug> --input <file.md|file.json>

# 只读扫描上游并刷新 sessions_index.json
python -c "from src.common.workspace import Workspace, write_sessions_index; \
w = Workspace.open('<dir>'); write_sessions_index(w, '<slug>')"

# 确定性切砖 + 总索引（零模型依赖，可复现）
python -m src.bricks build --data-dir <dir> --course <slug>

# 检索 / 每日冲刺 / SRS 评分 / 费曼自检
python -m src.bricks search --data-dir <dir> --course <slug> --query "<词>"
python -m src.bricks sprint --data-dir <dir> --course <slug>
python -m src.bricks review --data-dir <dir> --course <slug> \
  --brick-id <id> --rating again|hard|good
python -m src.bricks feynman --data-dir <dir> --course <slug> \
  --brick-id <id> --answer "<解释>"

# 浓缩速查表（固定文件名原子覆盖；无 TeX 自动降级）
python -m src.compendium build --data-dir <dir> --course <slug> \
  [--only-kinds theorem,pitfall] [--weak-only] [--no-pdf]

# 模拟考：组卷 / 渐进提示 / 判分联动
python -m src.exam paper --data-dir <dir> --course <slug> --seed 42
python -m src.exam hint --data-dir <dir> --course <slug> --question q-0001 --level 2
python -m src.exam grade --data-dir <dir> --course <slug> --question q-0001 --result wrong

# 公开数据源监控（RSS / GitHub Releases / HTML CSS 选择器）
python -m src.watchers list --data-dir <dir>
python -m src.watchers run --data-dir <dir> [--target "<名称>"] [--force] [--dry-run]

# DDL 生命周期 / RFC 5545 日历 / 晨间简报
python -m src.planner ddl list --data-dir <dir> --bucket 24h
python -m src.planner ics --data-dir <dir>
python -m src.planner brief --data-dir <dir> --date <YYYY-MM-DD>

# 分级通知队列与多通道发送
python -m src.notifier queue add --data-dir <dir> --content "<正文>" --priority urgent
python -m src.notifier channels --data-dir <dir>
python -m src.notifier flush --data-dir <dir> --channel webhook --dry-run

# 指令网关与 Web 控制台
python -m src.gateway --data-dir <dir> --cmd "/today"
python -m src.gateway --data-dir <dir> --serve --port 8766 --token <token>
python -m src.web --data-dir <dir> --port 8765        # 仅本机
python -m src.web --data-dir <dir> --port 8765 --lan  # 局域网 + 强制 Token
```

## 5. 禁止事项

- 不执行 `git commit` / `git push`，除非使用者明确要求；
- 不下载或接入任何真实学习平台；
- 不把真实学习数据（录音、笔记、题库、账号）复制进本仓库；
- 不修改 `tools/check_privacy.py` 的检测范围来规避命中。
