# FolioForge · local-study-workbench

> 本地优先的**个人事务与空间工作台**：把待办、资料空间、网页监控与通知，
> 组织成一个可检索、可调度、可导出、可对话的离线工作区；
> 学习与考试能力以 **Study Pack 插件** 形式即插即用。

FolioForge 不绑定任何学校、教学平台、账号或云端服务。宿主只定义**通用的
数据契约与微内核**；与具体学校、平台、模型供应商相关的部分，全部通过只读
目录、标准回调、插件或外部适配器接入，真实数据永远留在你自己的机器上。

---

## 为什么是它

- **本地优先**：所有数据都是 `<data_dir>/` 下的普通 JSON / Markdown / SQLite，
  断网可用，随时可备份、可迁移、可用 git 管理。
- **微内核 + 插件**：宿主固定「概览 / 空间与资料 / 事务与监控」三个通用
  标签；学习、考试等能力由 `plugins/<plugin_id>/plugin.json` 声明，
  导航、首页卡片、HTTP 接口与导入钩子全部动态注入，可实时启停。
- **契约先行**：工作区布局与每个文件的 Schema 都写死在
  [docs/data-contracts.md](docs/data-contracts.md)，第三方工具可按契约读写。
- **零模型依赖主链路**：切砖、SRS 调度、速查表、模拟考、监控、ICS、通知与
  网关全部由确定性代码完成；LLM / OCR / 视觉 / 天气只是可失败、可降级的外挂。
- **只读上游**：讲义流水线产出的 `core_output` 与扁平讲义目录只读挂载，
  工作区绝不回写污染上游。
- **可插拔的私有适配器**：需要登录的平台采集、桌面自动化、模型供应商 SDK
  不进入本仓库，由使用者以私有脚本 / 标准回调的方式自行接线。

## 两种形态，一键切换

| 模式 | 形态 | 适用 |
| --- | --- | --- |
| 纯净底座（默认） | 仅「概览 / 空间与资料 / 事务与监控」+ 插件中心 | 生活待办、项目管理、资料收纳 |
| 学习模式 | 追加「看板 / 复习 / 考试」三个插件标签与首页复习 / 考试卡片 | 课程备考、知识砖与模拟考 |

首次加载工作区时自动判断：检测到 `bricks/`、`banks/` 或
`courses/*/{bricks,bank,mastery.json,cheatsheets}` 等历史学习数据，
自动启用 `study_pack`（平滑迁移）；全新空工作区保持纯净底座。
右上角「插件中心」可随时一键启停，数据永不被删除。

## 核心能力

### 宿主底座

| 模块 | 能力 | 入口 |
| --- | --- | --- |
| 空间与资料 | 生活 / 项目 / 工作 / 学习分类、资料手风琴、PDF / Markdown 抽屉预览、Note Studio 入口 | `src/web/` |
| 事务与监控 | DDL 生命周期、**周期性琐事自动顺延**、网页变动监控、通知队列、`.ics` 日历导出 | `src/planner/`、`src/watchers/`、`src/notifier/` |
| 引导与演示 | 三步上手卡、生活与项目演示数据、首空间创建、Study Pack 一键启用 | `src/onboarding/` |
| 指令网关 | 斜杠指令 + 自然语言确认状态机、`POST /api/bot/command`、Bearer Token | `src/gateway/` |
| 微内核 | 插件清单发现、状态持久化、热切换、生命周期钩子、导入钩子 | `src/plugins/` |
| 隐私门禁 | 提交前 / CI 强制扫描，命中只输出打码片段 | `tools/check_privacy.py` |

### Study Pack 插件（`plugins/study_pack/`）

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 知识砖看板 | 零模型依赖切砖、跨讲索引、热力图与检索 | `python -m src.bricks`（转发层） |
| 间隔复习 | 三色掌握度、`again/hard/good` SRS、每日冲刺 | `python -m src.bricks sprint/review` |
| 模拟考 | 按章节 / 标签抽题、笔试 / OJ、3 级提示、错题本联动 | `python -m src.exam` |
| 速查表 | 安全双栏、LaTeX 净化、固定文件名原子覆盖、弱项汇编 | `python -m src.compendium` |
| 导入钩子 | `bricks` 只存档；`questions` 合并题库并重建 FTS | `POST /api/v1/import/bundle` |

> `src/bricks` / `src/exam` / `src/compendium` 只是兼容转发层，
> 核心实现与路由注册完全位于插件内，旧脚本导入路径保持不变。

### Habit Pulse 插件（`plugins/habit_pulse/`）

纯生活场景的习惯打卡插件（默认关闭，插件中心一键开启）：

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 今日打卡 | 每日 / 每周习惯，一键打卡、同日防重复 | `GET/POST /api/habits` |
| 连续天数 | daily 按自然日、weekly 按 ISO 周的 Streak | 概览卡片 / 习惯标签页 |
| 周达成率与热力图 | 本周达成率、最近 8 周完成热力图 | 「习惯」标签页 |
| 网关指令 | `/habit [list\|new\|done\|stats]` | `POST /api/bot/command` |
| 独立存储 | `<工作区>/habits/habits.json`，停用不删数据 | `habits/` |

### Quick Inbox 插件（`plugins/quick_inbox/`）

灵感剪藏：随手记录文本想法或网页链接，本地整理后转存为空间资料
（默认关闭，插件中心一键开启）：

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 快速记录 | 文本想法 / http(s) 链接；链接在后台轻量抓取标题，超时或离线保留原链接 | `GET/POST /api/clips` |
| 整理 | 关键词 / 标签检索、归档与恢复、最近 3 条概览卡片 | 「剪藏」标签页 |
| 转存 | 一键写成 life / project 空间的 Markdown 资料 | `POST /api/clips/save-to-space` |
| 网关指令 | `/clip <内容或链接>`、`/clips` | `POST /api/bot/command` |
| 独立存储 | `<工作区>/clips/clips.json`，停用不删数据 | `clips/` |

插件开发与脚手架见 [docs/plugin-guide.md](docs/plugin-guide.md)；
`python tools/create_plugin.py <plugin_id>` 可一键生成同类插件骨架。

## 架构与目录

```text
.
├─ src/
│  ├─ common/          原子写、文件锁、工作区解析、上游只读扫描、Note Studio 探测/唤醒
│  ├─ contracts/       数据契约 dataclass、加载校验与默认值兼容
│  ├─ plugins/         微内核：清单发现、状态文件、热切换与钩子聚合
│  ├─ ingest/          资料入库管线（init-course / import-questions + FTS5）
│  ├─ onboarding/      零数据引导（生活/项目演示、首空间、Study Pack 提示）
│  ├─ watchers/        公开数据源适配器与规则引擎
│  ├─ planner/         DDL 生命周期（含周期顺延）、ICS 日历、晨间简报
│  ├─ notifier/        分级通知队列与多通道发送器
│  ├─ gateway/         双层指令路由、本地 HTTP 网关与导入管线
│  ├─ web/             三基础标签 Web 控制台 + vendored KaTeX
│  └─ bricks|exam|compendium/   兼容转发层（实现位于 plugins/study_pack）
├─ plugins/
│  ├─ study_pack/      plugin.json + plugin.py + 学习内核 + web/*.js
│  ├─ habit_pulse/     习惯打卡插件（habits/ 独立数据 + /habit 网关指令）
│  └─ quick_inbox/     灵感剪藏插件（clips/ 独立数据 + /clip /clips 网关指令）
├─ docs/data-contracts.md   工作区布局与全部文件 Schema（含插件契约 §7）
├─ docs/plugin-guide.md     插件清单字段、挂载面、钩子与脚手架规范
├─ examples/
│  ├─ demo_workspace/        完全虚构的学习示例工作区
│  └─ demo_upstream/         虚构上游讲义样例（core_output + flat_dir）
├─ tools/                    隐私门禁、规则样例与 create_plugin.py 脚手架
├─ tests/                    160 项离线单元测试（localhost / mock）
├─ AGENT_BOOTSTRAP.md        交给本地 AI Agent 的接线与红线说明
└─ README.md
```

工作区布局（详见数据契约 §1）：

```text
<data_dir>/
├─ workspace.json  courses.json  ddls.json          # 空间 / 待办（含 repeat）
├─ watch_rules.json  watch_events.json  notify_queue.json
├─ calendar.ics  briefs/  state/plugins.json
└─ courses/<space_slug>/
   ├─ course_meta.json  sessions_index.json          # category: life/project/work/study
   ├─ materials/<类型>/<年份>/...                     # 空间资料（PDF / 图片 / Markdown）
   ├─ imports/<import_id>/                           # 外部笔记包
   └─ bricks/  mastery.json  cheatsheets/  bank/      # Study Pack 启用后使用
```

## 5 分钟快速上手

要求：Python 3.11+，无第三方运行时依赖（可选依赖见文末）。

```bash
git clone <your-fork> local-study-workbench
cd local-study-workbench

# 1. 跑一遍离线测试与隐私门禁
python -m unittest discover -s tests -p "test_*.py" -v
python tools/check_privacy.py --rules tools/privacy_patterns.ci.txt

# 2. 纯净底座：空的临时目录即可开始
mkdir -p /tmp/my-workbench
python -m src.web --data-dir /tmp/my-workbench --port 8765
# 打开 http://localhost:8765/，从「添加待办 / 新建空间 / 加载演示数据」开始

# 3. 学习模式：复制虚构示例（自动识别学习数据并启用 Study Pack）
cp -r examples/demo_workspace /tmp/my-study           # Windows 请复制文件夹
python -m src.web --data-dir /tmp/my-study --port 8765

# 4. 也可以先跑确定性 CLI
python -m src.bricks build --data-dir /tmp/my-study --course calculus-1
python -m src.compendium build --data-dir /tmp/my-study --course calculus-1 --no-pdf
python -m src.exam paper --data-dir /tmp/my-study --course calculus-1 --chapter limits --seed 42
python -m src.planner brief --data-dir /tmp/my-study --date 2026-12-11
```

Web 控制台：

1. **基础三标签**（始终存在）：
   - **概览**：今日待办与倒计时、活跃空间、监控提醒、已启用插件的首页卡片；
   - **空间与资料**：生活 / 项目 / 工作 / 学习空间，资料按类型与年份收进
     手风琴，PDF / Markdown 在右侧抽屉内嵌预览；
   - **事务与监控**：DDL 完整详情与关联资料、周期性琐事、网页监控事件、
     通知队列与 `.ics` 导出；
2. **插件中心**（右上角）：一键启停插件，展示 Note Studio（外部插件，
   `localhost:8768`）连接状态；
3. **Study Pack 启用后**：顶部动态出现 `看板` / `复习` / `考试`，
   首页出现到期复习与考试倒计时卡片。插件脚本按需从
   `/plugin-assets/study_pack/web/*.js` 加载，纯净模式下不产生任何学习术语。

界面使用统一 Design Tokens（圆角、阴影层级、字重与语义色徽章），
窄屏下导航不折行、卡片单列、触控按钮留足间距；深链支持
`/#spaces`、`/#affairs`、`/#board` 等直接定位。

空间的 **Note Studio** 按钮会打开 `local-study-core` 的 Note Studio
（`http://localhost:8768`）；生成完成后可一键推送回本工作台。

### 空间资料目录约定

把 PDF / 图片 / Markdown 放进：

```text
<data_dir>/courses/<space_slug>/materials/<类型>/<年份>/<文件>
```

- `类型` 可为 `真题`、`讲义`、`复习资料` 等（也支持 `exam` / `handout` 等英文关键词）；
- 年份从文件名或上级目录中的 `20xx` 自动识别，缺失时归入「未标年份」；
- 做题状态保存在 `state/materials_state.json`（未做 / 在做 / 已完成）；
- 速查表与 `imports/` 中的导入笔记会自动出现在资料列表；
- 资料接口只允许空间目录与已绑定上游源内的可预览文件，支持 Range 跳页。

局域网访问使用 `--lan`（强制 Token）：

```bash
python -m src.web --data-dir /tmp/my-workbench --port 8765 --lan
python -m src.web --data-dir /tmp/my-workbench --print-token   # 查看 Token
```

## 插件开发（微内核契约）

```text
plugins/<plugin_id>/
├─ plugin.json    # id / name / version / default_enabled / nav_tabs /
│                 # overview_widgets / api_handlers / actions / import_hooks /
│                 # gateway_commands
├─ plugin.py      # on_load / on_enable / on_disable + handler 函数
└─ web/*.js       # window.FolioForge.registerTab(id, render) 前端入口
```

- 启停状态保存在 `<工作区>/state/plugins.json`；
- 停用只解除挂载，不删除任何数据；
- 清单中声明的 handler 按同名属性从 `plugin.py` 解析；
- 一键脚手架：`python tools/create_plugin.py <plugin_id> --name "显示名"`
  （生成清单、入口、前端脚本与基础测试）；
- 字段细节、钩子签名、导入分流与示例见
  [docs/plugin-guide.md](docs/plugin-guide.md) 与
  [docs/data-contracts.md §7](docs/data-contracts.md)。

## HTTP 网关接入示例

网关把同一套指令路由暴露为 `POST /api/bot/command`，供你自己的私有 IM 转发
脚本调用；`GET /api/bot/commands`（同样需要鉴权）返回插件指令元数据，
外部桥接器可动态发现新增插件命令。默认只监听 `localhost`。

```bash
# 终端 A：启动网关（Token 也可以放在 STUDY_GATEWAY_TOKEN 环境变量里）
python -m src.gateway --data-dir /tmp/my-workbench --serve --port 8766 \
  --token demo-token

# 终端 B：调试一条指令
python -m src.gateway --data-dir /tmp/my-workbench --cmd "/today"

# 终端 B：HTTP 调用
curl -s http://localhost:8766/api/bot/command \
  -H "Authorization: Bearer demo-token" \
  -H "Content-Type: application/json" \
  -d '{"request_id":"demo-1","text":"/today"}'
```

```json
{
  "ok": true,
  "request_id": "demo-1",
  "command": "/today",
  "message": "今日冲刺\n- Calculus I (Demo)：…",
  "result": { "courses": [] },
  "error": null,
  "warnings": [],
  "confirm": null
}
```

- 响应中的 `message` 可直接转发到任意 IM；`result` 为结构化数据；
- 基础模式支持 `/status`、`/today`、`/ddl`、`/help`；
  启用 Study Pack 后追加 `/brick`、`/mock`（含 OJ 与渐进提示）；
  启用 Habit Pulse 后追加 `/habit`（列表 / 新建 / 打卡 / 周统计）；
  启用 Quick Inbox 后追加 `/clip <内容或链接>` 与 `/clips`；
- 配置 `workspace.json.llm` 后支持自然语言；写操作会进入 60 秒二次确认
  （`state/pending_actions.json`），回复「确认 / 取消」完成多轮交互；
- 未配置 LLM 时，非斜杠输入返回斜杠指令引导，绝不阻断主流程。

## 标准导入接口（笔记 / 知识砖 / 题库 / 空间元数据）

本地网关（8766）提供稳定导入契约，供 `local-study-core` 的 Note Studio
或任意第三方笔记工具推送产物：

```http
POST /api/v1/import/bundle
Content-Type: application/json
Authorization: Bearer <可选 Token>
```

```json
{
  "schema_version": "1.0",
  "import_id": "可选，重复导入返回 409；overwrite=true 可覆盖",
  "course": { "slug": "linear-algebra", "display_name": "线性代数",
              "domain": "math", "semester": "2026-fall" },
  "session": { "session_id": "2026-03-05_lecture-3",
               "title": "第 3 讲", "lecture_date": "2026-03-05" },
  "notes": { "markdown": "# …", "tex": "…",
             "pdf_base64": "<BASE64>", "pdf_name": "lecture-3.pdf" },
  "bricks": { "lecture_stem": "2026-03-05_lecture-3",
              "bricks": [ { "brick_id": "…#b001", "title": "…",
                            "kind": "theorem", "body_md": "…" } ] },
  "questions": [ { "question_id": "q-0001", "title": "…",
                   "stem_md": "…", "answer_md": "…",
                   "hints": ["", "", ""], "difficulty": 2 } ],
  "metadata": { "pipeline": "local-study-core" }
}
```

- 空间不存在时自动注册，并挂载指向 `courses/<slug>/imports` 的只读源；
- 文件落在 `courses/<slug>/imports/<import_id>/`，写入原子替换；
- `bricks` / `questions` 由已启用插件的 `import_hooks` 处理：
  知识砖只存档（不污染掌握度），题库合并进 `bank/question_bank.json`
  并重建 FTS；插件未启用时 `bricks` 仍按旧契约归档；
- 响应包含 `import_id`、`course_created`、文件校验和与预览路径；
- 契约摘要可 `GET /api/v1/import/schema` 查询。

```bash
# 查询契约
curl -s http://localhost:8766/api/v1/import/schema

# 推送示例（PDF 需自行 Base64）
curl -s http://localhost:8766/api/v1/import/bundle \
  -H "Content-Type: application/json" \
  -d '{"schema_version":"1.0","course":{"slug":"demo-import"},
       "notes":{"markdown":"# 演示"}}'
```

端口约定（均只监听 localhost）：

| 端口 | 服务 | 说明 |
| --- | --- | --- |
| 8765 | 本仓库 Web 控制台 | 三基础标签 + 插件动态标签 |
| 8766 | 本仓库 HTTP 网关 | 指令接口 + `/api/v1/import/bundle` |
| 8768 | `local-study-core` Note Studio | 拖拽式笔记生成，可回链本仓库 |

## 设计边界：开源通用内核 vs 私有外部适配器

| 层 | 开源通用内核（本仓库） | 私有外部适配器（不进入本仓库） |
| --- | --- | --- |
| 数据与契约 | 工作区布局、全部 Schema、原子写与文件锁 | 个人 `data_dir`、真实空间与学习数据 |
| 资料入库 | 只读扫描 `core_output` / `flat_dir`、题库导入与 FTS5 | 各校教学网/网盘抓取、下载器与 Cookie 登录 |
| 学习插件 | 切砖、SRS、速查表、模拟考、错题本（Study Pack） | 个人题库、笔记与考试资料内容 |
| 公开监控 | `rss` / `github_release` / `html_selector` 通用适配器 | 需要登录的私有页面采集脚本 |
| 日程 | DDL（含周期顺延）、ICS、晨间简报、外部路径/Gist 同步钩子 | 个人日历账号、Gist ID 与真实令牌 |
| 通知 | bark / webhook / telegram / smtp 四通道与队列 | 私有 IM 转发进程、桌面客户端自动化、具体收件人 |
| 指令接入 | 本地 HTTP 网关、Bearer Token、确认状态机 | 外部 IM 机器人托管服务与公网部署 |
| Web | 三基础标签、插件中心、离线 KaTeX、隔离问答 | 反向代理、域名、公网访问控制策略 |
| 增强能力 | 标准 LLM / 视觉 / OCR / 天气回调接口 | 具体模型供应商 SDK、API Key、OCR 安装包 |

### 包含 / 不包含

| 本仓库包含 | 本仓库**不**包含 |
| --- | --- |
| 本地文件组织、契约、检索与 FTS5 | 任何网课平台 / 教务系统爬虫、登录、Cookie 或账号凭据 |
| 通用空间 / 事务底座与微内核插件框架 | 任何真实高校名、校内域名、真实课程号、教师姓名 |
| 确定性切砖、SRS、速查表、模拟考（插件） | 任何真实学习数据、私有账号与云端上传 |
| 公开数据源监控与事件幂等归并 | 需要登录的私有站点抓取 |
| 多通道分级通知（HTTP/SMTP）与本地网关 | 桌面聊天客户端 UI 自动化、窗口操控 |
| 三基础标签 Web 控制台、插件中心与隔离问答 | 真实学习数据、私有账号与云端上传 |
| 可选 LLM / 视觉 / OCR / 天气回调（默认关闭） | 任何内置模型或供应商 SDK |

## 安全与隐私

- **上游只读**：扫描 `core_output` / `flat_dir` 时绝不写入、移动或删除上游文件；
- **本机优先**：网关与 Web 默认绑定 `localhost`；`--lan` 强制 Token
  （`state/web_token.txt`，`--print-token` 查看），网关支持 Bearer Token；
- **凭证不进仓库**：Gist 令牌只读环境变量 `STUDY_WORKBENCH_GIST_TOKEN` /
  `GITHUB_TOKEN`；通知通道凭证优先读环境变量；
- **隐私门禁**：`tools/check_privacy.py` 在提交前与 CI 强制运行，
  命中只输出「类别 + 打码片段 + 行号」；
- **虚构样例**：`examples/` 中的空间、人名、日期、仓库与域名均为虚构
  （`example.edu` 等保留域名），不对应任何真实机构。

## 数据契约与文档

- [docs/data-contracts.md](docs/data-contracts.md)：工作区布局与全部文件
  Schema（v1.9，含微内核插件契约、空间分类、周期待办、导入分流与
  habits/、clips/）；
- [docs/plugin-guide.md](docs/plugin-guide.md)：插件清单字段、挂载面、
  生命周期 / 网关指令 / 导入钩子与脚手架规范；
- [AGENT_BOOTSTRAP.md](AGENT_BOOTSTRAP.md)：本地 AI Agent 的接线、红线与验收命令。

## 测试与 CI

```bash
python -m unittest discover -s tests -p "test_*.py" -v   # 160 项，全部离线
python tools/check_privacy.py                            # 0 处敏感命中
```

覆盖微内核插件加载、热切换、双模式（纯净底座 / 学习模式）、
导入钩子与桥接契约；CI 在 ubuntu / windows 上分别运行隐私门禁与单元测试
（Python 3.11 / 3.12）；所有网络相关测试使用 `localhost` 本地服务或
`unittest.mock`，不访问外网。

## 可选依赖

主链路零第三方依赖。以下能力按需安装，缺失时自动降级：

| 能力 | 依赖 | 降级行为 |
| --- | --- | --- |
| PDF 速查表 | XeLaTeX（`xelatex`） | 保留旧 PDF，输出 Markdown/TeX |
| 简报 HTML 富文本 | `markdown` | 输出转义 `<pre>` 预览 |
| 图片错题 OCR | `rapidocr_onnxruntime` | 提示手动输入题干 |
| 自然语言指令 / 费曼批改 | 任意标准输入输出 CLI（`workspace.json.llm`） | 返回斜杠指令引导 / 本地规则自检 |
| 视觉转写 | 任意图片转写命令（`workspace.json.vision`） | 回退 OCR 或手动文本 |

## 资产与许可

- `src/web/assets/katex/` 为 vendored 的 KaTeX 官方发行包（MIT License，
  版权归 KaTeX 作者所有），仅用于完全离线的公式渲染；
- 示例内容为原创虚构文本，可自由用于演示与测试。

## 参与贡献

1. 先读 [docs/data-contracts.md](docs/data-contracts.md) 与
   [AGENT_BOOTSTRAP.md](AGENT_BOOTSTRAP.md)；
2. 每个 PR 只做一件事，新增 / 修改字段必须先改契约文档；
3. 提交前必须通过 `unittest` 与 `tools/check_privacy.py`；
4. 严禁提交任何真实机构、账号、Cookie、令牌或私有学习数据。
