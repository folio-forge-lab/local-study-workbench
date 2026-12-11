# FolioForge · local-study-workbench

> 本地优先的开源复习工作台：把课程讲义、知识砖块、题库、日程与公开通知，
> 组织成一个可检索、可调度、可导出、可对话的离线学习工作区。

FolioForge 不绑定任何学校、教学平台、账号或云端服务。它只定义**通用的数据
契约与学习内核**；与具体学校、平台、模型供应商相关的部分，全部通过只读目录、
标准回调或外部适配器接入，真实数据永远留在你自己的机器上。

---

## 为什么是它

- **本地优先**：所有数据都是 `<data_dir>/` 下的普通 JSON / Markdown / SQLite，
  断网可用，随时可备份、可迁移、可用 git 管理。
- **契约先行**：工作区布局与每个文件的 Schema 都写死在
  [docs/data-contracts.md](docs/data-contracts.md)，第三方工具可按契约读写。
- **零模型依赖主链路**：切砖、SRS 调度、速查表、模拟考、监控、ICS、通知与
  网关全部由确定性代码完成；LLM / OCR / 视觉 / 天气只是可失败、可降级的外挂。
- **只读上游**：讲义流水线产出的 `core_output` 与扁平讲义目录只读挂载，
  工作区绝不回写污染上游。
- **可插拔的私有适配器**：需要登录的平台采集、桌面自动化、模型供应商 SDK
  不进入本仓库，由使用者以私有脚本 / 标准回调的方式自行接线。

## 核心功能矩阵

| 模块 | 能力 | 入口 |
| --- | --- | --- |
| 资料入库 | 课程初始化、上游只读扫描、Markdown/JSON 题库导入、SQLite FTS5 检索 | `python -m src.ingest` |
| 知识砖块 | 零模型依赖切砖、跨讲索引、关键词/章节/类型检索、费曼自检钩子 | `python -m src.bricks` |
| 间隔复习 | 三色掌握度、`again/hard/good` SRS 调度、每日冲刺拆包 | `python -m src.bricks sprint/review` |
| 速查表工坊 | 深度安全双栏、LaTeX 净化、固定文件名原子覆盖、薄弱点汇编、无 TeX 降级、PDF 同步 | `python -m src.compendium build` |
| 模拟考 | 按章节/标签抽题、笔试 / OJ 限时、3 级渐进提示、错题本与掌握度联动 | `python -m src.exam` |
| 公开监控 | RSS / GitHub Releases / HTML CSS 选择器、关键词过滤、日期提取、轮询间隔、事件去重、DDL 幂等归并 | `python -m src.watchers` |
| 日程规划 | DDL 增删改查与完成、逾期/24h/7 天分档、RFC 5545 日历导出、Gist 同步、晨间简报 | `python -m src.planner` |
| 多通道通知 | `urgent/normal/digest` 分级队列、去重键防抖、digest 折叠、待确认状态、bark/webhook/telegram/smtp | `python -m src.notifier` |
| 指令网关 | 斜杠指令 + 自然语言确认状态机、本地 `POST /api/bot/command`、Bearer Token | `python -m src.gateway` |
| Web 控制台 | 五标签页（Sprint/Recall、Knowledge Board、Workshop、Mock Exam、Affairs）、离线 KaTeX、隔离问答、图片错题入库 | `python -m src.web` |
| 隐私门禁 | 提交前 / CI 强制扫描，命中只输出打码片段 | `tools/check_privacy.py` |

## 架构与目录

```text
.
├─ src/
│  ├─ common/          原子写、文件锁、工作区解析与上游只读扫描
│  ├─ contracts/       数据契约 dataclass、加载校验与默认值兼容
│  ├─ ingest/          资料入库管线（init-course / import-questions + FTS5）
│  ├─ bricks/          确定性切砖、检索、SRS、费曼/语义钩子
│  ├─ compendium/      速查表编译（净化器、双栏、原子覆盖、同步）
│  ├─ exam/            模拟考组卷、提示、判分联动
│  ├─ watchers/        公开数据源适配器与规则引擎
│  ├─ planner/         DDL 生命周期、ICS 日历、晨间简报
│  ├─ notifier/        分级通知队列与多通道发送器
│  ├─ gateway/         双层指令路由与本地 HTTP 网关
│  └─ web/             五标签页 Web 控制台 + vendored KaTeX
├─ docs/data-contracts.md   工作区布局与全部文件 Schema
├─ examples/
│  ├─ demo_workspace/        完全虚构的示例工作区（calculus-1 / intro-cs）
│  └─ demo_upstream/         虚构上游讲义样例（core_output + flat_dir）
├─ tools/                    隐私门禁与规则样例
├─ tests/                    104 项离线单元测试（localhost / mock）
├─ AGENT_BOOTSTRAP.md        交给本地 AI Agent 的接线与红线说明
└─ README.md
```

工作区布局（详见数据契约 §1）：

```text
<data_dir>/
├─ workspace.json  courses.json  ddls.json
├─ watch_rules.json  watch_events.json  notify_queue.json
├─ calendar.ics  briefs/  state/
└─ courses/<course_slug>/
   ├─ course_meta.json  sessions_index.json  mastery.json
   ├─ bricks/*.bricks.json + bricks_index.json
   ├─ cheatsheets/<slug>_cheatsheet.{md,tex,pdf} + <slug>_weak_pack.*
   ├─ knowledge_map/kp_sources.json
   └─ bank/question_bank.json  wrong_book.json  exams/  kb_fts.sqlite
```

## 5 分钟快速上手

要求：Python 3.11+，无第三方运行时依赖（可选依赖见文末）。

```bash
git clone <your-fork> local-study-workbench
cd local-study-workbench

# 1. 跑一遍离线测试与隐私门禁
python -m unittest discover -s tests -p "test_*.py" -v
python tools/check_privacy.py --rules tools/privacy_patterns.ci.txt

# 2. 直接体验虚构示例（建议先复制到临时目录，避免改动样例）
cp -r examples/demo_workspace /tmp/my-workbench        # Windows 请复制文件夹
python -m src.bricks build --data-dir /tmp/my-workbench --course calculus-1
python -m src.compendium build --data-dir /tmp/my-workbench --course calculus-1 --no-pdf
python -m src.exam paper --data-dir /tmp/my-workbench --course calculus-1 --chapter limits --seed 42
python -m src.planner brief --data-dir /tmp/my-workbench --date 2026-12-11

# 3. 启动五标签页 Web 控制台（默认仅本机）
python -m src.web --data-dir examples/demo_workspace --port 8765
# 打开 http://127.0.0.1:8765/
```

Web 控制台包含五个标签页：

1. **Sprint · Recall**：今日冲刺拆包与到期/未来 7 天复习队列；
2. **Knowledge Board**：砖块看板、逐讲热力图、只读讲义预览；
3. **Workshop**：速查表/薄弱点汇编编译与预览、合订本清单；
4. **Mock Exam**：笔试/OJ 组卷、3 级渐进提示、判分、图片错题入库；
5. **Affairs**：DDL 分档、监控事件、通知队列与安全预览动作。

局域网访问使用 `--lan`（强制 Token）：

```bash
python -m src.web --data-dir /tmp/my-workbench --port 8765 --lan
python -m src.web --data-dir /tmp/my-workbench --print-token   # 查看 Token
```

## HTTP 网关接入示例

网关把同一套指令路由暴露为 `POST /api/bot/command`，供你自己的私有 IM 转发
脚本调用；默认只监听 `127.0.0.1`。

```bash
# 终端 A：启动网关（Token 也可以放在 STUDY_GATEWAY_TOKEN 环境变量里）
python -m src.gateway --data-dir /tmp/my-workbench --serve --port 8766 \
  --token demo-token

# 终端 B：调试一条指令
python -m src.gateway --data-dir /tmp/my-workbench --cmd "/today"

# 终端 B：HTTP 调用
curl -s http://127.0.0.1:8766/api/bot/command \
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
- 支持 `/status`、`/today`、`/brick`、`/mock`、`/ddl`、`/help`；
- 配置 `workspace.json.llm` 后支持自然语言；写操作会进入 60 秒二次确认
  （`state/pending_actions.json`），回复「确认 / 取消」完成多轮交互；
- 未配置 LLM 时，非斜杠输入返回斜杠指令引导，绝不阻断主流程。

## 设计边界：开源通用内核 vs 私有外部适配器

| 层 | 开源通用内核（本仓库） | 私有外部适配器（不进入本仓库） |
| --- | --- | --- |
| 数据与契约 | 工作区布局、全部 Schema、原子写与文件锁 | 个人 `data_dir`、真实课程与学习数据 |
| 讲义入库 | 只读扫描 `core_output` / `flat_dir`、题库导入与 FTS5 | 各校教学网/网盘抓取、下载器与 Cookie 登录 |
| 学习引擎 | 切砖、SRS、速查表、模拟考、错题本 | 个人题库、笔记与考试资料内容 |
| 公开监控 | `rss` / `github_release` / `html_selector` 通用适配器 | 需要登录的私有页面采集脚本 |
| 日程 | DDL、ICS、晨间简报、外部路径/Gist 同步钩子 | 个人日历账号、Gist ID 与真实令牌 |
| 通知 | bark / webhook / telegram / smtp 四通道与队列 | 私有 IM 转发进程、桌面客户端自动化、具体收件人 |
| 指令接入 | 本地 HTTP 网关、Bearer Token、确认状态机 | 外部 IM 机器人托管服务与公网部署 |
| Web | 五标签页控制台、离线 KaTeX、隔离问答 | 反向代理、域名、公网访问控制策略 |
| 增强能力 | 标准 LLM / 视觉 / OCR / 天气回调接口 | 具体模型供应商 SDK、API Key、OCR 安装包 |

### 包含 / 不包含

| 本仓库包含 | 本仓库**不**包含 |
| --- | --- |
| 本地文件组织、契约、检索与 FTS5 | 任何网课平台 / 教务系统爬虫、登录、Cookie 或账号凭据 |
| 确定性切砖、SRS、速查表、模拟考 | 任何真实高校名、校内域名、真实课程号、教师姓名 |
| 公开数据源监控与事件幂等归并 | 需要登录的私有站点抓取 |
| 多通道分级通知（HTTP/SMTP）与本地网关 | 桌面聊天客户端 UI 自动化、窗口操控 |
| 五标签页 Web 控制台与隔离问答 | 真实学习数据、私有账号与云端上传 |
| 可选 LLM / 视觉 / OCR / 天气回调（默认关闭） | 任何内置模型或供应商 SDK |

## 安全与隐私

- **上游只读**：扫描 `core_output` / `flat_dir` 时绝不写入、移动或删除上游文件；
- **本机优先**：网关与 Web 默认绑定 `127.0.0.1`；`--lan` 强制 Token
  （`state/web_token.txt`，`--print-token` 查看），网关支持 Bearer Token；
- **凭证不进仓库**：Gist 令牌只读环境变量 `STUDY_WORKBENCH_GIST_TOKEN` /
  `GITHUB_TOKEN`；通知通道凭证优先读环境变量；
- **隐私门禁**：`tools/check_privacy.py` 在提交前与 CI 强制运行，
  命中只输出「类别 + 打码片段 + 行号」；
- **虚构样例**：`examples/` 中的课程、人名、日期、仓库与域名均为虚构
  （`example.edu` 等保留域名），不对应任何真实机构。

## 数据契约与文档

- [docs/data-contracts.md](docs/data-contracts.md)：工作区布局与全部文件
  Schema（v1.3，含网关端点与 Web 状态文件）；
- [AGENT_BOOTSTRAP.md](AGENT_BOOTSTRAP.md)：本地 AI Agent 的接线、红线与验收命令。

## 测试与 CI

```bash
python -m unittest discover -s tests -p "test_*.py" -v   # 104 项，全部离线
python tools/check_privacy.py                            # 0 处敏感命中
```

CI 在 ubuntu / windows 上分别运行隐私门禁与单元测试（Python 3.11 / 3.12）；
所有网络相关测试使用 `127.0.0.1` 本地服务或 `unittest.mock`，不访问外网。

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
