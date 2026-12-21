# FolioForge 插件开发指南

本指南说明如何在微内核宿主上开发插件。宿主只提供「概览 / 空间与资料 /
事务与监控」三个基础标签与通用事务能力；导航、首页卡片、HTTP 接口、
控制台动作、导入钩子与网关指令全部由插件声明并动态挂载。

- 参考实现（官方包源）：
  [`registry/bundles/study_pack/`](../registry/bundles/study_pack/)、
  [`registry/bundles/habit_pulse/`](../registry/bundles/habit_pulse/)、
  [`registry/bundles/quick_inbox/`](../registry/bundles/quick_inbox/)、
  [`registry/bundles/calendar_sync/`](../registry/bundles/calendar_sync/)
- 目录清单：[`registry/catalog.json`](../registry/catalog.json)
- 一键脚手架：`python tools/create_plugin.py <plugin_id> --name "显示名"`
- 数据契约总览：[`docs/data-contracts.md`](data-contracts.md) §7

---

## 1. 目录结构与安装位置

```text
plugins/<plugin_id>/        # 安装后的插件位置（git 忽略，克隆后为空）
├─ plugin.json          声明式清单（必需）
├─ plugin.py            入口模块：生命周期钩子 + handler 函数（默认）
├─ web/<name>.js        前端按需脚本（由 nav_tabs[].render 引用）
└─ …                    插件自有模块 / 数据读取逻辑
tests/test_<plugin_id>_plugin.py   基础单元测试（脚手架生成）
```

- 官方插件以安装包形式放在 `registry/bundles/<plugin_id>/`，通过目录清单、
  首次启动向导、插件市场或 CLI 安装到 `plugins/<plugin_id>/`；
- `plugins/*` 已被 `.gitignore` 忽略：安装任何官方或第三方插件都不会污染
  主仓体积与 `git status`；`plugins/.gitkeep` 仅用于保留空目录；
- `plugin.json` 的 `id` 必须与目录名一致，形如 `^[a-z][a-z0-9_]{0,31}$`；
- 入口文件默认 `plugin.py`，只允许单文件模块名；
- 插件模块可以使用绝对导入 `from src.common...`（宿主公共库）；
- 插件私有数据写入 `<工作区>/plugin_data/<plugin_id>/`，不要写进宿主的
  `courses/` 或学习数据目录（除非插件就是学习插件的导入钩子）；
  历史插件的 `clips/`、`habits/` 路径继续兼容，但新插件请使用 `plugin_data/`。

---

## 2. `plugin.json` 清单

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | 唯一 ID，与目录名一致 |
| `name` / `version` / `description` | str | 展示信息 |
| `host_api` | str | **必填**，声明兼容的宿主 API 版本（当前 `1.6`） |
| `default_enabled` | bool | 空工作区首次加载时的默认状态 |
| `entry` | str | 入口模块文件名，默认 `plugin.py` |
| `builtin` | bool | 仓内官方插件标记（默认 true） |
| `nav_tabs[]` | list | 顶部导航标签 |
| `overview_widgets[]` | list | 「概览」首页卡片 |
| `api_handlers[]` | list | Web / Gateway 动态 HTTP 接口 |
| `actions[]` | list | 接入 `POST /api/action` 的动作 |
| `import_hooks[]` | list | 接入 `POST /api/v1/import/bundle` 的载荷钩子 |
| `gateway_commands[]` | list | 指令网关快捷指令（如 `/habit`） |
| `health_checks[]` | list | 健康探针 `{id,label,handler?}`；启用后动态加入宿主健康监控 |
| `permissions[]` | list | 权限声明（只读元数据，例如 `host.events.read` / `network.gist`），用于插件中心展示与审阅 |
| `settings` | object | 可选配置面板 `{render,label,handler?}`；插件中心「配置」按钮与快捷入口点击时按需加载 `render` 脚本 |
| `shortcuts[]` | list | 宿主页面快捷入口 `{surface,label}`（当前支持 `surface: "affairs"`） |

`api_handlers[]` 的两项可选布尔字段：

- `raw: true`：handler 返回 `{body, content_type, status?, headers?}`，
  宿主原样输出（用于 `.ics` 等非 JSON 响应），默认按 JSON 序列化；
- `public: true`：该路由跳过宿主 Token 校验，**必须由插件自行校验访问令牌**
  （例如日历订阅源的 `?token=`），其余接口仍受宿主鉴权保护；
- `gateway_only: true`：该路由在 8765 Web 侧只做已鉴权转发（`8765 → 8766` 本机
  网关），实际 handler 只在 8766 网关进程执行。适合只在网关侧做上游抓取 / 缓存
  的只读接口（如 `snooker_rankings`），手机 / Tailscale 仍只需访问 8765。

`host_api` 兼容规则：主版本必须与宿主一致，次版本不得高于宿主
（宿主 `1.6` 可加载 `1.0`–`1.6`，拒绝 `2.x` 与 `1.7+`）。不兼容的插件
会在发现阶段被标记为「加载异常」，其导航、卡片、接口与指令全部跳过，
但不影响核心三标签与其它正常插件。

所有 handler 都按**同名属性**从入口模块解析；缺失或不可调用时该条会被跳过
并记录到插件中心的 `error` 字段，不会拖垮宿主。

### 2.1 `nav_tabs`

```json
{"id": "habits", "label": "习惯", "icon": "✓",
 "render": "web/habits.js", "handler": "tab_habits"}
```

- 启用后标签自动注入顶部导航；`render` 是相对插件目录的前端脚本，
  经 `/plugin-assets/<plugin_id>/<render>` 按需加载（仅允许
  `.js/.css/.json/.svg/.png` 等前端资产，源码文件不可访问）；
- 脚本必须调用 `window.FolioForge.registerTab(id, renderFn)` 注册渲染函数；
- `handler` 仅作清单自检占位，可返回 `{"id": ...}`；
- 可选钩子 `nav_badge(workspace_root) -> {<tab_id>: 未读数}`：启用后宿主把未读数写入
  `/api/plugins` 的 `nav_tabs[].badge` 并渲染为导航标签上的未读角标；
- 前端可用 `FolioForge` 提供的通用能力：
  `api / action / toast / esc / badge / renderMath / mdToHtml / openDrawer /
  openPdf / openMaterial / openLecture / openStudio / openPluginCenter /
  switchTab / setTabBadge / refreshOverview / spaces()`。

### 2.2 `overview_widgets`

```json
{"id": "today_habits", "title": "今日习惯",
 "handler": "widget_today_habits", "tab": "habits"}
```

handler 签名 `widget(workspace) -> dict`，建议返回：

```json
{
  "id": "today_habits",
  "title": "今日习惯",
  "tab": "habits",
  "stats": [{"label": "今日", "value": "2/3"},
            {"label": "本周达成", "value": "67%"}],
  "items": [{"title": "晨跑 · 每天", "meta": "连续 5 天 · 本周 71%",
             "status": "green", "status_label": "已打卡"}],
  "empty": "还没有习惯。"
}
```

宿主会渲染为通用卡片，`tab` 非空时带「去查看」按钮；`hidden: true`
可让卡片在特定情况下不展示。卡片失败不影响首页其它区域。

### 2.3 `api_handlers`

```json
{"method": "GET", "path": "/api/habits", "handler": "get_habits"}
```

handler 签名 `handler(workspace, payload, query) -> dict`：

- GET：`payload=None`，`query` 为 `parse_qs` 的结果（值为列表）；
- POST：`payload` 为 JSON 对象，`query=None`；
- 返回必须是 JSON 对象；抛出的 `ValueError / RuntimeError / OSError`
  会被宿主转为 400，其它异常转为 500；
- 未启用插件的接口不会注册（404）。

### 2.4 `actions`

```json
{"id": "habit.checkin", "handler": "action_checkin"}
```

- 通过 `POST /api/action {"action": "<id>", "args": {...}}` 调用；
- handler 签名 `handler(workspace, args) -> dict`，返回体直接作为响应；
- 动作 ID 建议带插件前缀（如 `habit.*`），避免与宿主或其它插件冲突。

### 2.5 `import_hooks`

```json
{"id": "questions", "handler": "hook_import_questions"}
```

- `POST /api/v1/import/bundle` 按载荷键（`bricks` / `questions` / 自定义键）
  分发给已启用插件声明的同名钩子；
- handler 签名 `hook(ctx) -> {"summary": {...}, "warnings": [...]}`；
- `ctx` 提供：`workspace / payload / import_id / import_dir / slug /
  session_id / overwrite / now / lecture_stem` 与
  `ctx.write_file(relative, bytes)`（自动登记响应 `files` 清单）；
- **按空间分类分流**：目标空间 `category` 为 `life / project / work` 时，
  宿主只做轻量文档与原始载荷归档，不调用学习钩子；`study`（或未分类的
  历史工作区）在 Study Pack 启用时触发钩子。

### 2.6 `gateway_commands`

```json
{"name": "habit", "handler": "gateway_command",
 "usage": "/habit [list|new <名称>|done <名称>]",
 "summary": "习惯打卡：查看 / 新建 / 完成"}
```

- 启用后可通过 `POST /api/bot/command {"text":"/habit ..."}` 调用，
  也会出现在 `/help` 的「插件指令」段落；
- 宿主另提供只读发现接口 `GET /api/bot/commands`：返回全部插件的
  `id / name / enabled / gateway_commands` 与已启用指令的平铺列表，
  外部 IM / 桥接器可据此自动路由，无需为每个新插件改代码；
- handler 签名 `handler(workspace, argv: list[str]) -> dict`，返回
  `{"ok": bool, "message": str, "result": dict, "error": dict?}`；
  同一插件可声明多条指令并分别指定 handler（如 `/clip` 与 `/clips`）；
- 指令名须匹配 `^[a-z][a-z0-9_-]{0,31}$`；插件未启用时返回
  `plugin_disabled`，不会误落到宿主命令。

### 2.7 `health_checks` 与 `host_api.report_health`

```json
{"id": "quick_inbox.store", "label": "剪藏存储", "handler": "health_store"}
```

- 只有当前处于 `enabled` 状态的插件探针会被聚合；启停时监控项数量自动增减；
- `handler(workspace) -> {"status": "...", "summary": "...", "metrics": {}}`
  可选；宿主也会读取插件最近一次上报的心跳；
- 在生命周期钩子中通过 `ctx["host_api"].report_health(
  check_id, status, summary, metrics)` 上报，`status` 仅接受
  `healthy / degraded / stale / error`；
- 上报持久化到 `<工作区>/state/health_reports.json`，聚合结果由
  `GET /api/v1/health` 返回。

---

## 3. 生命周期与扩展点（均可选）

```python
on_load(ctx)            # 模块首次导入（进程内一次）
on_enable(ctx)          # 启用时（服务启动或热切换）
on_disable(ctx)         # 停用；禁止清删任何数据

on_host_event(ctx, event, payload)       # 宿主事件广播（如 DDL 增删改完成）
extend_spaces(workspace, rows) -> rows   # 向 /api/spaces 追加字段
overview_extension(workspace) -> dict    # 向 /api/overview 合并统计字段
```

- `ctx` 至少包含 `workspace_root / plugins_dir / plugin_data_dir /
  plugin_id / registry / host_api`；
- 生命周期钩子失败只记录错误，不影响宿主；
- 停用只解除挂载：接口 404、导航与卡片消失，**数据必须保留**；
- 宿主在 DDL 新增 / 修改 / 完成 / 删除后广播 `ddl.added / ddl.updated /
  ddl.completed / ddl.deleted`；监听方应自行防抖（参考 `calendar_sync`），
  事件处理异常不得影响发起写入的请求。

### 3.1 `settings` 与 `shortcuts`

```json
"settings": {"render": "web/settings.js", "label": "日历订阅 & 配置"},
"shortcuts": [{"surface": "affairs", "label": "日历订阅 & 配置"}]
```

- `web/settings.js` 用 `window.FolioForge.registerSettings(<plugin_id>, fn)`
  注册打开函数；宿主在插件中心「配置」按钮或「事务与监控」快捷入口点击时
  按需加载脚本并调用，面板内容通常放进 `openDrawer` 抽屉；
- 配置脚本可使用 `FolioForge.api / toast / mdToHtml / mdInline /
  renderMath / openDrawer` 等通用能力，与插件标签页共享同一套离线渲染管线。

---

## 4. 启停状态、初始化与迁移

`<工作区>/state/plugins.json` 保存启停状态：

```json
{
  "schema_version": "1.0",
  "auto_enabled": ["study_pack"],
  "plugins": {"habit_pulse": {"enabled": true, "source": "user"}}
}
```

- 首次加载按 `default_enabled` 初始化；检测到历史学习数据会自动启用
  `study_pack`；
- **升级自动补齐**：若状态文件中某官方插件为 `enabled: true` 但
  `plugins/<id>/` 不存在（例如主仓瘦身后重新拉取），宿主会在启动或校验时
  自动从 `registry/bundles/<id>` 补齐代码，不丢失已启用模块；
- `<工作区>/state/setup.json` 记录首次启动向导结果（`skipped` 表示选择了
  纯净底座）；写入后不再弹出向导；
- `GET /api/plugins` 返回清单、状态、导航与卡片元数据；
  `POST /api/plugins/<id>/toggle` 热切换，下一请求立即生效；
- 不要直接编辑运行中服务的状态文件；用接口切换。

---

## 5. 数据与并发

- 写入使用 `src.common.atomic.atomic_write_json`（原子覆盖）；
- 读改写需互斥时使用 `src.common.locking.FileLock`；
- 插件私有数据统一放在 `<工作区>/plugin_data/<plugin_id>/`（钩子 `ctx` 提供
  `plugin_data_dir`）；历史 `clips/`、`habits/`、`courses/<slug>/bricks/`
  路径继续兼容；
- 停用与卸载都不会删除 `plugin_data/` 或其它用户数据目录；
- 加载时容忍文件缺失/损坏，未知字段忽略、缺失字段回填；
- 不要在公开仓库写入任何真实个人数据、绝对路径或令牌。

---

## 6. 分发、安装与安全边界

目录清单 `registry/catalog.json` 描述三类来源，字段见 README
「插件分发与插件市场」：

```bash
python tools/setup.py --data-dir ./my-workbench          # 交互向导，默认全不勾选
python tools/plugin_manager.py list
python tools/plugin_manager.py install <id...> --data-dir ./my-workbench
python tools/plugin_manager.py install-url <repo或zip> [--ref] [--subdir]
python tools/plugin_manager.py install-dir ./my-local-plugin --data-dir ./my-workbench
python tools/plugin_manager.py uninstall <id> --data-dir ./my-workbench
```

- `install-url` 支持公开 / 私有仓库归档地址与普通 ZIP；私有仓库可把只读令牌
  放在环境变量 `FOLIOFORGE_PLUGIN_TOKEN`（不会写入仓库或日志）；
- `install-dir` 用于本地目录挂载（开发调试或私有插件），源目录不能已位于
  插件安装区；
- 两种方式都会执行与官方安装相同的 `plugin.json` 与 `host_api` 兼容校验。

安装器的安全边界（第三方源同样适用）：

- 仅允许 http(s) 下载（本地目录挂载除外），体积与 ZIP 条目数有上限；
- 解压拦截绝对路径、`..` 穿越与符号链接条目；
- 在暂存目录完成 `plugin.json`（含 `host_api`）校验后才原子移入
  `plugins/<id>/`；
- 单个插件的清单、模块、卡片、接口或网关指令异常都会被隔离，
  只标记「加载异常」，不影响宿主与其它插件；
- 卸载只删除 `plugins/<id>/` 代码并清理启停状态，绝不触碰数据目录。

---

## 7. 脚手架

```bash
python tools/create_plugin.py demo_pulse --name "演示脉冲"
```

生成：

```text
plugins/demo_pulse/{__init__.py,plugin.json,plugin.py,web/demo_pulse.js}
tests/test_demo_pulse_plugin.py
```

骨架默认 `default_enabled=false`，清单包含 `host_api`，并演示
`plugin_data/<id>/` 数据目录约定，包含：

- 一个「演示脉冲」导航标签与前端渲染函数；
- 一个概览卡片 `demo_pulse_home`；
- `GET /api/demo_pulse/ping` 与 `demo_pulse.ping` 动作；
- `/demo_pulse` 网关指令；
- 基础单元测试（发现、默认关闭、开启后各挂载面可用）。

`--force` 可覆盖生成文件；工具不会删除目录中的其它文件。

---

## 8. 测试与提交

```bash
python -m unittest tests.test_<plugin_id>_plugin -v
python -m unittest discover -s tests -p "test_*.py"
python tools/check_privacy.py
```

- 网络相关测试必须离线（本地 `localhost` 服务或 mock）；
- 新增插件需覆盖：清单发现、默认状态、热切换、接口 / 动作 / 卡片、
  数据持久化与边界（重复打卡、空数据、损坏文件）；
- 提交前隐私门禁必须 0 命中；公开提交使用 `FolioForgeBot`
  身份并遵循根目录 `AGENT_BOOTSTRAP.md` 的红线。

---

## 9. 社区插件收录规范与免责声明

向 `registry/catalog.json` 提交 PR 时（只新增条目，不复制第三方代码）：

- 必填：`id`、`name`、`version`、`host_api`、`category`、`description`、
  `source_type`；
- `source_type=github`：`repo_url` 必填，`ref`（默认 `main`）与 `subdir` 可选；
- `source_type=zip`：`url` 必填，`sha256` 建议提供（安装器会校验）；
- 社区条目的 `verified` 必须为 `false`；`host_api` 需与目标宿主兼容；
- 插件仓库必须包含合法的 `plugin.json`，且安装后能被宿主正常发现与加载；
- 收录不代表官方背书：官方不对第三方插件的功能、适配性、安全性、许可证合规
  或后续维护作任何担保。使用者需自行审阅代码、备份工作区数据并承担风险。
