# FolioForge · 本地个人事务与空间工作台

> 一个装在自己电脑里的**轻量、本地优先的个人事务、资料与插件化工作台**：
> 待办、资料空间、网页监控、通知、灵感剪藏、习惯打卡，以及可选的知识复习与模考，
> 都收在同一个离线界面里。数据就是本机文件，断网可用，随时备份和迁移。

FolioForge 面向日常生活、项目和个人学习，不绑定学校、教学平台、账号或云服务。
首次打开一个空工作区，只会看到「概览 / 空间与资料 / 事务与监控」三个基础标签；
插件默认不随仓库下载，首次启动会弹出「选择你的工作台模块」向导（默认全不勾选），
也可以选择纯净底座；之后随时能在右上角「插件中心 → 插件市场」按需安装。

## 喂给 AI Agent 的一键配置指令

把下面整段话复制给本机任意 AI CLI（Qoder / Codex / Claude Code 等），Agent 会按
[AGENT_BOOTSTRAP.md](AGENT_BOOTSTRAP.md) 完成环境检测、服务启动、插件安装与跨仓对接；
所有软件安装与系统配置改动都会先征得你的同意：

```text
请作为我的本机配置助手，阅读本仓库 README.md 与 AGENT_BOOTSTRAP.md，按步骤完成配置；
安装任何软件或修改系统配置前先征得我的同意，不要执行 git commit / push：
1) 检测 Python 3.11+，在仓库根目录创建 .venv（若不存在），并用该解释器确认主链路可运行
   （主体是标准库、零第三方运行时依赖；缺失的可选增强依赖按需安装）；
2) 启动工作台 Web：python -m src.web --data-dir <我的工作区目录> --port 8765；
   需要指令网关时再启动 python -m src.gateway --data-dir <我的工作区目录> --serve --port 8766；
3) 插件默认不随仓库下载。必须先读取 registry/catalog.json，把每个插件的名称、分类、
   来源（官方 / 社区）与简介逐项展示给我，并明确询问要安装哪些模块；
   禁止未经询问默认全量安装。得到我的选择后再执行：
   python tools/plugin_manager.py install <我选择的 id...> --data-dir <我的工作区目录>
   （或者用 python tools/setup.py --data-dir <我的工作区目录> 走交互向导）；
4) 自动探测同级目录 ../local-study-core：存在则在插件中心点一次 Note Studio 验证唤醒链路；
   不存在就跳过，工作台独立运行不受影响（详见下文「Note Studio 联动」）；
5) 需要扩展新插件时运行 python tools/create_plugin.py <plugin_id> --name "显示名"；
6) 验收：python -m unittest discover -s tests -p "test_*.py" 全部通过，
   python tools/check_privacy.py 0 命中；数据与素材只留在本机，不上传任何内容。
```

## 它适合拿来做什么

- **生活**：旅行清单、读书笔记、证件与说明书、家庭待办，按生活空间收好。
- **项目**：会议记录、参考资料、灵感剪藏、阶段待办与提醒。
- **工作**：公告与网页变动监控、DDL、附件资料和通知队列。
- **学习（可选）**：课程资料放进学习空间；启用 Study Pack 后使用知识砖看板、
  间隔复习、按考型定制的复习模式（笔试 / 抽背翻卡 / 机试靶向 / 独立备考 / 免考）、
  模拟考和速查表。
- **随手记（可选）**：启用 Quick Inbox，把一句话或看到的链接先收进来，
  之后再整理、归档或转存到生活 / 项目空间。

所有数据都保存在工作区目录下的普通 JSON / Markdown / SQLite 文件中。没有云端账号，
也不依赖某个模型供应商；换机器时复制工作区目录即可。

## 默认长什么样

| 标签 | 你可以在里面做什么 |
| --- | --- |
| 概览 | 顶部 KPI 胶囊条 + 响应式双栏驾驶舱：左侧「今日课表 → 近期紧急 DDL」，右侧「复习冲刺 → 近期考试 → 后台健康简报」；启用的插件会把自己的卡片放到这里 |
| 空间与资料 | 新建生活 / 项目 / 工作 / 学习空间，按类型和年份收资料，内嵌预览 PDF / Markdown |
| 事务与监控 | `📋 列表视图`：左待办主区（状态筛选 `未完成/已完成/全部` + 课程 + 类型筛选 `全部类型 / 仅任务 (task) / 仅日程·考试 (event) / 纯考试`，行内显示地点 `location` 与 `时间待定/结束待定` 精度提示，卡片与编辑表单可改 `location`）+ 右吸顶监控侧栏（同步摘要、最新事件、折叠的课表与简报）；`📅 日历视图`：由 calendar_sync 插件挂载周 / 月可视化日历，教学周翻页、课程分色、DDL 与考试分层，并与列表共享课程/类型筛选；另含智能解析、周期课表与 `.ics` 导出 |

顶栏提供**学期切换器**与教学周徽标：冲刺、DDL、热力图、模拟考默认只展示当前
活跃学期；切到历史学期自动进入只读查阅，`搜索` 按钮支持跨学期全局检索。
右上角健康指示器（`系统正常 · N/N`）汇总宿主与已启用插件的动态探针，点击可查看
心跳、状态与运行指标。

右上角「插件中心」分「已安装」与「插件市场」两页：启停、卸载与安装都在这里完成；
插件代码统一安装在 git 忽略的 `plugins/` 目录，停用或卸载只解除挂载、删除代码，
不会删除任何数据。旧工作区升级后，已启用的官方插件会自动从 `registry/bundles/`
补齐代码，无需手工迁移。支持深链直达，例如 `/#spaces`、`/#affairs`、`/#clips`。

旧工作区如果已有知识砖、题库、掌握度或速查表等学习数据，`study_pack` 会在首次
加载时自动启用并补齐安装，平滑迁移；全新空工作区保持干净底座。

## 七款官方插件（按需下载）

主仓库默认不内置插件代码：安装目录 `plugins/` 已被 `.gitignore` 忽略，克隆后为空；
官方插件以安装包形式放在 `registry/bundles/`，目录清单见 `registry/catalog.json`。
首次启动的模块向导、插件市场、CLI 与网关 API 都从同一份清单安装：

| 插件 | 用一句话说 | 日常怎么用 |
| --- | --- | --- |
| **灵感剪藏 Quick Inbox** | 先收进来，再慢慢整理 | 记录一句话或粘贴链接；链接自动尝试补网页标题；支持标签、搜索、归档，并可一键转存成生活 / 项目空间的 Markdown 资料 |
| **习惯打卡 Habit Pulse** | 每天 / 每周的小事，坚持给你看 | 新建习惯、今日打卡、连续天数、本周达成率与最近 8 周热力图 |
| **学习复习 Study Pack** | 把课程内容变成可看板、可复习、可模考的题库 | 知识砖看板、笔记分屏阅读与 FTS5 检索、间隔复习、五档 `review_mode` 定制复习视图、模拟考、速查表；启用后才会出现「看板 / 笔记 / 复习 / 考试」标签 |
| **日历同步 Calendar Sync** | 把周期课表、待办与考试日程同步到手机和电脑的日历 | 生成标准 `.ics` 订阅：GitHub Gist 托管（公网 / 手机通用）、本地令牌 WebCal（局域网）与单次下载；支持合并单源或课表 / 待办分源订阅，课程与待办变更后自动同步；内置可视化周 / 月日历（教学周翻页、课程分色、DDL / 考试分层、点击增改与快速添加待办），并附各平台绑定教程 |
| **资讯聚合 Info Feed** | 把机构 / 院系两级的公告与活动收进一条时间轴 | 订阅树勾选网页 / RSS / 本地推送信源，按标题 / 课程 / 来源 / 摘要搜索；按日期分组的卡片流展示分类、时间地点、报名截止与摘要，支持多源通知入库与「教学网 · 邮件同步」跨源去重合并、按全部 / 未读 / 教学网 / 邮箱筛选、导航未读角标、一键全部已读与一键转为 DDL；提供轻量 `?summary=1` 未读摘要供前台唤醒 / 切网恢复瞬时刷新角标；内置多学期学年校历与「照片转校历」导入窗口，顶部快捷胶囊可进入场所时段网格与实时负载列表，另有只读「投递记录」面板；示例数据完全中性，不绑定任何学校或机构 |
| **多端伴侣 Device Bridge** | 手机、平板扫码访问同一台电脑上的工作台 | 零配置双场景配对：「同一 Wi-Fi 直连」与「外出 5G / 跨网访问」（Cloudflare 临时公网隧道）；本机预检与一键防火墙放行、Tailscale 进阶直连、访问密钥防爆破限流与可配置宽限窗口轮换；PWA 应用壳（仅缓存外壳，不缓存 `/api/*`）、SSE 变更推送与前台唤醒 / 恢复联网瞬时同步；默认关闭，需以 `--lan` 启动 Web 后使用；本机回环免 Token，外部设备必须配对 |
| **斯诺克排名 Snooker Rankings** | 只读看已部署的斯诺克实时排名、赛季末底盘与 2027 大师赛 | 独立「斯诺克」标签：当前正式（T31）/ 下站临时（T35）双口径（自动 + 手动切换）、£0 对账状态、Top 16 / Top 32 与中国选手的升降 / 积分变动 / 赛季末底盘、下一待扣节点与停办 / 更名提醒（沙特大师赛、深圳公开赛）、三大赛 / 2027 大师赛入口卡（标明不计排名积分，可降级）、完整 WST 榜单 HTTPS iframe 内嵌与独立窗口打开；静态 JSON 仅由 8766 网关拉取并缓存 30 分钟（失败回退 stale），默认关闭、停用或断网不影响工作台其它功能。**上游地址不内置**：通过环境变量 `SNOOKER_RANKINGS_BASE_URL` 或工作区 `plugin_data/snooker_rankings/config.json` 的 `base_url` 配置（仅 http/https，末尾斜杠自动规范化）；未配置时返回 `upstream_not_configured` 并优雅提示、不发起请求 |

安装后插件默认关闭（首次向导里勾选的会直接启用），可随时启停。启用后，插件会按需
增加导航标签、首页卡片和网关指令。例如 Quick Inbox 提供 `/clip`、`/clips`，
Habit Pulse 提供 `/habit`，Study Pack 提供 `/brick`、`/mock`；Calendar Sync
则在「事务与监控」页挂载可视化周 / 月日历，提供「日历订阅」快捷入口、
「列表视图 | 日历视图」切换，并在插件中心提供配置面板；Info Feed 增加
「资讯」标签页，两级订阅树与快捷入口均由本地配置驱动，可对接任意组织机构，
并提供 `/feed <标题> | <链接>` 网关指令用于单篇转发入库；Snooker Rankings
增加「斯诺克」只读标签页，静态 JSON 只由 8766 网关拉取并缓存（接口声明
`gateway_only: true`，8765 只做已鉴权转发，手机 / Tailscale 仍只访问 8765）。
插件停用时日历自动降级为内置只读排期，并可一键启用。
接口、数据格式与开发方式见后文和 [docs/plugin-guide.md](docs/plugin-guide.md)。

## 3 分钟快速上手

要求：Python 3.11+；不需要数据库、Node 或前端构建，主链路零第三方运行时依赖。
如需「合订本与资料汇编」的 PDF 合并 / 生成能力，额外安装可选依赖：
`python -m pip install -r requirements.txt`（pypdf + reportlab，零 LaTeX）。
如果 `python` 指向系统应用商店的占位程序，改用 `py -3.11` 或真实解释器绝对路径。

```bash
git clone <your-fork> local-study-workbench
cd local-study-workbench
python -m src.web --data-dir ./my-workbench --port 8765
```

Windows PowerShell 把 `./my-workbench` 换成 `.\my-workbench` 即可。打开
`http://localhost:8765/`，第一次使用建议这样走：

1. **先看演示**：在概览页点「加载演示数据」，空工作区会得到几个虚构的生活空间、
   资料和待办（生活演示）；看完可以一键清空，不会影响你后来自己建的内容。
2. **建自己的空间**：在「空间与资料」点「新建空间」，填名称并选分类：
   生活 / 项目 / 工作 / 学习。分类只用于分组，之后可以按自己的习惯使用。
3. **选择要安装的模块**：首次打开空工作区会弹出「选择你的工作台模块」向导，
   默认全不勾选；勾选后点「下载并启用所选模块」，或选择「暂不下载，进入纯净底座」。
   之后可在「插件中心 → 插件市场」随时安装、启停或卸载。
   命令行等价物：`python tools/setup.py --data-dir ./my-workbench`。
   同一个向导还会询问「是否启用自然语言 AI 助手」，三选一：暂不启用（零依赖纯指令）/
   接入 HTTP API（云端兼容接口或本地 Ollama）/ 接入本机 CLI 命令；填完参数可先
   「测试连接」再保存，之后也能在右上角「设置 → AI 助手」里随时修改。AI 助手输入区
   支持按钮多选、拖拽与 `Ctrl+V` 粘贴图片/文件；通过私有邮件钩子（外部 Bot 桥接
   自动注入 `STUDY_WORKBENCH_MAIL_HOOK`）可在对话中
   生成带附件的可编辑 `MailDraftCard` 邮件草稿并确认发送，正文提到「附件」但附件为空
   时禁用发送并高亮提示。
4. **唤醒 Note Studio（可选）**：在空间卡片或「插件中心」点 Note Studio。
   首次使用需另行安装 `local-study-core`；服务默认在本机 8768 端口启动，
   生成完成后可以把讲义推回当前空间。没安装时界面会给出安装提示，不影响主工作台。
5. **生成桌面快捷方式（可选）**：`python -m src.common.desktop_shortcut --data-dir ./my-workbench`
   会在当前用户桌面生成跨平台快捷方式（Windows 用 `pythonw.exe` 启动，不会闪出黑色
   命令行窗口）；之后双击图标即可自动探活、按需拉起 Web / Gateway 并打开工作台。

只想先看看界面也可以：演示数据和「添加待办」足以走完第一圈。按 `Ctrl+C` 停止 Web
服务。开发者跑测试与隐私门禁见文末「测试与 CI」。

## 运行预期与重启恢复（Runtime Expectations & Restart Recovery）

### 本地优先运行预期：开机常驻，休眠暂停

本工作台是 **Local-first**（本地优先）架构：后台定时调度、内置网页监控、
`calendar_sync` 自动同步与外部消息网关都只在本机进程存活时运行，且要求设备
处于开机、未休眠状态。

- 设备关机或休眠期间，所有本地数据与配置完全保留，只是暂停定时轮询与推送；
  下次唤醒或开机后自动恢复。
- 日常轻度使用：直接装在主力笔记本上，配合开机自启即可。
- 需要 24 小时全天候推送：建议部署在常开的迷你主机、NAS 或轻量 Linux 服务器上，
  避免笔记本合盖休眠导致轮询与日历订阅中断。

### 重启后免重绑与快速恢复

知识库数据、插件配置、本地 WebCal 订阅令牌与 Gist 凭证都持久化保存在本地
数据目录（`--data-dir`）中；**重启电脑后无需重新绑定任何账号，也无需重新生成
订阅令牌**，WebCal 链接与 Gist 订阅链接保持有效。

推荐方式：在初始化向导或系统服务（Windows 任务计划程序 / macOS `launchd` /
Linux `systemd`）中配置开机 / 登录自启；重启后 Web 与 Gateway 进程会自动拉起，
浏览器直接打开 `http://localhost:8765/` 即可继续使用。

未配置自启时（手动方式），重新执行两条启动命令即可立即恢复，数据目录不变：

```bash
# 终端 A：Web 控制台（8765）
python -m src.web --data-dir ./my-workbench --port 8765

# 终端 B：指令 / 导入网关（8766；需要时再启动）
python -m src.gateway --data-dir ./my-workbench --serve --port 8766
```

也可以先生成桌面快捷方式：`python -m src.common.desktop_shortcut --data-dir ./my-workbench`
（支持 `--name` / `--web-port` / `--gateway-port`）。双击快捷方式时，启动器会先探测
本机 Web 与网关；只有未在线时才在后台无窗口拉起缺失进程，已在运行的服务不会被重复启动。

### 桌面端连接器提示（进阶）

如果你通过网关自行接入了依赖桌面图形界面的第三方自动化连接器（例如桌面端
即时通讯的 RPA 桥接脚本），设备重启后需要先手动登录对应的桌面客户端，并保持
桌面会话处于解锁状态，外部消息通道才能恢复收发；这类连接器不属于开源内核，
其登录态与窗口自动化由你自行维护。

## 为什么值得用

- **数据是自己的**：普通文件放在本机，断网可用，备份就是复制目录。
- **一个底座，多个场景**：生活、项目、工作、学习共用同一套空间和事务模型，
  不需要为每类事情换一个 App。
- **插件按需打开**：剪藏、习惯、学习复习都是可插拔的；停用不删数据。
- **增强能力可失败、可降级**：模型、OCR、视觉等外挂默认关闭，主链路不依赖它们。
- **上游只读**：外部笔记流水线的产物只读接入，工作台不会回写污染源目录。

## 核心能力

### 宿主底座

| 模块 | 能力 | 入口 |
| --- | --- | --- |
| 空间与资料 | 生活 / 项目 / 工作 / 学习分类、资料手风琴、PDF / Markdown 抽屉预览、Note Studio 入口 | `src/web/` |
| 学期与教学周 | `semesters.json` 顶层学期维度、活跃学期 / 历史学期只读切换、开学日期与 `第 X 教学周` | `src/common/semesters.py` |
| 事务与监控 | DDL 生命周期、**周期性琐事自动顺延**、300 秒智能解析、晨间简报、网页变动监控、通知队列、外部同步摘要、`.ics` 导出 | `src/planner/`、`src/watchers/`、`src/notifier/` |
| 周期课表 | 学期分桶的每周固定课程、教学周 / 日期展开、RRULE 与 JSON / ICS 导入，今日课表高亮 | `src/common/timetable.py` |
| 健康监控 | 2 项宿主底座探针 + 已启用插件动态探针 + 外部连接器 TTL 探针，心跳与指标聚合 | `src/plugins/health.py` |
| 后台守护心跳看板 | 只读聚合外部守护脚本写入的 `state/daemon_heartbeats.json`，按 `next_expected_interval_sec × 2` 计算 `healthy / stale / error`；文件缺失或字段残缺时优雅降级；「设置」弹窗与「系统健康监控」抽屉提供紧凑状态卡片，并在前台唤醒 / 恢复联网时自动刷新 | `src/web/daemon_heartbeats.py`、`src/web/page.py`、`GET /api/daemons/heartbeats` |
| 考前速查 / 薄弱点卡片 | 只读解析与工作区同级的 `state/exam_weakness_summary.json`（可用 `WORKBENCH_EXAM_WEAKNESS_SUMMARY_FILE` 覆盖），按科目展示 Top 薄弱知识点、错误频次徽标、正确率、一行核心公式 / 避坑摘要与最近练习时间；首页卡片可折叠并支持按科目切换筛选，窄屏单列布局，`createForegroundSync` 前台同步时顺带刷新；文件缺失/无数据时返回 200 `available:false` 并显示空态 | `src/web/weakness_summary.py`、`src/web/page.py`、`GET /api/study/weakness_summary` |
| 引导与演示 | 三步上手卡、生活与项目演示数据、首空间创建、Study Pack 一键启用 | `src/onboarding/` |
| 指令网关 | 斜杠指令 + 多轮对话 Agent（chat / tool / confirm）、`POST /api/bot/command`、Bearer Token | `src/gateway/` |
| 网页助手附件与邮件草稿 | `POST /api/assistant/attachments` 多文件上传（本地临时目录 + 缩略图预览 URL）、`/api/chat` 与 `/api/bot/command` 接收 `attachment_ids` 并传给多模态 LLM、`/api/assistant/mail_draft/{confirm\|update\|cancel}` 复用 `MailDraftManager` 钩子（`STUDY_WORKBENCH_MAIL_HOOK`）与空附件硬拦截；前端 `MailDraftCard` 可编辑收件人/主题/正文/附件并做发送前防呆校验 | `src/gateway/assistant.py`、`src/gateway/agent.py`、`src/web/page.py` |
| 微内核 | 插件清单发现、状态持久化、热切换、生命周期钩子、导入钩子 | `src/plugins/` |
| 隐私门禁 | 提交前 / CI 强制扫描，命中只输出打码片段 | `tools/check_privacy.py` |

### Study Pack 插件（官方包源 `registry/bundles/study_pack/`）

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 知识砖看板 | 零模型依赖切砖、两级课程 / 讲次热力图、跨讲索引与检索 | `python -m src.bricks`（转发层） |
| 笔记栏目 | 课程星标、置顶讲次、统一讲次列表 + PDF 优先的 Markdown/PDF 分屏阅读、FTS5 全文检索；右侧阅读器可一键收起目录，并支持 `⛶ 全屏阅读` 沉浸层（100vw×100vh、上一篇/下一篇、浏览器原生全屏、Esc 退出） | `/api/notes` |
| 间隔复习 | 三色掌握度、`again/hard/good` SRS、每日冲刺 | `python -m src.bricks sprint/review` |
| 复习模式 `review_mode` | 五档按考型定制视图：`written`（笔试主线：章节真题 / 推导模考、错题砖、CheatSheet 与合订本入口，Recall 辅助）、`memorization`（前置 Recall 熟 / 模糊 / 生分布与薄弱抽背）、`coding`（机试靶向看板：T1–T4 限时模考、薄弱靶向模拟、复用 OJ 三步提示与可选 `knowledge_map/oj_pool.json` 完整题池导出、题型矩阵独立 AC / 看提示 AC / 待重敲、WA/TLE/RE 根因标签、模板速查与 pitfall 砖）、`independent`（独立考前卡片：倒计时 + 可编辑自主清单 + 资料直达，不展示知识砖掌握度）、`none`（免考空间：从复习栏 / 倒计时 / 总进度分母隐藏，保留合订本与全文检索）。缺省按数据兜底（有考试→`written`，无考试→`none`）；可在 `courses.json`、`course_meta.json`、工作区 `state/review_mode_overrides.json` 或复习页下拉手工覆盖 | `GET /api/review_modes`、`GET /api/coding_board?course=`、动作 `review.mode` |
| 模拟考 | 按章节 / 标签抽题、笔试 / OJ（机试空间复用 `knowledge_map/kp_sources.json` 的 OJ 旁挂三级提示与可选的 `knowledge_map/oj_pool.json` 完整题池导出，缺失时回退旁挂；T1–T4 分档）、3 级提示、错题本 / 机试题型状态联动 | `python -m src.exam` |
| 速查表 | 安全双栏、LaTeX 净化、固定文件名原子覆盖、弱项汇编 | `python -m src.compendium` |
| 合订本与资料汇编 | 「笔记」栏置顶专区：完整合订本（靛蓝）/ 精简速查表（琥珀）/ 背诵讲义汇编（青绿）语义分色卡片，展示页数、大小与更新时间，支持分屏 PDF 预览、页码跳转、卡片快捷全屏阅读、新标签页与删除自建条目；无 PDF 的讲次回退 Markdown 时会自动折叠文首采集信息 | 「笔记」标签页 |
| 一键合订 | 勾选并排序当前课程的单讲 PDF 或已上传资料，合并为单一 PDF 并自动写入可点击目录书签；或按讲次范围与红 / 黄掌握状态精选知识砖生成考前汇编（pypdf + reportlab，零 LaTeX） | `POST /api/compendiums/bind`、`POST /api/compendiums/build` |
| 本地上传 | 网页端直接上传 `.pdf`（≤ 64 MB），自动读取页数并登记到顶部专区 | `POST /api/compendiums/upload` |
| 导入钩子 | `bricks` 只存档；`questions` 合并题库并重建 FTS | `POST /api/v1/import/bundle` |

> `src/bricks` / `src/exam` / `src/compendium` 只是兼容转发层，
> 核心实现与路由注册完全位于插件内，旧脚本导入路径保持不变。

### Habit Pulse 插件（官方包源 `registry/bundles/habit_pulse/`）

纯生活场景的习惯打卡插件（默认关闭，插件中心一键开启）：

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 今日打卡 | 每日 / 每周习惯，一键打卡、同日防重复 | `GET/POST /api/habits` |
| 连续天数 | daily 按自然日、weekly 按 ISO 周的 Streak | 概览卡片 / 习惯标签页 |
| 周达成率与热力图 | 本周达成率、最近 8 周完成热力图 | 「习惯」标签页 |
| 网关指令 | `/habit [list\|new\|done\|stats]` | `POST /api/bot/command` |
| 独立存储 | `<工作区>/habits/habits.json`，停用不删数据 | `habits/` |

### Quick Inbox 插件（官方包源 `registry/bundles/quick_inbox/`）

灵感剪藏：随手记录文本想法或网页链接，本地整理后转存为空间资料
（默认关闭，插件中心一键开启）：

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 快速记录 | 文本想法 / http(s) 链接；链接在后台轻量抓取标题，超时或离线保留原链接 | `GET/POST /api/clips` |
| 整理 | 关键词 / 标签检索、归档与恢复、最近 3 条概览卡片 | 「剪藏」标签页 |
| 转存 | 一键写成 life / project 空间的 Markdown 资料 | `POST /api/clips/save-to-space` |
| 网关指令 | `/clip <内容或链接>`、`/clips` | `POST /api/bot/command` |
| 独立存储 | `<工作区>/clips/clips.json`，停用不删数据 | `clips/` |

### Calendar Sync 插件（官方包源 `registry/bundles/calendar_sync/`）

跨平台日历订阅与可视化日历：把周期课表、待办与考试日程同步到手机和电脑，
并在「事务与监控」内嵌分色周 / 月视图（默认关闭，插件中心一键开启）：

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 多模式订阅 | GitHub Secret Gist 托管、本地令牌 WebCal（支持重置令牌）与单次 `.ics` 下载；合并单源或课表 / 待办分源订阅，DDL 变更后自动重建订阅文件 | `GET /api/plugins/calendar_sync/feed.ics`、`GET/POST /api/plugins/calendar_sync/config`、`POST /api/plugins/calendar_sync/sync`、`POST /api/plugins/calendar_sync/token/reset`、`GET /api/plugins/calendar_sync/calendar.ics` |
| 可视化日历 | 「事务与监控 → 日历视图」：教学周翻页、实时时间线与非本周置灰预览的分色周视图，以及按自然月展示课程 / 待办 / 考试的月视图；点击浮层完成或恢复 DDL、修改截止日期，空白日期格快速添加待办 | `GET /api/plugins/calendar_sync/grid`、`web/calendar.js` |
| 事件驱动同步 | 监听宿主 `ddl.added` / `ddl.updated` / `ddl.completed` / `ddl.deleted` / `timetable.updated` 事件，防抖重建 `.ics`，并推送已启用的 Gist 目标 | `plugin.on_host_event`（宿主事件广播） |
| 跨平台教程 | 配置面板内嵌 iPhone / iPad、Mac、Google 日历与 Outlook / 通用客户端绑定步骤 | 「日历订阅」→「绑定教程」 |
| 独立存储 | `<工作区>/plugin_data/calendar_sync/`：`config.json`、`state.json` 与生成的 `schedule.ics` / `timetable.ics`；停用只停同步，不删配置 | `plugin_data/calendar_sync/` |

### Info Feed 插件（官方包源 `registry/bundles/info_feed/`）

机构 / 院系两级的资讯与公告聚合：把网页、RSS 与本地推送统一成按日期分组的时间轴，
可一键写入待办、收纳已阅、查看多学期学年校历与场所快捷子视图（默认关闭，
插件中心一键开启；完全与学校 / 机构无关）：

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 两级订阅树 | `groups → sources` 结构（`web` / `rss` / `local_push`），首次从 `feed_catalog.example.json` 初始化；订阅勾选实时持久化，并显示各分组已订阅数与信源近期条数；顶部「信源已订阅 X/Y」徽章可点击直达订阅管理，已订阅明细置顶并支持快速取消 | `GET /api/info_feed`、`POST /api/info_feed/subscriptions` |
| 时间轴卡片 | 按「今天 / 明天 / MM月DD日 周X」分组；展示来源徽章（教学网 / 邮箱 / 教学网 · 邮件同步）、类型徽章（公告 / 考试 / 考试范围 / 作业等，透传后端 `kind_label`）、分类、所属课程、发布时间、`要报名`、时间地点、时间段（`event_time` + `event_end` 合并展示如 `12-31 08:30–10:30`，不退回单点「截止」）、截止、时间精度与完整摘要（保留换行）；附「标为已读 / 标为未读」「一键转为 DDL」「打开原链接」，合并卡片保留原网页链接与邮件摘要 / 原文；`GET /api/info_feed` 每条记录只读暴露 `id`、`title`、`due_at`、`deadline`、`event_time`、`event_end`、`time_precision`、`kind`、`kind_label` 与 `read` 状态 | 「资讯」标签页 |
| 多源通知入库 | `POST /api/info_feed/notify` 接收外部 Bot 的通知卡片：按「规范化课程名 / 课程 ID + 规范化标题（去前后缀）+ 两天近似时间窗口」生成 `dedup_key` 幂等入库；同一门课同一份作业 / 公告的教学网与邮箱双源自动合并为同一张卡片（来源标签变为「教学网 · 邮件同步」，未读只计 1 次）；`tier=action` 的强行动类自动按截止时间写入待办并在首页 DDL 卡片带「通知入库」角标（考试信息带起止时间段时写 `kind=event` 与 `start_at`/`due`，不再用「明日 23:59」兜底；任何走兜底的时间 `time_precision=fallback`，绝不标 `exact`），命题范围 / 考试范围 / 复习范围 / 考试大纲等无明确时间通知归 `kind=exam_scope` + `tier=info` 只沉淀资讯流、不建 DDL、不进 `.ics`，`tier=system` 忽略不进学习通知流 | `POST /api/info_feed/notify` |
| 未读角标与筛选 | 导航「资讯」标签与资讯页「全部 / 未读 / 教学网 / 邮箱」分段筛选均展示未读角标；顶部计数含 `未读 X 条` 与「一键全部已读」；已阅条目收进 `state/feed_read.json`，增量同步 / 跨源合并不会重置已阅状态；`GET /api/info_feed?summary=1` 返回轻量未读计数与最近 5 条未读摘要，供回归前台 / 恢复联网时刷新角标（页面若正打开「资讯」标签则同步重载） | `GET /api/info_feed?filter=&q=&show_read=&channel=&unread=`、`GET /api/info_feed?summary=1`、`POST /api/info_feed/read`、`POST /api/info_feed/read-all` |
| 已阅收纳 | 「标为已读 / 标为未读」即时写入 `state/feed_read.json`；筛选「未读」仅显示未读条目，切到「全部」或「教学网 / 邮箱」可查看历史已阅条目；增量同步不会重置已阅状态 | `POST /api/info_feed/read` |
| 学年校历 | 顶部「校历 / 周期视图」打开完整学年面板：学年标题 + 当前周横幅、按学期展示开学 / 教学周卡片网格（每周一日期、本周高亮）/ 停课 / 照常上课 / 考试周 / 寒暑假；支持多学期 | `GET /api/info_feed/academic-calendar` |
| 照片转校历 | 校历面板右上角「导入 / 照片转校历」：图片选择或 `Ctrl+V` 粘贴预览；配置本地视觉 / OCR 钩子时可直接识别，未配置时给出友好提示；内置「复制校历识别提示词（含 JSON Schema）」与「粘贴 JSON 生成预览」，确认后「保存并应用」；手动导入优先级高于自动同步，避免被定时同步误覆盖 | `POST /api/info_feed/academic-calendar`、`POST /api/info_feed/academic-calendar/parse-image` |
| 快捷子视图 | 顶部快捷胶囊可进入两种通用子视图（带 `< 返回资讯` 面包屑与更新时间）：`slot_grid` 场所时段网格（区域下拉、7 日日期栏、1–N 时段网格、当前时段蓝色高亮、单一可配置筛选框，文案与 `now/rest` 语义由数据侧下发）与 `occupancy_list` 场所实时负载（日期栏、筛选面板、状态卡片与人数 / 容量进度条）；支持可选本地 webhook 按需刷新（60 秒冷却） | `GET/POST /api/info_feed/widgets/<widget_id>`、`POST /api/info_feed/widgets/<widget_id>/refresh` |
| 投递记录 | 顶部快捷栏内置「投递记录」只读面板：展示外部 Bot 推送的 `总记录 / 待发 / 已发 / 丢弃` 状态胶囊与最近投递卡片（来源、时间、标题、详情），`dropped` 高亮并显示原因，便于排障 | `GET/POST /api/info_feed/delivery-queue` |
| 一键加待办 | 经 `host_api.add_ddl` 写入工作台待办（标题、起止/截止、`kind`、`time_precision`、完整摘要、原文链接、课程），并广播 `ddl.added` 联动日历订阅；写入后按钮变为「已转 DDL」并持久化去重；若工作台已有同课程 / 标题 / 截止的待办则直接关联不重复创建 | `POST /api/info_feed/add-ddl` |
| 待办时间段与关联资料 | 待办卡片同时有 `start_at`/`due` 时显示 `MM-DD HH:MM–HH:MM`（跨日 `MM-DD HH:MM–MM-DD HH:MM`）；详情透传 `kind`、`time_precision` 中文标签（`exact` / `date_only` / `period` / `fallback`）与独立可选 `location`（地点/考场；兼容回退 `place`），非 `exact` 时在列表时间旁标注 `时间待定` / `结束待定`；列表卡片、展开元数据网格与「编辑」表单均展示并支持修改 `location`；「关联资料」按总复习 / CheatSheet / 真题 / 习题 / 复习 / 最新讲义优先级选取并限制条数，考试 / 命题范围类最多 4 份并默认折叠，不再按最早日期平铺全部讲义 | `GET /api/affairs`、事务与监控 |
| 本地同步 | 外部脚本可整体更新目录（分组 / 信源 / quick_links）或推送条目（按 id 合并或替换）；目录同步保留已启用的 `notify` 通知分组并为新增默认信源自动订阅；`quick_links` 新增 `widget` 类型（`widget_id` 指向快捷视图） | `POST /api/info_feed/catalog`、`POST /api/info_feed/sync` |
| 微信 / 网关 | `/feed <标题> \| <链接>` 把单篇转发写入第一条 `local_push` 信源，重复条目按 id 去重 | `POST /api/bot/command` |
| 独立存储 | `<工作区>/state/feed_catalog.json`、`feed_items.json`、`feed_subscriptions.json`、`feed_added.json`、`feed_read.json`、`academic_calendar.json`、`delivery_queue.json`、`feed_widgets/`；停用不删数据 | `state/` |

插件通过可选钩子 `nav_badge(workspace_root) -> {<tab_id>: 未读数}` 向宿主导航标签提供未读角标；
前端脚本可调用 `FolioForge.setTabBadge(tabId, count)` 在已读 / 全部已读后即时刷新。

数据契约与字段说明见 [docs/data-contracts.md](docs/data-contracts.md) §7.8。

### Device Bridge 插件（官方包源 `registry/bundles/device_bridge/`）

手机 / 平板局域网伴侣，默认关闭；只在显式 `--lan` 的本机部署中启用：

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 双场景配对 | 设置面板分「同一 Wi-Fi 直连」与「外出 5G / 跨网访问」两个标签；默认只展示活跃物理网卡的局域网地址；检测到 `100.64.0.0/10` 时额外提供 Tailscale 进阶直连；固定域名隧道配置后自动展示固定域名入口并跳过临时隧道 | 「插件中心 → 多端伴侣 → 配置」 |
| 顶栏配对入口 | 顶部导航栏紧邻系统健康状态指示器固定显示「手机访问 / 配对码」按钮（桌面宽屏显示完整文案，窄屏/移动端折叠为「配对码」图标按钮，均不隐藏）；点击弹出独立的「手机访问 / 配对码」模态框，展示多链路二维码、各链路实时状态（在线 / 429 限流 / 需配对 / 不可达）、一键复制链接与通道绑定码，不依赖也不混淆「系统健康监控」抽屉 | 顶栏 `#pairing-toggle` → `openPairingModal()` |
| 网卡发现 | 枚举活跃局域网 IPv4 与 Tailscale 地址，过滤 loopback / APIPA / Docker / WSL / Hyper-V / VMware 等虚拟网卡，优先默认出口地址；`?address=` 可指定要生成二维码的地址 | `GET /api/device_bridge/network`（仅本机） |
| 扫码配对 | 内联 SVG 二维码编码 `http://<IP>:8765/?token=...&bridge=<多链路清单>`；仍兼容旧版单 URL 配对码（无 `bridge` 参数时仅使用当前地址），配对页写入安全 Cookie 并自动清除地址栏 Token/清单参数；设置面板同步完整渲染二维码与「生成通道绑定码」按钮 | 同上 |
| 配对防爆破 | 同一来源 15 分钟内连续鉴权校验失败达到 5 次即锁定 15 分钟，锁定期间返回 HTTP 429 并附带 `Retry-After`；直连本机回环默认豁免（不计数），经本机反向代理 / 公网隧道转发时按 `CF-Connecting-IP` / `X-Forwarded-For` 的真实来源 IP 计数；校验成功后清零连续失败计数；公共 GET 订阅源自带 Token 的 `?token=` 不误计 | `src/web/auth_guard.py`、`src/web/server.py` |
| 多链路无感重连 | `GET /api/bridge/ping` 与配对二维码 payload 返回按优先级排序的 `endpoints[]`：`lan`（priority 1，局域网 IP:8765）→ `mesh`（priority 2，`100.64.0.0/10` 组网/Tailscale）→ `tunnel_named`（priority 3，固定域名隧道，读取 `WORKBENCH_TUNNEL_NAMED` 进程环境变量 / 本地未入库 `.env` / `state/device_bridge/config.json` 或 `named_tunnel.json` / `workspace.json`，高于 `tunnel_quick` 的 priority 4）→ `tunnel_quick`（当前临时隧道，重启后自动刷新）；前端 `BridgeRouter` 持久化清单，每 180ms 交错竞速（Promise.any）抢占首个健康节点 | `GET /api/bridge/ping`、`/assets/bridge-router.js` |
| 固定域名隧道优先 | 检测到 `WORKBENCH_TUNNEL_NAMED`（或本地 state 配置）为有效 HTTPS 地址时，`/api/bridge/ping` 返回 `quick_tunnel_suppressed: true` 并注入 `tunnel_named` 端点；`/api/device-bridge/tunnel/start` 默认跳过 trycloudflare 临时隧道自动拉起（若已有运行中的临时隧道会停掉），避免触发 429 限流并节省后台进程；仅未配置有效 HTTPS 固定域名时才允许手动拉起 quick tunnel | `plugins/device_bridge/plugin.py` |
| 链路熔断与离线 Outbox | 429 冷却 120 秒，连续超时按 `min(60s, 5s × 失败次数)` 退避并自动切换次优链路；非幂等写操作自动携带 `Idempotency-Key`（服务端 10 分钟幂等重放缓存防重）；全部链路不可达时快捷记录/标记已读等写操作进入 IndexedDB Outbox，提示「已离线暂存」，恢复后按序回放；切回前台或联网瞬间重置熔断并拉取增量数据 | `src/web/bridge_router.js`、`src/web/page.py` |
| 前台唤醒瞬时同步 | 全局生命周期监听 `document` 的 `visibilitychange`（`visible`）与 `window` 的 `online`，采用 4 秒前缘防抖（首次立即触发，突发切屏 / 切网合并为一次尾随同步）；立即并行触发轻量健康探针 `GET /api/health`、`GET /api/info_feed?summary=1` 未读角标 / 最新未读拉取、`GET /api/daemons/heartbeats` 守护心跳刷新、`GET /api/study/weakness_summary` 考前速查卡片刷新，以及 `BridgeRouter` 熔断复位、Outbox 回放与 SSE 重连 | `src/web/bridge_router.js`（`createForegroundSync`）、`src/web/page.py` |
| 移动端首屏极速加载 | 公网 HTTPS 域名（如 `*.ts.net`）加载时将 `window.location.origin` 锁定为唯一首选链路并立即激活，跳过局域网与 `100.64.0.0/10` 前置探测；仅当前 origin 网络级失败时才并行竞速备用链路（单链路 1200ms）；HTTP 401/403/429 与网络故障隔离，不计入熔断；首页 localStorage 快照（`/api/today` 今日概览 / 课表 / 紧急 DDL / 资讯未读 / 守护心跳 / 考前速查）在页面脚本顶层同步水合 0ms 渲染；`@media (max-width:768px)` 纯 CSS 首帧隐藏桌面顶栏模块导航并显示底部导航；`Promise.allSettled` 完全并行刷新健康 / 资讯 / 心跳 / 薄弱点 / 今日聚合接口；Service Worker 导航 Cache-First + 后台静默更新（`folioforge-shell-v18`）；后端文本响应 >1KB 自动 Gzip；薄弱点空态只显示一次 | `src/web/bridge_router.js`、`src/web/page.py`、`src/web/server.py`、`registry/bundles/device_bridge/plugin.py` |
| 离线自诊断 | Service Worker 拦截离线导航并展示可视化诊断卡片：区分「局域网/Tailscale 未通（检查手机代理是否将 100.64.0.0/10 设为直连）」「公网隧道触发 429 限流」「PC 服务未启动/已休眠」，并显示每条链路探测结果与待回放队列条数 | `/sw.js`（缓存 `/offline-diag`） |
| 临时公网隧道 | 仅在未配置有效 HTTPS 固定域名隧道时手动开启 Cloudflare Quick Tunnel（`cloudflared tunnel --url http://127.0.0.1:8765 --protocol http2 --edge-ip-version 4`）；启动前用 `--version` 校验缓存二进制，失效时自动删除重下；下载与子进程自动读取 `HTTPS_PROXY`/`HTTP_PROXY` 或 Windows 当前用户系统代理；解析 `https://*.trycloudflare.com` 并生成带 Token 的二维码；失败时透传最后 5 行 stderr 日志；30 分钟无设备心跳自动关闭，Web 进程退出回收子进程；配置了 `WORKBENCH_TUNNEL_NAMED`（有效 HTTPS）时自动跳过拉起 | `POST /api/device-bridge/tunnel/start|stop`、`GET /api/device-bridge/tunnel/status`（仅本机） |
| 访问预检 | 检测 8765 是否已绑定局域网、当前活动网络的 Windows 网络类别（Private/Public）与防火墙是否放行当前子网和 Tailscale 到 8765/8766；黄色横幅提供「一键放行」 | `GET /api/device-bridge/preflight`、`POST /api/device-bridge/fix-firewall`（仅本机） |
| 访问密钥轮换 | 「轮换访问密钥」生成新的 `state/web_token.txt`；支持立即失效（默认，`grace_seconds=0`）或 60 / 300 / 900 秒宽限窗口（API 接受 `0–3600`，也可用 `WORKBENCH_TOKEN_ROTATION_GRACE_SEC` 设定默认值）。旧 Token 只把 SHA-256 哈希与截止时间写入 `state/web_token_rotation.json`（不保存明文）；宽限期内旧 Token 仍可通过鉴权并返回 `X-Token-Grace-Active` / `X-Token-Grace-Until`，到期后旧 Cookie / 链接自动失效，已配对设备需重新扫码或输入新配对码；本机回环不受影响 | `POST /api/device_bridge/rotate-token`（仅本机回环，body `{"grace_seconds": 0}`） |
| PWA 应用壳 | 提供 Manifest、图标与版本化 Service Worker；仅缓存应用壳/静态资源，`/api/*` 直接走网络；只在安全上下文注册 | `/manifest.webmanifest`、`/sw.js` |
| SSE 联动 | 推送 `ddl_changed` / `chat_changed` / `delivery_changed` / `notify_changed` 与每 15 秒 `heartbeat` 心跳帧；2 秒轮询文件签名，最多 8 个连接；前端超过 22 秒未收到心跳自动降级为 3s→10s 自适应短轮询，并在后台异步探测 SSE 恢复；插件停用后不再建立连接 | `GET /api/device_bridge/events` |
| 状态隔离 | 手机/平板自动生成 `client_id`，AI 会话为 `web:<client_id>`；`pending_actions` 按会话哈希分文件，避免多端互相确认 | `src/web/page.py`、`src/gateway/router.py` |

> 单端口边界：临时隧道只公开 **8765**。手机/平板所需的页面、业务 API 与 SSE
> 均由 8765 承载；8766 网关保持本机回环，仅「访问预检 / 一键放行」两个管理
> 接口由 8765 在本机请求时内部转发到 8766。这样避免隧道下的 CORS 与混合内容。

插件开发与脚手架见 [docs/plugin-guide.md](docs/plugin-guide.md)；
`python tools/create_plugin.py <plugin_id>` 可一键生成同类插件骨架。

## 插件分发与插件市场

插件基于同一份目录清单 `registry/catalog.json` 分发，支持三类来源：

| `source_type` | 字段 | 说明 |
| --- | --- | --- |
| `official` | `bundle_path` | 官方安装包，随仓库放在 `registry/bundles/`，`verified: true` |
| `github` | `repo_url` / `ref` / `subdir` | 第三方 GitHub 仓库归档（默认 `main`，可指定分支与子目录） |
| `zip` | `url` / 可选 `sha256` | 第三方 ZIP 地址；`verified` 恒为 `false` |

两条命令行入口：

```bash
python tools/setup.py --data-dir ./my-workbench      # 初始化向导：默认全不勾选
python tools/plugin_manager.py list                  # 查看清单与本地安装状态
python tools/plugin_manager.py install study_pack quick_inbox --data-dir ./my-workbench
python tools/plugin_manager.py install-url https://github.com/<owner>/<repo> --ref main
python tools/plugin_manager.py install-dir ./my-local-plugin --data-dir ./my-workbench
python tools/plugin_manager.py uninstall habit_pulse --data-dir ./my-workbench
```

`install-url` 同时接受 GitHub 公开仓库、私有仓库归档地址与普通 ZIP 地址
（私有仓库可用环境变量 `FOLIOFORGE_PLUGIN_TOKEN` 提供只读令牌）；
`install-dir` 用于本地开发目录挂载。两者都会先校验 `plugin.json`、拦截路径穿越，
并执行 `host_api` 主 / 次版本兼容检查，通过后才原子移入 `plugins/<id>/`。

如果想把**本机私有插件**放在工作区里（不进入公开仓库），可在
`workspace.json` 声明：

```json
"plugins": { "extra_dirs": ["private_plugins"] }
```

附加目录解析为工作区内的相对路径（绝对路径与 `..` 越界一律忽略），
与主 `plugins/` 目录合并；同 id 时主目录优先。私有插件同样支持
`gateway_commands`（可标 `"write": false` 表示只读工具），会出现在
`GET /api/bot/commands` 与 Agent 工具清单里。

Web 侧提供同一套能力的 HTTP 接口（Web 8765 与网关 8766 均可用）：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/v1/plugins/catalog` | 目录清单 + 本地安装状态 + 加载健康状态 |
| POST | `/api/v1/plugins/install` | `ids` 批量安装，或 `repo_url` / `ref` / `subdir` 仓库安装 |
| POST | `/api/v1/plugins/uninstall` | 卸载插件代码（保留全部用户数据） |
| GET | `/api/v1/setup/status` | 初始化状态与是否需要首启向导 |
| POST | `/api/v1/setup/complete` | 记录“已安装所选”或“仅纯净底座” |
| GET | `/api/semesters` | 学期注册表、活跃学期与教学周 |
| POST | `/api/semesters/active` | 切换活跃学期 |
| POST | `/api/semesters/register` | 登记新学期的名称 / 开学日期 / 别名 |
| GET | `/api/search?q=` | 跨学期全局搜索（讲次 / 知识砖 / 资料） |
| GET | `/api/v1/health` | 宿主 + 已启用插件 + 外部连接器的动态健康探针聚合 |
| POST | `/api/v1/health/report` | 外部连接器注册 / 续报探针（`probe_id`、`label`、`group`、`status`、`summary`、`metrics`、`ttl_seconds`） |
| GET | `/api/daemons/heartbeats` | 后台守护心跳聚合（只读，别名 `/api/v1/health/daemons`）：读取 `<data_dir>/../state/daemon_heartbeats.json`（可用 `WORKBENCH_DAEMON_HEARTBEATS_FILE` 覆盖），节点清单与名称由心跳文件 `expected_daemons` / `daemons` 提供（按任务名后缀映射为托盘守护 / 笔记精编监听 / 每日早报），返回各任务的 `healthy / stale / error`、`last_run_at`、`duration_ms`、`summary`、`age_sec` 与 `summary{healthy,stale,error,total}`；文件缺失/损坏/字段缺失均返回 200 空状态或占位记录 |
| GET | `/api/today` | 今日概览首屏聚合（只读）：一次返回 `overview`（`/api/overview` 同源数据：待办 DDL、课表统计、考试倒计时等）、`affairs`（近期紧急 DDL 与监控事件）与 `timetable`（今日 / 周期课表），供首页快照缓存与水合渲染，避免串行请求瀑布；支持 Gzip |
| GET | `/api/study/weakness_summary` | 考前速查 / 薄弱点聚合（只读）：读取 `<data_dir>/../state/exam_weakness_summary.json`（可用 `WORKBENCH_EXAM_WEAKNESS_SUMMARY_FILE` 覆盖），返回 `available`、`subjects[]`（`course_name` / `weak_points[]`：`kp`、`wrong_count`、`accuracy`、`accuracy_percent`、`mistake_summary`、`last_practiced_at`）与 `summary{subjects,weak_points}`；科目标签/摘要全部来自快照动态渲染，文件缺失、损坏或无数据时返回 200 `available:false` + `subjects:[]` |
| GET | `/api/notes` | 笔记栏目：课程目录、置顶、统一讲次与产物 |
| GET | `/api/notes/search?q=` | 讲次标题、概念定理与正文片段 FTS5 检索 |
| POST | `/api/notes/pin` | 课程 / 讲次 / 合订本 / 速查表置顶 |
| POST | `/api/v1/affairs/parse` | 整段通知 / 口语指令智能解析（300 秒有效） |
| POST | `/api/v1/affairs/confirm` | 核对通过后写入 DDL |
| POST | `/api/ddl/submit` | DDL 卡片「投递附件」：把 `course_id`、`ddl_id`、`title` 与 Base64 附件转发到 `workspace.json.ddl.submit_webhook`（只允许本机回环地址；未配置时界面不显示按钮） |
| POST | `/api/llm/test` | LLM 连通性测试（可带临时配置覆盖）；Web 与网关同路径 |
| GET / POST | `/api/llm/config` | 读取 / 保存 `workspace.json.llm`，读取时密钥打码 |
| POST | `/api/assistant/attachments` | 助手附件上传（`multipart/form-data`，单文件 ≤15MB、总大小 ≤30MB、单次 ≤9 个），落盘 `state/assistant_attachments/`，返回 `attachment_ids`、`attachments[{id,name,path,size,mime,created_at,preview_url}]` |
| GET | `/api/assistant/attachments/<id>/preview` | 助手附件内联预览（同宿主鉴权） |
| POST | `/api/assistant/mail_draft/<action>` | 邮件草稿操作：`confirm` / `update` / `cancel`（`get` 只读）；`session` / `session_id` / `client_id` 隔离会话，`update` 支持 `to/subject/body/add_attachment_ids/remove_attachment_ids`；`confirm` 复用私有邮件钩子的发信器与空附件硬拦截 |
| GET | `/api/bridge/ping` | device_bridge 插件：多链路健康探测与 `endpoints[]` 清单（`lan` / `mesh` / `tunnel_named` / `tunnel_quick`，按优先级排序）；支持跨源 CORS 与 `OPTIONS` 预检，供手机端 `BridgeRouter` 竞速与离线自诊断页探测 |
| POST | `/api/bridge/bind-code` | 生成 5 分钟有效的 6 位消息通道绑定码（仅本机回环；写入 `state/channel_bind.json`，仅存哈希；工作台「设置 → 消息通道」与命令行共用） |
| GET | `/api/bridge/web-push/key` | 读取 VAPID 公钥快照（`state/web_push_vapid.json`，供已配对 PWA 订阅锁屏通知） |
| POST | `/api/bridge/web-push/subscribe` | 保存已授权手机 PWA 的 Web Push 订阅到 `state/web_push_subscriptions.json`（按 endpoint 幂等合并，最多 20 条） |
| GET | `/api/info_feed?summary=1` | info_feed 插件：轻量未读摘要（`counts` 未读计数 / 分渠道未读与最近 5 条未读元数据），供前台唤醒 / 恢复联网瞬时刷新未读角标 |
| GET | `/api/device_bridge/network` | device_bridge 插件：本机网卡 / Tailscale 地址、`endpoints[]`、配对链接、内联 SVG 二维码与 `token_policy`（限流阈值、当前轮换宽限状态）；**仅本机回环可用** |
| POST | `/api/device_bridge/rotate-token` | device_bridge 插件：轮换访问密钥，`grace_seconds` 可设 `0`（默认，旧手机/平板立即失效）或 `1–3600` 秒宽限（到期后旧密钥失效，需重新扫码/输入新配对码）；旧 Token 仅存哈希；**仅本机回环可用** |
| GET | `/api/device_bridge/events` | device_bridge 插件：SSE 事件流（ready / DDL / 助手历史 / 投递队列 / 通知队列变更，含心跳与连接数上限） |
| GET | `/api/device-bridge/preflight` | 8765 本机转发到 8766：网卡绑定 / 网络类别 / 防火墙覆盖预检；转发或云隧道请求返回 403 |
| POST | `/api/device-bridge/fix-firewall` | 8765 本机转发到 8766：UAC 提权创建当前局域网子网 + Tailscale 的 8765/8766 放行规则 |
| GET / POST | `/api/device-bridge/tunnel/status`、`/start`、`/stop` | device_bridge 插件：Cloudflare Quick Tunnel 状态机、启动与关闭（仅本机）；`/tunnel/heartbeat` 由已配对设备续期 |

安全与隔离边界：

- **host_api 校验**：插件清单必须声明 `host_api`（当前宿主为 `1.6`），主版本不同
  或次版本超前会被拒绝加载，并在插件中心显示不兼容原因；
- **路径穿越拦截**：ZIP / 仓库归档先在临时目录解压，绝对路径、`..` 逃逸与
  符号链接条目一律拒绝，校验通过后才原子移入 `plugins/<id>/`；
- **异常熔断**：单个插件的导航、概览卡片、接口或网关指令异常只标记该插件
  「加载异常」并跳过，核心三标签与其余插件不受影响；
- **数据隔离**：新插件的私有数据统一放在 `<工作区>/plugin_data/<id>/`；
  历史插件的 `clips/`、`habits/`、`courses/<slug>/bricks/` 路径继续兼容；
- **卸载保数据**：卸载只删除 `plugins/<id>/` 代码目录并清理启停状态，
  `plugin_data/`、`clips/`、`habits/`、学习数据都不会被触碰。

> **社区插件免责声明**：`catalog.json` 中的社区条目仅作索引收录，不代表官方背书；
> 官方不对第三方插件的适配性、安全性或后续维护作任何担保。安装前请自行审阅代码、
> 备份数据，并确认其 `host_api` 与当前宿主匹配。

## 架构与目录

```text
.
├─ src/
│  ├─ common/          原子写、文件锁、工作区解析、上游只读扫描、Note Studio 探测/唤醒
│  ├─ contracts/       数据契约 dataclass、加载校验与默认值兼容
│  ├─ plugins/         微内核：清单发现、host_api 校验、异常熔断、分发安装与状态
│  ├─ ingest/          资料入库管线（init-course / import-questions + FTS5）
│  ├─ onboarding/      零数据引导（生活/项目演示、首空间、Study Pack 提示）
│  ├─ watchers/        公开数据源适配器与规则引擎
│  ├─ planner/         DDL 生命周期（含周期顺延）、ICS 日历、晨间简报
│  ├─ notifier/        分级通知队列与多通道发送器
│  ├─ gateway/         双层指令路由、本地 HTTP 网关与导入管线
│  ├─ web/             三基础标签 Web 控制台 + vendored KaTeX
│  └─ bricks|exam|compendium/   兼容转发层（实现位于 registry/bundles/study_pack）
├─ plugins/                  插件安装区（git 忽略，仅保留 .gitkeep；克隆后为空）
├─ registry/
│  ├─ catalog.json           插件目录清单（官方 / GitHub / ZIP 来源）
│  └─ bundles/               官方安装包源（study_pack / quick_inbox / habit_pulse / calendar_sync）
├─ docs/data-contracts.md   工作区布局与全部文件 Schema（含插件契约 §7）
├─ docs/plugin-guide.md     插件清单字段、挂载面、钩子、分发与社区收录规范
├─ examples/
│  ├─ demo_workspace/        完全虚构的学习示例工作区
│  └─ demo_upstream/         虚构上游讲义样例（core_output + flat_dir）
├─ tools/                    隐私门禁、create_plugin.py、plugin_manager.py、setup.py、migrate_semesters.py
├─ tests/                    483 项离线单元测试（localhost / mock）
├─ AGENT_BOOTSTRAP.md        交给本地 AI Agent 的接线与红线说明
└─ README.md
```

工作区布局（详见数据契约 §1）：

```text
<data_dir>/
├─ workspace.json  courses.json  semesters.json     # 工作区 / 空间 / 学期注册表
├─ ddls.json  watch_rules.json  watch_events.json  notify_queue.json
├─ calendar.ics  briefs/  state/plugins.json  state/setup.json
├─ state/review_mode_overrides.json                 # 可选：工作区级复习模式手工覆盖
├─ state/health_reports.json                        # 插件健康心跳
├─ state/health_external.json                       # 外部连接器探针（TTL 续报）
├─ state/core_engine_status.json                    # Core 引擎最近唤醒结果
├─ state/affairs_parse.json                         # 智能解析 300 秒核对
├─ state/sync_status.json                           # 可选：外部同步通用 Schema
├─ plugin_data/<plugin_id>/                          # 新插件私有数据（隔离）
│  └─ study_pack/pins.json                          # 课程 / 讲次置顶
│     study_pack/review_state.json                  # 独立备考清单 / 机试题型状态 / 根因标签
│     study_pack/compendiums.json                   # 合订本与资料汇编索引
└─ courses/<semester>/<space_slug>/                 # 学期分桶；旧路径仍可兼容读取
   ├─ course_meta.json  sessions_index.json          # category: life/project/work/study
   ├─ materials/<类型>/<年份>/...                     # 空间资料（PDF / 图片 / Markdown）
   ├─ imports/<import_id>/                           # 外部笔记包
   ├─ bricks/  mastery.json  cheatsheets/  bank/      # Study Pack 启用后使用
   └─ bank/notes_fts.sqlite                          # 笔记全文检索（运行期产物）
```

## 进阶：命令行与开发者自检

普通使用不需要这一步；开发或排查时，可以跑离线测试、隐私门禁和确定性 CLI：

```bash
# 离线测试与隐私门禁
python -m unittest discover -s tests -p "test_*.py" -v
python tools/check_privacy.py --rules tools/privacy_patterns.ci.txt

# 带历史学习数据的虚构示例（首次启动会自动启用 Study Pack）
cp -r examples/demo_workspace /tmp/my-study           # Windows 请复制文件夹
python -m src.web --data-dir /tmp/my-study --port 8765

# 不打开 Web 也可以直接跑确定性 CLI
python -m src.bricks build --data-dir /tmp/my-study --course calculus-1
python -m src.compendium build --data-dir /tmp/my-study --course calculus-1 --no-pdf
python -m src.exam paper --data-dir /tmp/my-study --course calculus-1 --chapter limits --seed 42
python -m src.planner brief --data-dir /tmp/my-study --date 2026-12-11
```

界面使用统一的圆角、阴影与语义色徽章；窄屏下导航不折行、卡片单列、触控按钮
留足间距。插件脚本按需从 `/plugin-assets/<plugin_id>/` 加载，纯净模式下不会
产生任何学习术语。

## 空间资料目录约定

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
plugins/<plugin_id>/          # 安装后的位置（git 忽略）
├─ plugin.json    # id / name / version / host_api / default_enabled /
│                 # nav_tabs / overview_widgets / api_handlers / actions /
│                 # import_hooks / gateway_commands / health_checks
├─ plugin.py      # on_load / on_enable / on_disable + handler 函数
└─ web/*.js       # window.FolioForge.registerTab(id, render) 前端入口
```

生命周期钩子还会收到 `host_api` 句柄；插件可声明 `health_checks` 并在启用 /
轮询时调用 `host_api.report_health(check_id, status, summary, metrics)` 上报
`healthy / degraded / stale / error` 与运行指标。宿主固定注册 2 项基础探针，
并只聚合当前处于 `enabled` 状态的插件探针，启停插件时监控项数量自动增减。

外部连接器（私有采集 / 通道脚本等）可携带 Bearer Token 调用
`POST /api/v1/health/report` 动态注册探针并周期性续报；超过 `ttl_seconds`
未续报的探针会自动降级为 `stale`。可选 Core 引擎未常驻时按「按需待命
（Standby）」计入健康，只有配置路径不可达或最近任务报错才标记异常。

**后台守护心跳看板**：`GET /api/daemons/heartbeats` 只读解析外部守护脚本写入的
`state/daemon_heartbeats.json`（与 `workbench_data/` 同级时自动发现，无需配置路径；
也可用 `WORKBENCH_DAEMON_HEARTBEATS_FILE` 指定）。节点清单与显示名来自心跳文件的
`expected_daemons` / `daemons`（按 `_Bot_Tray` / `_Notes_Watcher` / `_Morning_Brief`
后缀映射为「托盘守护 / 笔记精编监听 / 每日早报」）；每条记录展示状态徽标、上次执行时间、
耗时、周期与摘要；健康态按
以下规则计算：上报 `status=error` → `error`；距 `last_run_at` 超过
`next_expected_interval_sec × 2`（或缺少有效时间戳/记录）→ `stale`；其余 → `healthy`
（`next_expected_interval_sec` 缺失时按 300 秒默认周期）。文件不存在、JSON 损坏或字段
缺失时接口仍返回 `200` 与 `available:false` 空状态 / `missing` 占位记录，不拖垮宿主。
卡片同时嵌入「设置」弹窗与「系统健康监控」抽屉；`createForegroundSync` 触发时会并行
刷新该接口，并实时替换已打开卡片的内容。

**考前速查 / 薄弱点卡片**：`GET /api/study/weakness_summary` 只读解析与 `workbench_data/`
同级的 `state/exam_weakness_summary.json`（快照由外部学习聚合流程生成，公开源码不硬编码任何
学校或具体课程名称，学科名、知识点与速查摘要均来自接口数据动态渲染）。首页「考前速查 / 薄弱点」
卡片可折叠，按科目切换筛选，展示知识点标签、错误频次徽标、正确率与一行核心公式 / 避坑要点；
iPhone / iPad 窄屏下科目胶囊横向滑动、薄弱点列表单列铺满，`createForegroundSync` 前台同步时
会并行刷新该接口。文件缺失、JSON 损坏或无记录时接口返回 `200` 与 `available:false`，卡片
显示空态而不是报错。

- `host_api` 为必填字段（当前宿主 `1.6`）；主版本不同或次版本超前会被拒绝加载；
- 启停状态保存在 `<工作区>/state/plugins.json`；初始化结果在 `state/setup.json`；
- 停用只解除挂载，卸载只删除代码目录，均不删除任何数据；
- 清单中声明的 handler 按同名属性从 `plugin.py` 解析，单条异常会被隔离并
  标记该插件「加载异常」；
- 插件私有数据写入 `<工作区>/plugin_data/<plugin_id>/`（生命周期钩子的 `ctx`
  里也提供 `plugin_data_dir`）；历史 `clips/`、`habits/` 路径继续兼容；
- 开发完成后可用 `python tools/plugin_manager.py install-url <仓库地址>` 本地验证，
  或把包源与 `registry/catalog.json` 条目一并提交；
- 一键脚手架：`python tools/create_plugin.py <plugin_id> --name "显示名"`
  （生成清单、入口、前端脚本与基础测试）；
- 字段细节、钩子签名、分发流程与社区收录规范见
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
- 基础模式支持 `/status`、`/today`、`/ddl`、`/reset`、`/help`；
  启用 Study Pack 后追加 `/brick`、`/mock`（含 OJ 与渐进提示）；
  启用 Habit Pulse 后追加 `/habit`（列表 / 新建 / 打卡 / 周统计）；
  启用 Quick Inbox 后追加 `/clip <内容或链接>` 与 `/clips`；
- 配置 `workspace.json.llm.enabled=true` 后进入 **多轮对话 Agent 模式**：
  - 请求体可带 `session`（缺省 `default`），网关按会话保留最近 12 轮、
    30 分钟无交互自动过期，`/reset` 清空上下文；
  - 模型按 `{"mode":"chat"}` / `{"mode":"tool"}` / `{"mode":"confirm"}`
    三路输出：闲聊直接回复；只读工具（状态 / DDL / 砖块 / 校历 /
    快捷视图 / 只读插件指令）执行后由模型总结成人话；写入类操作
    （DDL 增删改、砖块标记、通知、发邮件等插件写指令）先生成自然确认摘要，
    60 秒内回复「确认 / 发吧 / 行」执行，「取消」放弃
    （`state/pending_actions.json`，`llm.confirm_writes=false` 可关闭二次确认）；
  - `tool` 结果里的教学周 / 校历来自 info_feed 插件，空教室与场所负载来自
    其快捷视图（`classroom`、`canteen`），无需额外配置；
  - 待办起止时间段：`ddl_add` / `ddl_update` 支持可选 `start_at`（`course,title,due,start_at?,kind?,place?`）；
    通知、图片或用户输入包含明确起止时间段（如 `15:00-15:40`、`14:00～16:30`）时必须同时提取
    `start_at` 与 `due`，单截止节点（如作业 `23:59` 截止）仅写 `due`、`start_at` 置空；
    确认摘要会强制包含完整开始与结束时间；
  - 请求体可带 `attachment_ids`（`POST /api/assistant/attachments` 返回值）；附件路径
    同时传入多模态 LLM 上下文（`CliChatLLM` 追加 `--attachment <path>`，`HttpChatLLM`
    转 OpenAI `image_url` data URL）与邮件草稿；模型可调用邮件工具
    `draft_email` / `mail_confirm` / `mail_cancel` / `mail_update`，活跃草稿时精确
    「确认/发/发送/取消」走快速通道，自然语言修改/确认复用同一草稿状态机；空附件
    硬拦截与安全校验由钩子（`workspace.json.assistant.mail_hook` 或环境变量
    `STUDY_WORKBENCH_MAIL_HOOK`，支持模块名或 `.py` 路径）统一提供，未加载钩子时
    返回 `mail_unavailable`；
- LLM 双模式与向后兼容：`llm.mode=http` 走标准 OpenAI 兼容
  `POST {base_url}/chat/completions`（云端 API 或本地 Ollama 均可），
  `http.primary_model` + `http.fallback_models`（或顶层同名键）支持通用模型分层回退，
  实际命中模型 / `fallback_used` / token 用量写入 `state/assistant_tool_trace.jsonl`；
  `complete_messages(..., attachments=...)` 将图片附件转为 `image_url` data URL；
  `llm.mode=cli` 把完整提示词经 stdin 交给任意命令，或在命令模板里写
  `{prompt}` 占位符，命令后追加 `--attachment <path>` 传递图片/文件；源码不写死
  任何具体 CLI 工具名（`llm_cli_bridge.py` 通过 stderr `__LLM_META__` 回报 qodercn/codex 归属）。
  旧版 `{enabled, command, timeout}` 会自动迁移到 `cli` 模式，缺失字段回填默认值；
- 助手升级（2026-12-21）：`/api/chat` 接收前端 `ui_context`（tab/view/filters/
  `selected_ddl_id`/`visible_ddl_ids`）并可带 `debug_trace` 返回当轮脱敏 trace；
  会话 `state/agent_sessions.json` 持久化最近 12 轮消息、`tool_log` 与
  `active_entities(last_ddl_id/last_course/last_action_id)`（按会话隔离）；
  `state/assistant_memory.md`（模板 `assistant_memory.example.md`）只读注入，
  `memory_note_add` 为 L1 自动追加、`撤回/undo` 快路径回滚；新增只读工具
  `ddl_get(id)`、`resolve_exam_room(ddl_id)`、`ddl_list` 支持显式 `id` 且课程名按
  NFKC/去空白/括号归一化匹配、默认不返回 `dropped`；自然语言进入有界工具循环
  （`llm.max_tool_steps` 默认 6、`tool_loop_timeout_sec` 默认 75 秒）；写分级：
  单条已精确命中的 `title/location/note`（地点需 `resolve_exam_room` high 置信度或
  用户原话）及 `memory_note_add` 为 L1 自动执行并登记 `state/assistant_l1_undo.json`
  （`撤回/undo` 回滚、写入前快照、回执含完整字段 diff）；删除 / `status=dropped` /
  批量 / 改起止时间或课程 / 低置信度地点 / 通知邮件等仍走 60 秒确认并带 diff；
  开关 `llm.allow_light_write_without_confirm`（默认 true）；`exam_list` 与 `ddl_get`
  统一返回 `id/course/kind/status/title/start_at/end_at/time_precision/location/
  notes/source_excerpt`；`ui_context` 缺省 #id 时优先用 `selected_ddl_id` /
  `active_entities.last_ddl_id`，多候选先澄清；未拿到写工具成功/待确认回执前
  禁止声称已修改/已删除/已精简；脱敏结构化轨迹落盘 `state/assistant_tool_trace.jsonl`；
- 考完软归档（Soft Archive，2027-01-01）：考试结束时间（DDL `due`，无则退化到
  `start_at` / 考试日期 23:59）已过去超过 2 小时，或手动标记完成/归档的科目自动静默退出
  主动推送与默认活跃队列（考试清单、冲刺/Recall/看板/错题/概览统计/晨间简报），历史笔记、
  知识砖、错题、题库与历史 DDL 完整保留且绝不物理删除；手动归档写前在 `state/backups/`
  备份带时间戳的 `courses.json` / `ddls.json`。`review_active=True`（或 `force_active`）
  显式重新激活复习，不会被自动过期兜底再次隐藏；`evergreen=True` 常青参考在归档视图置顶。
  `exam_list` / `ddl_list` 新增 `include_archived`（默认 false 不返回已归档/已过期考试，
  `true` 可完整查历史）；`ddl_update` 支持 `status=archived|completed` 归档、
  `review_active=true` 重新激活与 `evergreen=true` 常青（`deleted` 仍专属于 `ddl_delete`），
  `undo_last` 同步回滚课程镜像；`search_knowledge` 默认仍检索已归档科目知识砖，支持
  `course` / `archive_status` 过滤；新增 `course_complete` / `course_reactivate` /
  `course_evergreen` MCP 工具与同名网关动作；工作台「复习 / 看板 / 考试」页新增
  「已结课 / 归档」开关与「标记已考完 / 重新激活复习 / 常青」按钮，全部考完时优雅空态；
  泛指“安排今天复习”只针对活跃科目，显式点名已归档科目（如 `/mock <课程>`）不受拦截。
  附属课程（如习题课/上机课）可在 `CourseBinding` 中配置可选 `parent_course` 指向主课
  课程 ID/slug：主课有效状态为 `archived`/`expired` 时附属课读时自动跟随归档（记录
  `inherited_from` 便于排查，不落盘改写数据）；优先级为附属课自身 `review_active=True`
  （保持活跃）→ 自身手动归档（保持归档）→ 主课归档继承；主课恢复活跃后未单独手动归档的
  附属课随之恢复；A→B→A 循环引用或指向不存在主课时安全降级为活跃，不死循环不报错。
  `/api/overview` 的 `spaces` 行透出 `parent_course` / `inherited_from` 便于诊断，
  工作台归档视图会对继承归档课程显示「沿用主课归档」轻量角标。
  对话网关补齐课程归档/常青/撤销闭环：自然语言「把 XX 标记已考完 / 归档 XX」「重新激活 XX
  复习」「把 XX 设为常青 / 取消 XX 常青」及快捷指令 `/archive <课程>` / `/reactivate <课程>` /
  `/evergreen <课程> [on|off]` / `/undo` 均可路由到软归档与 evergreen 接口；自然语言写入先走
  60 秒确认，确认执行后登记 `courses.json` + `ddls.json` 快照，「撤销 / 撤回 / 回滚」可恢复。
  应用壳缓存 `folioforge-shell-v23`。
- 连通性测试：`POST /api/llm/test`（网关 8766 与 Web 8765 同路径），
  可带 `{"llm": {...}}` 覆盖当前配置试连；`GET/POST /api/llm/config`
  读取 / 保存配置（回显时 API Key 打码）；
- 未配置 LLM 时，非斜杠输入返回斜杠指令引导并在帮助里提示启用入口，
  绝不阻断主流程。

## 手机 / 平板访问（可选）

默认只监听本机；需要手机或平板访问时显式开启局域网模式，并启用
`device_bridge` 插件：

```bash
python -m src.web --data-dir ./my-workbench --lan          # 0.0.0.0:8765，强制 Web Token
python -m src.gateway --data-dir ./my-workbench --serve    # 8766 仍只监听本机
```

打开「插件中心 → 多端伴侣 → 配置」，按使用场景二选一：

- **同一 Wi-Fi 直连（默认）**：手机与电脑连同一个 Wi-Fi，用系统相机扫描
  二维码即用（支持手机开启代理）。面板只展示当前活跃物理网卡的局域网地址，
  不会把 Docker / WSL / Hyper-V / VMware / Tailscale 地址混入直连二维码。
- **外出 5G / 跨网访问**：打开「开启临时公网链接（免配置）」开关，工作台会
  自动准备官方 `cloudflared` 并建立 Cloudflare Quick Tunnel，生成
  `https://*.trycloudflare.com/?token=...` 二维码；无需路由器端口映射或域名。
  隧道只在本次开启期间有效，30 分钟无手机心跳会自动关闭。若手机代理软件导致
  页面转圈，请临时关闭代理或使用该临时公网链接。
  首次使用会下载官方二进制到 `state/device_bridge/`；每次启动前执行
  `cloudflared --version` 校验，文件损坏或不可执行时自动删除并重新下载。
  下载和隧道子进程会读取 `HTTPS_PROXY`/`HTTP_PROXY`，未设置时读取 Windows
  当前用户的系统代理；`http2` 协议可经 HTTP 代理连接 Cloudflare 边缘。
  固定使用 `--protocol http2 --edge-ip-version 4`，规避校园网对 UDP/QUIC 的
  拦截。启动失败时面板会展示最后 5 行真实日志（例如代理失败、超时或 Cloudflare
  临时隧道 429 限流），并给出对应提示。
- **进阶：Tailscale 直连**：仅当本机检测到 `100.64.0.0/10` 地址时显示；手机与
  电脑加入同一 tailnet 后可直接扫码，无需公网隧道。
- **访问预检**：面板顶部检查 8765 是否以 `--lan` 启动、当前 Windows 网络类别
  与防火墙覆盖范围；若防火墙未放行当前子网/Tailscale，可点「一键放行」触发
  UAC，创建仅允许 `LocalSubnet,100.64.0.0/10` 访问 TCP 8765/8766 的规则。
- **本机回环免 Token**；外部设备必须携带 Token。同一来源（反向代理 / 公网隧道按
  `CF-Connecting-IP` / `X-Forwarded-For` 真实来源 IP 计数，直连回环豁免）在 15 分钟内
  连续校验失败达到 5 次即锁定 15 分钟，返回 HTTP 429 并附带 `Retry-After`；成功校验
  清零连续失败计数。首次用带 `?token=` 的链接打开后，
  页面会写入 `HttpOnly; SameSite=Strict` Cookie，并把 Token 备份到浏览器
  `localStorage`，再用 `history.replaceState` 清掉地址栏参数。可在配对面板、设置弹窗
  或插件配置抽屉点「轮换访问密钥」：选择「立即失效」（默认）则旧 Cookie / 链接马上失效；
  选择 1 / 5 / 15 分钟宽限则旧访问密钥在宽限期内仍有效（到期后已配对设备需重新扫码 /
  输入新配对码），界面会明确显示当前宽限截止时间；旧 Token 只保存 SHA-256 哈希。
- 「多端伴侣」配置与预检/隧道管理只在本机开放：
  `/api/device_bridge/network`、`/api/device_bridge/rotate-token`、
  `/api/device-bridge/preflight`、`/api/device-bridge/fix-firewall` 与隧道启停
  对局域网返回 403；经 Cloudflare / 反向代理转发的请求也不能取得本机管理权限。
  8766 网关不暴露到局域网，手机/平板只访问 8765，AI 请求由 8765 内部代理。
- 手机在 `< 768px` 自动进入 Mobile-First 布局，也可用 `?layout=mobile`
  强制：隐藏桌面顶部模块导航，改为底部固定五入口（今日概览 / DDL / 合订本 /
  闪卡 / 助手）；其余模块、搜索、插件中心、设置与快捷操作收进「☰ 全部功能」
  底部抽屉。底部导航、顶栏、抽屉与聊天输入均适配
  `env(safe-area-inset-top/bottom)`，刘海屏和 Home 指示条不遮挡操作。
- 手机看板、课表、待办、资讯与资料列表自动重排为单列圆角卡片流；仅保留标题、
  时间、状态等主信息，次要操作进入卡片展开区。可视化日历在手机切换为按天分组的
  单列日程卡，桌面周网格保持不变。按钮、输入框、分段控件与摘要行触控高度
  不小于 44px，弹窗与说明面板改为底部抽屉滑出。
- 窄屏 PDF 阅读器默认只显示「全屏阅读」和折叠的「工具」菜单；资料中的笔记阅读器
  默认收起左侧目录，通过「展开目录」底部抽屉选择讲次/合订本，支持沉浸式全屏阅读与
  页码跳转。
- 平板用 `?layout=tablet` 进入双栏：左侧 PDF 合订本 / 讲义，右侧到期闪卡与
  知识砖；`?layout=desktop` 可临时回电脑布局。
- **多链路扫码与无感重连**：配对二维码 payload 在主地址后附加 `bridge=<base64url(JSON)>`
  多链路清单（`lan` 1 → `mesh` 2 → `tunnel_named` 3 → `tunnel_quick` 4）；旧版单 URL 配对码
  仍可正常打开。固定域名隧道统一从本地未入库配置读取：进程环境变量
  `WORKBENCH_TUNNEL_NAMED` 优先，其次本地 `.env`（工作区 / 仓库根目录，已在
  `.gitignore` 排除，**绝不写入源码或默认模板**）、`state/device_bridge/config.json`
  或 `state/device_bridge/named_tunnel.json` 的 `named_tunnel_url` / `url`，最后兼容
  `workspace.json` 的 `device_bridge.named_tunnel_url` 与旧变量 `STUDY_TUNNEL_NAMED_URL`。
  `tunnel_named` 端点 priority 固定为 `3`（高于 `tunnel_quick` 的 `4`）。当配置为有效
  HTTPS 地址时，`post_tunnel_start` 返回 `skipped: true / reason: named_tunnel_configured`
  且不启动 cloudflared（已运行的临时隧道会被停止），`quick_tunnel_suppressed` 在
  `/api/bridge/ping`、`/api/device_bridge/network` 与隧道状态中暴露；仅未配置有效 HTTPS
  固定域名且手动开启时才拉起 quick tunnel。
- **顶栏配对入口与设置面板**：顶栏系统健康状态指示器旁固定「手机访问 / 配对码」按钮
  （`#pairing-toggle`），桌面显示完整文案、窄屏/移动端（`.layout-mobile`）显示「配对码」
  且始终 `display:inline-flex` 不被 `.top-actions>*` 折叠规则隐藏；点击打开独立
  `showModal("手机访问 / 配对码")`，展示新版多链路二维码、逐条链路状态探测
  （`/api/bridge/ping` → 在线 / 429 限流 / 可达·需配对 / 不可达）、一键复制配对链接与
  单条链路复制、通道绑定码按钮及固定域名优先提示；健康监控仍走原「系统健康监控」抽屉。
  「设置」弹窗新增「多端伴侣 · 手机访问 / 配对码」区域，渲染二维码、复制链接与
  「生成通道绑定码」按钮；插件配置抽屉（`settings.js`）同步完整渲染二维码（无局域网的
  场景退回公网/组网二维码）、固定域名隧道卡片与「生成通道绑定码」按钮。
  前端 `BridgeRouter`（`/assets/bridge-router.js`）
  把清单持久化到 `localStorage`，任意链路成功访问 `/api/bridge/ping` 时静默刷新；
  探测按优先级每 180ms 交错发起并用 `Promise.any` 抢占首个健康节点。
  429 冷却 120 秒，连续超时按 `min(60s, 5s × 失败次数)` 退避并切换次优链路；
  POST 等非幂等请求自动携带 `Idempotency-Key`，服务端以 10 分钟内存缓存重放同一响应；
  全部链路不可达时，快捷记录 / 标记已读等写操作进入 IndexedDB Outbox，提示
  「已离线暂存」，在 `online` / 回到前台或链路恢复后按序回放；回到前台与联网事件
  同时重置熔断并拉取增量数据。
- **iOS PWA 前台唤醒瞬时同步**：全局生命周期监听 `document` 的 `visibilitychange`
  （仅 `visibilityState === 'visible'`）与 `window` 的 `online`，通过 4 秒前缘防抖
  （`FOREGROUND_SYNC_DEBOUNCE_MS = 4000`）保证首次唤醒 / 恢复联网立即执行，4 秒窗口内
  的连续切屏 / 切网只合并为一次尾随同步。切回前台 / 冷启动时先用 localStorage 快照
  0ms 渲染首屏（今日概览、紧急 DDL、资讯未读角标、守护心跳、考前速查），再由
  `Promise.all` 并行执行轻量健康探针 `GET /api/health`、`GET /api/info_feed?summary=1`
  未读摘要、`GET /api/daemons/heartbeats` 与 `GET /api/study/weakness_summary` 静默刷新；
  同时让 `BridgeRouter` 复位熔断、回放离线 Outbox 并恢复 SSE。公网 HTTPS 域名加载时
  `BridgeRouter` 直接锁定 `window.location.origin` 为唯一首选链路并立即激活，完全跳过
  内网与 `100.64.0.0/10` 前置探测；仅当 origin 自身请求发生网络级失败时才对备用链路
  并行竞速（单链路超时 1200ms）；HTTP 401/403（未配对 / 鉴权）与 429（限流）作为可达
  HTTP 响应与网络链路故障彻底隔离，不进入熔断计数也不触发备用链路切换。
- 插件提供 `manifest.webmanifest` 与版本化 `sw.js`：Manifest 使用与页面一致的
  浅色主题（`theme_color/background_color: #f5f7fb`）、独立窗口 `standalone` 与
  待办 / 笔记快捷方式；页面带 `apple-mobile-web-app-capable`、状态栏样式与
  `viewport-fit=cover`，Safari「添加到主屏幕」后以独立全屏窗口运行。
  Service Worker 只缓存应用壳与静态资源（含 `/offline-diag` 离线自诊断页），
  **不缓存 `/api/*`**；离线导航时返回可视化诊断卡片，按已保存链路逐条探测并区分
  「局域网/Tailscale 未通（检查手机代理是否将 100.64.0.0/10 设为直连）」
  「公网隧道触发 429 限流」与「PC 服务未启动/已休眠」。Service Worker 同时监听
  `push` / `notificationclick`：收到 VAPID 推送后显示系统通知，点击按 `deep_link`
  聚焦或打开对应工作台页面/确认弹窗。工作台「设置 → 消息通道」提供「生成通道绑定码」
  （6 位、5 分钟有效）与「开启手机锁屏通知」入口。PWA 安装与自动
  相机需要安全上下文（HTTPS / localhost），局域网明文 HTTP 下仍可手动选图/阅读。
  临时公网隧道为 HTTPS，满足 PWA 与相机所需安全上下文。
- SSE `/api/device_bridge/events` 将 DDL、助手历史、投递队列与通知队列的变更推送到
  已连接的手机/平板，前端只做局部刷新；服务端每 15 秒发送 `heartbeat` 事件帧，
  前端超过 22 秒未收到心跳自动降级为 3s→10s 自适应短轮询，并在后台异步探测
  SSE 恢复；恢复后自动停止轮询。断线后回前台/重连时再拉取最新数据。
  外部设备页面每 5 分钟发送一次隧道心跳（回到前台时立即补发），用于空闲回收。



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

## Note Studio 联动（local-study-core）

工作台把 [local-study-core](../local-study-core) 视为**可选的外部伴生引擎**：
不复制其代码、不读取其配置，只负责发现、探测与静默唤醒；未安装时主工作台不受影响。

- **自动发现**：默认查找同级目录 `../local-study-core/app_launcher.py`；
  非标准安装位置可用环境变量 `FOLIOFORGE_STUDIO_HOME` 指向实际目录；
- **健康探测**：`GET http://localhost:8768/api/health` 返回 `service=note-studio`
  才算就绪；探测失败时空间卡片与插件中心会给出安装 / 导入资料的友好引导；
- **唤醒链路**：Web 控制台 `POST /api/v1/studio/open` 探测并按需静默启动
  Note Studio（`pythonw app_launcher.py --no-browser`），返回可跳转 URL；
  端口被其他程序占用、启动超时等情况都会返回结构化状态，不会阻塞工作台；
- **资料回传**：Note Studio 生成讲义后，通过本仓库网关
  `POST /api/v1/import/bundle` 把 PDF、Markdown 与笔记写入所选空间
  （`courses/<slug>/imports/<import_id>/`），空间不存在时自动创建；
- **空间选择**：Note Studio 推送弹窗从本工作台 `GET /api/spaces` 读取空间列表，
  可直接选择，也可现场新建生活 / 项目 / 工作 / 学习分类空间；
- **连接设置**：在 Note Studio 的「外部工作台连接设置」里填写网关（默认 8766）、
  界面（默认 8765）与可选 Bearer Token，支持勾选记住。

Note Studio 侧的安装与环境要求见其仓库 README；本仓库只约定上述发现规则、
健康检查与导入契约，其余互操作细节以 `src/common/studio.py` 与
`src/gateway/imports.py` 为准。

端口约定（均只监听 localhost）：

| 端口 | 服务 | 说明 |
| --- | --- | --- |
| 8765 | 本仓库 Web 控制台 | 三基础标签 + 插件动态标签 |
| 8766 | 本仓库 HTTP 网关 | 指令接口 + `/api/v1/import/bundle` |
| 8768 | `local-study-core` Note Studio | 拖拽式笔记生成，可回链本仓库 |

## 架构边界与插件扩展

宿主内核按职责分层，官方基础插件与用户 / 第三方插件共用同一套契约：

| 层 | 职责 | 入口 |
| --- | --- | --- |
| 数据与契约 | 工作区布局、学期维度、全部 Schema、原子写与文件锁 | `src/contracts/`、`src/common/` |
| 资料与检索 | 只读扫描上游、资料归档、题库与笔记 FTS5 检索 | `src/ingest/`、`src/web/data.py` |
| 插件沙箱 | 清单发现、`host_api` 版本校验、启停热切换、异常熔断、分发安装 | `src/plugins/` |
| 公共订阅 | `rss` / `github_release` / `html_selector` 等通用监控适配器 | `src/watchers/` |
| 日程与通知 | DDL 生命周期、ICS、晨间简报、多通道通知队列 | `src/planner/`、`src/notifier/` |
| 本地网关与界面 | 三基础标签、动态插件标签、学期切换、健康监控、局部 Token | `src/web/`、`src/gateway/` |
| 扩展回调接口 | 导航 / 概览卡片 / API / 动作 / 导入钩子 / 网关指令 / 健康探针 | `plugin.json` + `plugin.py` |

### 自定义与第三方插件声明

用户与开发者可以依据插件规范与 `host_api` 自行构建、修改并挂载新插件，
包括自定义数据源同步、外部工具桥接或私有工作流扩展；本地目录挂载与私有仓库
URL 安装均受原生支持（安装前仍会执行 `host_api` 版本兼容检查）。

本仓库仅维护主干宿主框架与官方内置基础插件（`quick_inbox`、`study_pack`、
`habit_pulse`），对用户自建或第三方插件的安全性、合规性与稳定性不作担保，
亦不承担责任。安装前请自行审阅代码、备份工作区数据，并确认插件声明的
`host_api` 与当前宿主匹配。

## 安全与隐私

- **上游只读**：扫描 `core_output` / `flat_dir` 时绝不写入、移动或删除上游文件；
- **本机优先**：网关与 Web 默认绑定 `localhost`；`--lan` 强制 Token
  （`state/web_token.txt`，`--print-token` 查看），网关支持 Bearer Token；
- **公网鉴权防爆破**：按来源限流（15 分钟窗口 / 连续 5 次失败锁定 15 分钟，
  HTTP 429 + `Retry-After`），直连回环豁免、反向代理与隧道按真实来源 IP 计数；
  访问密钥轮换支持 0–3600 秒可配置宽限窗口，旧密钥只存 SHA-256 哈希，界面明确展示
  是否处于宽限期以及到期后需重新扫码的边界；
- **凭证不进仓库**：Gist 令牌只读环境变量 `STUDY_WORKBENCH_GIST_TOKEN` /
  `GITHUB_TOKEN`；通知通道凭证优先读环境变量；
- **隐私门禁**：`tools/check_privacy.py` 在提交前与 CI 强制运行，
  命中只输出「类别 + 打码片段 + 行号」；
- **虚构样例**：`examples/` 中的空间、人名、日期、仓库与域名均为虚构
  （`example.edu` 等保留域名），不对应任何真实机构。

## 数据契约与文档

- [docs/data-contracts.md](docs/data-contracts.md)：工作区布局与全部文件
  Schema（v2.0，含学期分层、微内核插件契约、健康探针、空间分类、周期待办、
  导入分流与 habits/、clips/）；
- [docs/plugin-guide.md](docs/plugin-guide.md)：插件清单字段、挂载面、
  生命周期 / 网关指令 / 导入钩子与脚手架规范；
- [AGENT_BOOTSTRAP.md](AGENT_BOOTSTRAP.md)：本地 AI Agent 的接线、红线与验收命令。

## 测试与 CI

```bash
python -m unittest discover -s tests -p "test_*.py" -v   # 全部离线
python tools/check_privacy.py                            # 0 处敏感命中
```

覆盖学期注册表与迁移、导入学期路由、动态健康探针、智能解析 300 秒确认、
笔记 FTS5 检索、两级热力图、微内核插件加载、host_api 兼容校验、官方 /
GitHub / ZIP / 本地目录安装、路径穿越拦截、故障插件熔断隔离、卸载保数据、
首启向导 API、升级自动补齐、热切换、双模式（纯净底座 / 学习模式）、
导入钩子与桥接契约、网页助手附件上传 / 多模态传递 / 邮件草稿状态机与前端接线；
CI 在 ubuntu / windows 上
分别运行隐私门禁与单元测试（Python 3.11 / 3.12）；所有网络相关测试使用
`localhost` 本地服务或 `unittest.mock`，不访问外网。

## 可选依赖

主链路零第三方依赖。以下能力按需安装，缺失时自动降级：

| 能力 | 依赖 | 降级行为 |
| --- | --- | --- |
| PDF 速查表 | XeLaTeX（`xelatex`） | 保留旧 PDF，输出 Markdown/TeX |
| 合订本 / 精选汇编 | `pypdf`、`reportlab`（`python -m pip install -r requirements.txt`） | 上传 / 装订 / 智能汇编入口提示安装依赖，阅读与其余功能不受影响 |
| 简报 HTML 富文本 | `markdown` | 输出转义 `<pre>` 预览 |
| 图片错题 OCR | `rapidocr_onnxruntime` | 提示手动输入题干 |
| 自然语言助手 / 费曼批改 | 任意 OpenAI 兼容 HTTP 服务或标准输入输出 CLI（`workspace.json.llm`，http / cli 双模式） | 返回斜杠指令引导 / 本地规则自检 |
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

### 社区插件收录规范

欢迎把你的插件提交到 `registry/catalog.json`（PR 只新增条目，不复制第三方代码）：

- 必填字段：`id`（小写标识，与插件清单一致）、`name`、`version`、`host_api`、
  `category`、`description`、`source_type`；
- `source_type=github` 需提供 `repo_url`，可选 `ref`（默认 `main`）与 `subdir`；
  `source_type=zip` 需提供 `url`，建议同时给出 `sha256`；
- `host_api` 必须与目标宿主主版本一致且次版本不超前（当前宿主为 `1.6`）；
- 仓库中的插件清单必须包含合法的 `plugin.json`（`id` / `entry` / `host_api`），
  并保证安装后能被宿主发现与加载；
- 收录条目的 `verified` 保持 `false`；只有在官方测试过适配性后才可能被标记。

### 社区插件免责声明

索引收录不代表官方背书：官方不对任何第三方插件的功能、适配性、安全性、
许可证合规或后续维护作出担保。安装、启用与升级社区插件属于使用者自己的决定，
请自行审阅源码、备份工作区数据，并自行承担相应风险。
