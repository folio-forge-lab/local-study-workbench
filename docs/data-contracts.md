# 数据契约（v2.3）

本文件是 FolioForge **个人事务与空间工作台**的唯一事实来源。所有生成器、
消费端与第三方工具都必须按本文件读写；字段语义变更必须先改本文件再改代码。

- 契约版本：`schema_version = "1.0"`（各 JSON 文件顶层字段）
- 对应实现：`src/contracts/models.py`、`src/common/workspace.py`、
  `src/plugins/`（微内核）、`plugins/study_pack/`（学习插件）、
  `plugins/habit_pulse/`、`plugins/quick_inbox/`
- 可运行样例：`examples/demo_workspace/`（全部为虚构数据）

---

## 0. 通用约定

### 0.1 时间与路径

| 约定 | 说明 |
| --- | --- |
| 时间戳 | 清单/契约文件用 ISO 8601 带时区（`2026-09-07T21:30:00+08:00`）；DDL 与 notify 队列沿用上游的 `YYYY-MM-DD HH:MM[:SS]` |
| 日期 | `YYYY-MM-DD` |
| 路径 | 一律 **POSIX 风格相对路径**（`/` 分隔）；禁止写入本机绝对路径 |
| 编码 | UTF-8（无 BOM）；加载时兼容 `utf-8-sig` |

### 0.2 写入与并发

- 所有 JSON / Markdown 落盘必须使用 `src/common/atomic.py`：
  同目录临时文件 + `fsync` + `os.replace`（原子覆盖，读者永远看到完整文件）。
- 需要互斥的读改写场景使用 `src/common/locking.py` 的 `FileLock`
  （Windows `msvcrt` / POSIX `fcntl`），锁文件不入库。
- `cheatsheets/` 下的固定文件名同样是**原子覆盖**语义：不保留历史版本，
  需要历史请依赖 git 或外部备份。

### 0.3 向后兼容原则

- 加载上游 JSON 时：**未知字段忽略、缺失字段回填默认值**，不得因字段增减而崩溃；
- 写回（仅限本工作区文件）时：只输出本契约定义字段，但 `courses.json`
  重写时会保留原条目的未知字段（merge 更新，不整体替换）；
- 合并规则：`courses.json` 按 `course_slug` 唯一；`bricks` 按 `brick_id` 唯一；
  `notify_queue` 按 `id` 唯一；`question_bank` 按 `question_id` 唯一。

### 0.4 隐私红线

仓库与示例数据中**禁止**出现：真实高校名、校内域名、真实课程号、教师/学生
姓名、学号、Cookie、令牌或私有账号内容。示例域名统一使用 `example.edu`。

---

## 1. 工作区存放规范

### 1.1 根目录解析

```text
优先级：--data-dir 参数 > 环境变量 STUDY_WORKBENCH_DATA_DIR > ./data
```

标准布局（`<data_dir>` 以下简称 `~`）：

```text
~/
├─ workspace.json                  全局工作区配置
├─ semesters.json                  学期注册表（活跃学期 / 别名 / 开学日期）
├─ courses.json                    课程绑定（含多上游讲义源与学期字段）
├─ ddls.json                       DDL / 日程
├─ timetable.json                  周期课表（按学期分桶的每周固定课程）
├─ notify_queue.json               消息发送队列
├─ watch_rules.json                网页通知监控规则
├─ watch_events.json               网页通知事件
├─ calendar.ics                    RFC 5545 日历导出（原子覆盖）
├─ briefs/                         晨间简报快照
│  └─ morning_brief_<YYYY-MM-DD>.{md,txt,html}
├─ state/                          运行期状态（不入库）
│  ├─ plugins.json                 插件启停状态与首次迁移记录
│  ├─ watch_state.json             监控轮询/去重状态
│  ├─ notify_pending_confirm.json  待确认通知记录
│  ├─ calendar_sync.json           Gist 同步内容指纹
│  ├─ pending_actions.json         网关自然语言待确认动作
│  ├─ health_reports.json          插件健康心跳（host_api.report_health）
│  ├─ health_external.json         外部连接器探针（TTL 续报）
│  ├─ core_engine_status.json      Core 引擎最近唤醒结果（待命判定）
│  ├─ gateway_heartbeat.json       本地网关启动心跳（健康探针读取）
│  ├─ affairs_parse.json           智能解析 300 秒核对记录
│  ├─ sync_status.json             可选：外部同步轮询摘要（通用 Schema）
│  ├─ web_token.txt                局域网 Web 访问 Token
│  ├─ web_server.json              Web 绑定地址、端口、PID 与启动时间
│  ├─ device_bridge/               隧道状态、日志与可选配置（tunnel.json / tunnel.log / config.json）
│  ├─ channel_bind.json            6 位通道绑定码（仅哈希）与动态白名单（与私有消息网关共用）
│  ├─ web_push_vapid.json          VAPID 公钥快照（供 PWA 订阅锁屏通知）
│  ├─ web_push_subscriptions.json  已授权手机 PWA 的 Web Push 订阅
│  ├─ pwa_inbox.json               silent 优先级消息的 PWA 收件箱
│  └─ web_chat_history.json        隔离问答历史
└─ courses/
   └─ <semester>/<course_slug>/    学期分桶；旧版 courses/<course_slug>/ 继续兼容读取
      ├─ course_meta.json
      ├─ sessions_index.json
      ├─ bricks/
      │  ├─ <lecture_stem>.bricks.json
      │  └─ bricks_index.json
      ├─ mastery.json
      ├─ cheatsheets/              （全部为固定文件名、原子覆盖）
      │  ├─ <course_slug>_cheatsheet.md
      │  ├─ <course_slug>_cheatsheet.tex
      │  ├─ <course_slug>_cheatsheet.pdf
      │  ├─ <course_slug>_weak_pack.md
      │  ├─ <course_slug>_weak_pack.tex
      │  └─ <course_slug>_weak_pack.pdf
      ├─ knowledge_map/
      │  └─ kp_sources.json
      └─ bank/
         ├─ question_bank.json
         ├─ wrong_book.json
         ├─ exams/                 （模拟试卷快照 <exam_id>.json/.md）
         └─ kb_fts.sqlite          （FTS5 索引；运行期产物，不入库）
```

### 1.2 课程隔离

- `course_slug` 规则：`^[a-z0-9][a-z0-9._-]{0,63}$`（小写字母/数字开头，
  可含 `.` `_` `-`，长度 1–64）。
- 不同课程的数据**绝不混写**：任何写入只能发生在
  `~/courses/<course_slug>/` 或工作区根目录的全局文件内。
- 跨课程引用（如统一 DDL 列表）通过 `course` 字段关联 `course_slug`；
  学期维度的过滤按 `semesters.json` 与课程 `semester` 自动映射。

### 1.3 只读上游（绝不回写）

一门课程可绑定多个上游讲义源，每个源是以下两种布局之一：

| layout | 结构 | 说明 |
| --- | --- | --- |
| `core_output` | `<root>/<prefix>/<session_id>/session_manifest.json` | 对齐上游 `local-study-core` 归档布局；`_compendium/compendium_manifest.json` 为跨讲合订本清单 |
| `flat_dir` | `<root>/<任意>_<YYYY-MM-DD>_<节次>_<标题>.md`（glob 可配） | 兼容扁平讲义目录；同名 `.tex` / `.bricks.json` / `PDF/<stem>.pdf` 为伴生文件 |

**硬性约束**：

1. 上游目录（`root` 指向的位置）是**只读挂载**：扫描只允许读文件，
   禁止写入、移动、删除、改权限；扫描失败只记 `warnings`，不改上游。
2. 工作区只保存**索引与指针**（`sessions_index.json` 等），不复制上游大文件。
3. 上游清单字段对齐（`session_manifest.json`，schema 1.0）：
   `session.{session_id,title,lecture_date,section,domain,semester?,notes_prefix,media_kind}`、
   `artifacts.{notes_markdown,notes_tex,notes_pdf,...}.{path,sha256,size_bytes}`、
   `compile.status`、`generated_at`、`pipeline_version`。
   `session.semester` 为可选字段（`local-study-core` `29660a3` 起透传）；导入包
   `POST /api/v1/import/bundle` 按 `course.semester` →
   `metadata.session_manifest.session.semester` → `session.semester` 顺序读取
   （去除首尾空白），均为空时落入当前活跃学期；未登记学期会自动登记并返回 warning。
   `_compendium/compendium_manifest.json` 对齐
   `{schema_version,pipeline_version,prefix,generated_at,lectures[],outputs{},compile,warnings}`。

### 1.4 flat_dir 文件名解析

`<任意>_<YYYY-MM-DD>_<节次>_<标题>.md`，按 `_` 分段：

- 第 2 段为日期 → `lecture_date`；第 3 段 → `section`；其余 → `title`；
- 不匹配时全文搜索首个 `YYYY-MM-DD` 作为日期，`title` 回退为文件名 stem；
- `session_id` 恒等于文件名 stem。

---

## 2. 全局配置与课程绑定

### 2.1 `workspace.json`

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `schema_version` | str | `"1.0"` | 契约版本 |
| `workspace_name` | str | 目录名 | 工作区显示名 |
| `timezone` | str | `"UTC"` | 展示用时区（不改变存储格式） |
| `layout` | str | `"courses/<course_slug>"` | 布局标识，固定值 |
| `upstream_policy` | str | `"read_only"` | 固定 `read_only`，写入端必须遵守 |
| `sync_dir` | str | `""` | 可选；成功编译后把最新速查表 PDF 原子复制到该目录（相对工作区根） |
| `llm` | obj | 关闭 | 可选 LLM：`{enabled, mode:"http"\|"cli", persona, confirm_writes, allow_light_write_without_confirm, history_turns, history_ttl_min, max_tool_steps, http:{base_url,api_key,model,primary_model,fallback_models,temperature,timeout,headers}, cli:{command[],timeout}}`；旧版 `{enabled,command[],timeout}` 自动迁移到 `cli` 模式；`complete_messages(..., attachments=...)` 支持图片/文件多模态（HTTP 转 `image_url` data URL，CLI 追加 `--attachment <path>`）（见 6.1.2） |
| `assistant` | obj | — | 可选：`{mail_hook}` 网页助手邮件钩子（模块名或 `.py` 路径；也可用环境变量 `STUDY_WORKBENCH_MAIL_HOOK` 或显式注入；见 6.1.4） |
| `plugins` | obj | — | 可选：`{extra_dirs:[...]}` 工作区内附加插件目录（相对路径，越界忽略；见 7.1） |
| `ddl` | obj | — | 可选：`{submit_webhook}` DDL 卡片外部投递钩子（只允许本机回环，见 6.1.3） |
| `tex` | obj | — | 可选：`{xelatex}` 指定 XeLaTeX 可执行文件路径 |
| `notifier` | obj | — | 可选：`{default, timeout_sec, channels:{bark,webhook,telegram,smtp}}`（见 4.4） |
| `calendar` | obj | — | 可选：`{out, sync_path, gist:{enabled,gist_id,filename,api_url}}`（见 4.5） |
| `brief` | obj | — | 可选：`{weather_command:[...], recent_events}`（见 4.5） |
| `gateway` | obj | — | 可选：`{token}` HTTP 网关 Bearer Token（环境变量优先，见 6.1） |
| `vision` | obj | — | 可选：`{command:[...], timeout}` 图片转写钩子（见 6.2） |
| `created_at` / `updated_at` | str | — | ISO 8601 |

```json
{
  "schema_version": "1.0",
  "workspace_name": "demo-study-workspace",
  "timezone": "Asia/Shanghai",
  "layout": "courses/<course_slug>",
  "upstream_policy": "read_only",
  "sync_dir": "",
  "llm": {
    "enabled": false,
    "mode": "cli",
    "persona": "",
    "confirm_writes": true,
    "history_turns": 12,
    "history_ttl_min": 30,
    "http": {"base_url": "", "api_key": "", "model": "",
             "temperature": 0.7, "timeout": 60, "headers": {}},
    "cli": {"command": [], "timeout": 60}
  },
  "plugins": { "extra_dirs": [] },
  "ddl": { "submit_webhook": "" },
  "created_at": "2026-09-01T09:00:00+08:00",
  "updated_at": "2026-09-21T09:00:00+08:00"
}
```

### 2.2 `courses.json`（空间 / 项目）

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-09-21T09:00:00+08:00",
  "courses": [
    {
      "course_slug": "calculus-1",
      "display_name": "Calculus I (Demo)",
      "domain": "math",
      "prefix": "CALC",
      "semester": "2026-fall",
      "category": "study",
      "review_mode": "written",
      "sources": [
        {
          "source_id": "calc-lecture",
          "kind": "lecture",
          "layout": "core_output",
          "root": "../demo_upstream/core_output",
          "prefix": "CALC",
          "file_glob": "*.md",
          "enabled": true
        },
        {
          "source_id": "calc-recitation",
          "kind": "recitation",
          "layout": "flat_dir",
          "root": "../demo_upstream/recitation_notes",
          "prefix": "",
          "file_glob": "*.md",
          "enabled": true
        }
      ],
      "textbook": { "title": "Calculus Made Fictional (Demo)", "page_offset": 12 },
      "exam": { "date": "2027-01-08", "kind": "final" }
    }
  ]
}
```

课程绑定字段：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `course_slug` | str | ✔ | 目录名与全局唯一键，见 1.2 规则 |
| `display_name` | str | 建议 | 展示名（虚构名） |
| `domain` | str | — | 学科域，如 `math` / `cs` |
| `prefix` | str | — | 默认笔记前缀；缺省为 slug 大写 |
| `semester` | str | — | 阶段标识，如 `2026-fall` |
| `category` | str | — | 空间分类：`life` / `project` / `work` / `study`；空串为通用 |
| `archived` | bool | — | 可选软归档标记，默认 `false`；为 `true` 时从活跃课程列表与默认统计隐藏，磁盘资料与历史完整保留，可由助手 `course_restore` 恢复 |
| `parent_course` | str \| null | — | 可选主课引用（主课 `course_slug` 或别名）；附属课在主课 `archived`/`expired` 时读时自动跟随归档，缺省 `null` 向后兼容 |
| `review_mode` | str | — | 可选复习模式：`written` / `memorization` / `coding` / `independent` / `none`；空串按数据兜底（有考试日期/类型 → `written`，否则 `none`），未知值同样回退兜底 |
| `sources` | list | ✔（≥1 个启用） | 上游讲义源列表 |
| `textbook` | obj | — | `{title, page_offset}`；`page_offset` 为整数 |
| `exam` | obj | — | `{date, kind}` |

复习模式解析优先级（高 → 低）：工作区级手工覆盖
`<workspace>/state/review_mode_overrides.json`（`{"courses": {"<slug 或别名>": "<mode>"}}`，
`POST /api/action` 的 `review.mode` 写入）→ `courses.json.review_mode` →
`course_meta.json.review_mode` → 仓库本地初始映射
`<repo>/state/review_mode_overrides.json`（gitignore，可按 slug / 展示名 / 前缀 /
上游目录名匹配，不新增空间条目）→ 数据兜底。`none` 与 `independent` 从复习栏
（冲刺 / Recall / 看板 / 模拟考）、考试倒计时（仅 `none`）与掌握度 / 砖块分母
（`none` + `independent`）中过滤，但合订本阅读器与全文检索保持可见；
`independent` 仅保留轻量考前卡片（倒计时 + 可编辑清单 + 资料直达）。
机试模式复用 `knowledge_map/kp_sources.json` 中 `by_kp_id[*]` 下
（条目 `source == "oj"`）的 OJ 旁挂题目列表与三级提示 / `algorithm_bucket`，
并优先合并同目录下可选的 `knowledge_map/oj_pool.json` 完整 OJ 题池导出
（按 `problem_id` 去重；文件缺失时平滑回退到旁挂列表），不复制原始资料。

上游源字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `source_id` | str | 课程内唯一 |
| `kind` | `lecture` \| `recitation` | 讲义 / 习题课 |
| `layout` | `core_output` \| `flat_dir` | 见 1.3 |
| `root` | str | 相对工作区根的路径或绝对路径（只读） |
| `prefix` | str | `core_output` 必填；其他布局可空 |
| `file_glob` | str | `flat_dir` 扫描 glob，默认 `*.md` |
| `enabled` | bool | 默认 `true` |

> 同一门课程可绑定**任意多个** lecture / recitation 源（例如主讲课
> `core_output` + 习题课 `flat_dir`），`sessions_index.json` 的
> `source_id` 用于区分条目来源。

### 2.3 `semesters.json`（学期注册表）

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-13T10:00:00+08:00",
  "active": "2026-2027-fall",
  "semesters": [
    {"id": "2026-2027-fall", "display_name": "2026-2027 秋季学期",
     "start_date": "2026-09-07", "aliases": ["2026-fall"],
     "status": "active"}
  ]
}
```

| 字段 | 说明 |
| --- | --- |
| `id` | 小写 slug；物理目录 `courses/<id>/<course_slug>/` |
| `display_name` | 顶栏展示名 |
| `start_date` | 可选 `YYYY-MM-DD`；用于计算 `第 X 教学周` |
| `aliases` | 兼容历史 `course.semester` 值（如 `2026-fall`） |
| `active` | 活跃学期：冲刺 / DDL / 热力图 / 模考默认只看该学期 |

- 课程条目的 `semester` 指向学期 id；迁移前的旧值写入
  `legacy_semester` 并登记为别名，读取路径按「新分桶 → 旧路径」兜底；
- 历史学期在界面中只读；导入包按 `course.semester` →
  `metadata.session_manifest.session.semester` → `session.semester` 顺序读取，
  均缺失时落入当前活跃学期（未登记学期自动登记并返回 warning）。

---

## 3. 课程隔离目录 `courses/<semester>/<course_slug>/`

### 3.1 `course_meta.json`

课程自述文件：字段与 `courses.json` 的单个课程条目一致，另加：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `created_at` / `updated_at` | str | ISO 8601，init-course 写入 |
| `review_mode` | str | 可选；`courses.json` 未显式指定时的第二优先级模式来源 |

加载时 `created_at` / `updated_at` 视为扩展字段（绑定模型不消费）。

### 3.2 `sessions_index.json`

由 `src/common/workspace.py` 只读扫描上游生成；是下游消费讲次列表的唯一入口。

```json
{
  "schema_version": "1.0",
  "course_slug": "calculus-1",
  "generated_at": "2026-09-15T21:00:00+08:00",
  "sources": [
    {
      "source_id": "calc-lecture",
      "kind": "lecture",
      "layout": "core_output",
      "root": "../demo_upstream/core_output",
      "prefix": "CALC",
      "file_glob": "",
      "session_count": 2,
      "compendium": {
        "manifest_path": "CALC/_compendium/compendium_manifest.json",
        "generated_at": "2026-09-15T20:30:00+08:00",
        "prefix": "CALC",
        "lecture_count": 2,
        "markdown": "CALC/_compendium/CALC_compendium.md",
        "pdf": "CALC/_compendium/CALC_compendium.pdf",
        "manifest_sha256": "<64 hex>"
      }
    }
  ],
  "counts": { "total": 3, "by_source": { "calc-lecture": 2, "calc-recitation": 1 } },
  "sessions": [
    {
      "session_id": "2026-09-07_limits",
      "source_id": "calc-lecture",
      "source_kind": "lecture",
      "layout": "core_output",
      "title": "极限与连续（演示讲义）",
      "lecture_date": "2026-09-07",
      "section": "1-1",
      "domain": "math",
      "media_kind": "video",
      "notes_prefix": "CALC",
      "manifest_path": "CALC/2026-09-07_limits/session_manifest.json",
      "notes_markdown": "CALC/2026-09-07_limits/limits.md",
      "notes_tex": "CALC/2026-09-07_limits/limits.tex",
      "notes_pdf": "",
      "bricks_file": "",
      "manifest_sha256": "<64 hex>",
      "generated_at": "2026-09-07T21:30:00+08:00",
      "pipeline_version": "0.1",
      "status": "skipped",
      "warnings": []
    }
  ],
  "warnings": []
}
```

`sessions[]` 条目字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `session_id` | str | 讲次唯一 ID（`core_output` 取清单，`flat_dir` 取文件名 stem） |
| `source_id` / `source_kind` / `layout` | str | 来源溯源 |
| `title` / `lecture_date` / `section` / `domain` / `media_kind` / `notes_prefix` | str | 对齐 `session_manifest.session` |
| `manifest_path` | str | 相对源根的清单（`core_output`）或 Markdown（`flat_dir`）路径 |
| `notes_markdown` / `notes_tex` / `notes_pdf` | str | 相对源根的产物路径；缺失为空串 |
| `bricks_file` | str | `flat_dir` 同名 `.bricks.json` 伴生文件（如有） |
| `manifest_sha256` | str | 清单内容指纹；`flat_dir` 为空串 |
| `generated_at` / `pipeline_version` | str | 上游生成时间与版本 |
| `status` | str | 上游 `compile.status`；`flat_dir` 恒为 `ok` |
| `warnings` | list[str] | 上游编译警告 |

扫描结果按 `(lecture_date, session_id, source_id)` 升序；缺失清单 /
空堂 / `skipped` 的会话被跳过并记录在顶层 `warnings`。

### 3.3 `bricks/`：知识砖块

`bricks/<lecture_stem>.bricks.json`（对齐上游 `*.bricks.json`，schema 1.0）：

```json
{
  "schema_version": "1.0",
  "source_file": "limits.md",
  "lecture_stem": "2026-09-07_limits",
  "date": "2026-09-07",
  "brick_count": 1,
  "bricks": [
    {
      "brick_id": "2026-09-07_limits#b001",
      "lecture_stem": "2026-09-07_limits",
      "date": "2026-09-07",
      "section": "2. ε-δ 定义",
      "kind": "definition",
      "title": "ε-δ 极限定义的三个量词",
      "body_md": "对任意 ε>0，存在 δ>0……",
      "body_tex": "……",
      "kp_hints": ["ε-δ 定义"],
      "video_ref": {
        "original_name": "demo_lecture_limits.mp4",
        "original_sha256": "<64 hex>",
        "course": "Calculus I (Demo)",
        "course_id": "DEMO-CALC"
      },
      "related_bricks": [
        { "brick_id": "2026-09-07_limits#b004", "title": "四步模板", "kind": "method", "relation": "extension" }
      ],
      "corner_cases": [
        { "label": "去心邻域", "sample_note": "定义不要求 f 在 a 点有定义", "guard_tip": "不要代入 x=a" }
      ]
    }
  ]
}
```

校验规则：

- `brick_count` 必须等于 `bricks` 长度；`brick_id` 文件内唯一且非空；
- `kind` 现用取值：`definition` / `theorem` / `method` / `pitfall` / `analysis`
  （自由字符串，消费端不得硬编码拒绝未知值）；
- `related_bricks[].relation`：`extension` / `contrast` 等自由字符串；
- 可选 `tier`（自由字符串，缺省视为活跃）：`archive_detail` 表示归档层，
  砖块仍保留在 library / 看板 / 笔记与检索索引中，但不进入每日冲刺队列、
  `GET /api/recall` 与掌握度分母；`GET /api/board` 的砖块行透出 `tier`。
  其它取值（如 `T1_core` / `T2_gap_fill`）仅作分层标记，照常进入默认队列；
  极简卡还可附带 `id` / `type` / `keywords` / `answer_brief` / `mnemonic` /
  `teacher_star` / `past_freq` / `verify_in_class` 等扩展字段，消费端原样保留。

`bricks/bricks_index.json`（课程级索引，可由 bricks 文件重建）：

```json
{
  "schema_version": "1.0",
  "course_slug": "calculus-1",
  "generated_at": "2026-09-15T21:00:00+08:00",
  "counts": { "lectures": 2, "bricks": 7 },
  "lectures": [
    {
      "lecture_stem": "2026-09-07_limits",
      "date": "2026-09-07",
      "bricks_file": "2026-09-07_limits.bricks.json",
      "brick_count": 4,
      "bricks": [
        { "brick_id": "2026-09-07_limits#b001", "kind": "definition", "title": "ε-δ 极限定义的三个量词" }
      ]
    }
  ]
}
```

> `python -m src.bricks build` 会从 `sessions_index.json` 指向的讲义 Markdown
> **确定性**重建各讲 `.bricks.json`（同一输入产生相同的 `brick_id` 与内容），
> 并在总索引中附加 `title` / `source_id` / `source_kind`（来自 sessions_index）；
> 正课与习题课（`lecture` / `recitation`）统一聚合。

### 3.4 `mastery.json`

对齐上游 `brick_mastery.json`（schema 1.0）。记录以 `brick_id` 为键：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-09-15T22:00:00+08:00",
  "bricks": {
    "2026-09-07_limits#b001": {
      "status": "green",
      "lookup_count": 6,
      "wrong_count": 0,
      "updated_at": "2026-09-15T21:30:00+08:00",
      "course_id": "DEMO-CALC",
      "interval_days": 7.0,
      "ease_factor": 2.6,
      "reps": 3,
      "due_at": "2026-09-22",
      "last_reviewed_at": "2026-09-15T21:30:00+08:00"
    }
  }
}
```

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `status` | `""` \| `red` \| `yellow` \| `green` | `""` | 加载时接受中文别名（红/黄/绿/不会/模糊/掌握…）并规范化 |
| `lookup_count` / `wrong_count` / `reps` | int | `0` | 非负 |
| `interval_days` | float | `0.0` | 非负，保留 3 位小数 |
| `ease_factor` | float | `2.5` | 下限 `1.3` |
| `due_at` / `last_reviewed_at` | str \| null | `null` | 到期 / 最近复习 |
| `updated_at` / `course_id` | str | `""` | — |

### 3.5 `cheatsheets/`：固定文件名原子覆盖

| 文件名 | 用途 |
| --- | --- |
| `<course_slug>_cheatsheet.md` | 主速查表 Markdown（KaTeX 公式原样保留） |
| `<course_slug>_cheatsheet.tex` | 主速查表 LaTeX（深度安全双栏） |
| `<course_slug>_cheatsheet.pdf` | 主速查表 PDF（编译成功时原子覆盖） |
| `<course_slug>_weak_pack.md` | 薄弱点汇编 Markdown（红/黄 + 错题联动砖块） |
| `<course_slug>_weak_pack.tex` | 薄弱点汇编 LaTeX |
| `<course_slug>_weak_pack.pdf` | 薄弱点汇编 PDF |

编译语义（`python -m src.compendium build`）：

1. 读取 `bricks_index.json`、`mastery.json`、`wrong_book.json` 与上游
   `compendium_manifest.json`（只读），支持 `--only-kinds` 与 `--weak-only`；
2. 先渲染并原子写出 `.md` / `.tex`；PDF 在**临时目录**编译，成功后经
   `src/common/atomic.py` 原子覆盖固定文件名；
3. 无 TeX 环境或编译失败时：**保留原有可用 PDF**，Markdown/TeX 降级版照常更新，
   编译状态写入命令输出的 `pdf.status`（`ok` / `missing_xelatex` /
   `compile_failed` / `skipped`）；
4. LaTeX 正文经过净化器（危险命令移除、环境/分组/花括号平衡校验），
   不平衡的砖块降级为纯文本提示，双栏切分以砖块为原子单元，杜绝跨栏断组；
5. `workspace.json` 配置了非空 `sync_dir` 时，构建结束自动把最新 PDF
   原子复制到该目录（同名覆盖）。

- 文件名固定，不做多版本目录；任何一次构建都整体原子覆盖（不保留历史，
  历史请依赖 git 或外部备份）；
- 允许未来增加新的固定名，但必须登记在本表。

### 3.6 `knowledge_map/kp_sources.json`

知识点 → 多源页码映射骨架；`init-course` 会生成空 `by_kp_id` 的骨架，
页面映射由后续（或人工）填充。

```json
{
  "schema_version": "1.0",
  "course_slug": "calculus-1",
  "generated_at": "2026-09-15T21:00:00+08:00",
  "textbook_page_offset": 12,
  "offset_formula": "printed_page = physical_page + 12",
  "sources": {
    "textbook": {
      "kind": "textbook",
      "path": "textbook.pdf",
      "title": "Calculus Made Fictional (Demo)",
      "page_offset": 12
    },
    "bindings": [
      { "source_id": "calc-lecture", "kind": "lecture", "layout": "core_output", "prefix": "CALC", "file_glob": "*.md" }
    ]
  },
  "by_kp_id": {
    "kp-calc-limits-01": {
      "kp_id": "kp-calc-limits-01",
      "name": "ε-δ 极限定义",
      "exam_priority": 1,
      "sources": [
        {
          "source_id": "textbook",
          "kind": "textbook",
          "physical_page_start": 39,
          "physical_page_end": 41,
          "printed_page_start": 51,
          "printed_page_end": 53,
          "page_offset": 12
        },
        {
          "source_id": "calc-lecture",
          "kind": "lecture",
          "session_id": "2026-09-07_limits",
          "notes_markdown": "CALC/2026-09-07_limits/limits.md"
        }
      ]
    }
  },
  "coverage_summary": { "total_kps": 3, "with_textbook": 3, "with_lecture": 3, "with_recitation": 1 }
}
```

关键语义：

- `textbook_page_offset`：**印刷页码 = PDF 物理页码 + offset**；
  每个 `textbook` 引用同时记录物理/印刷起止页，并以 `page_offset` 固化当时的
  offset，避免日后修改课程配置导致历史映射漂移；
- `by_kp_id` 的键必须等于条目内 `kp_id`；`sources[]` 可混合
  `textbook` / `lecture` / `recitation` 引用；
- `coverage_summary` 是派生统计：`total_kps` 与各来源覆盖数。

#### 3.6.1 `knowledge_map/oj_pool.json`（可选：完整 OJ 题池导出）

Study Pack 1.1.3 起，机试看板 / OJ 模考可合并读取同目录下可选的完整题池
导出（例如由外部私有桥接从原始 OJ 缓存导出）；文件不存在或损坏时忽略，
自动回退到 `kp_sources.json` 的 OJ 旁挂题目列表。写入方只导出原始 OJ 数据，
不写入公开仓库、不修改 `review_state.json`：

```json
{
  "schema_version": "1.0",
  "course_slug": "intro-cs",
  "course_id": "<opaque id>",
  "source": "oj_pool",
  "generated_at": "2026-12-18T10:00:00+08:00",
  "problem_count": 2,
  "hint_count": 6,
  "summary": { "source": "local_oj_cache" },
  "oj_pool": [
    {
      "problem_id": "p-example-1",
      "source": "oj",
      "unit": "阶段练习",
      "problem_no": 1,
      "title": "网格模拟签到",
      "url": "https://example.edu/oj/p-example-1",
      "latex": "题干 ……",
      "statement_truncated": false,
      "reference_hint": "参考思路",
      "local_solved": false,
      "hints": [
        {"step": 1, "hint": "提示一"},
        {"step": 2, "hint": "提示二"},
        {"step": 3, "hint": "提示三"}
      ],
      "hint_count": 3,
      "algorithm_bucket": "模拟"
    }
  ]
}
```

- `oj_pool[]` 与 `kp_sources.json` 旁挂条目共用同一套通用 OJ 条目识别逻辑
  （`source == "oj"`、`problem_id`、`algorithm_bucket`、三条 `hints`），
  按 `problem_id` 去重合并：已有 `problem_id` 的打卡进度 / 提示等级 / 根因
  标签保持不变，提示更全或分类更具体的一侧补全缺省字段；
- T1–T4 分档由 `algorithm_bucket` 映射：T1 签到模拟（模拟 / 数组矩阵 /
  通用）、T2 枚举与字符串（字符串 / 枚举 / 排序 / 位运算 / 高精度 /
  栈队列 / 数论数学）、T3 搜索与递归（递归 / 图搜索 / 链表结构体）、
  T4 贪心与基础 DP（贪心 / 动态规划）；
- `problem_count` / `hint_count` 与 `summary` 仅作诊断参考，实际题量 /
  提示数按合并后的去重结果计算并回填到 `GET /api/coding_board` 与
  `GET /api/exam` 的 `oj` 统计中。

### 3.7 `bank/question_bank.json`

```json
{
  "schema_version": "1.0",
  "course_slug": "calculus-1",
  "updated_at": "2026-09-15T22:10:00+08:00",
  "next_id": 4,
  "questions": [
    {
      "question_id": "q-0001",
      "title": "用 ε-δ 定义证明线性函数的极限",
      "chapter": "limits",
      "stem_md": "设 f(x)=3x+1。用 ε-δ 定义证明 ……",
      "answer_md": "对任意 ε>0，取 δ=ε/3 ……",
      "hints": [
        "先展开 |f(x)-7|，提取 |x-2| 的因子。",
        "令 3|x-2|<ε，得到 |x-2|<ε/3。",
        "取 δ=ε/3，回代验证量词顺序。"
      ],
      "tags": ["limits", "epsilon-delta"],
      "brick_ids": ["2026-09-07_limits#b001"],
      "difficulty": 2,
      "source": { "kind": "import", "file": "limits_drills.md", "ref": "" },
      "created_at": "2026-09-07T22:00:00+08:00",
      "updated_at": "2026-09-07T22:00:00+08:00"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `question_id` | str | 唯一；缺省导入时分配 `q-%04d` |
| `title` | str | 显示标题；缺省取题干首行前 60 字 |
| `chapter` | str | 可选章节标识（如 `limits`），模拟考按章节抽题 |
| `stem_md` / `answer_md` | str | Markdown 题干 / 答案（支持 KaTeX） |
| `hints` | list[str] | **恰好 3 级渐进提示**（可空串占位，顺序由浅入深） |
| `tags` | list[str] | 自由标签（OJ 模式识别 `oj/programming/code/编程/机试`） |
| `brick_ids` | list[str] | 可选；关联知识砖块，答错时联动降低掌握度权重 |
| `difficulty` | int | 1–5 |
| `source` | obj | `{kind, file, ref}` 溯源 |
| `exam_scope` | str | 可选；三档考试范围标签 `core`（主考区）/ `prereq`（先导工具区）/ `excluded`（屏蔽区）；缺省/空串按 `core` 兼容 |
| `scope_verify` | bool | 可选；`true` 表示范围判定存疑、待人工确认；序列化时仅在为真时写出 |
| `created_at` / `updated_at` | str | ISO 8601 |

`next_id` 为下一个自动编号候选值（只增不减）。

**考试范围三档闸门**：`exam_stats` 的 `questions` 计数、`/api/exam` 题目索引与
`create_paper` / `select_questions` 默认只抽 `core`（未标注的旧题按 `core` 兼容），
`excluded` 永远过滤；`prereq` 仅在显式 `include_prereq=True`（动作 `exam.paper` 参数
`include_prereq`、`python -m src.exam paper --include-prereq`）时按需拉入。
`QuestionItem` 读写原样保留 `exam_scope` / `scope_verify`（`ExamView` 题目行透出 `exam_scope`）。

#### 3.7.1 导入源格式

Markdown 题集（`import-questions --input *.md`）：

```markdown
## 题目 1：标题
tags: limits, epsilon-delta
chapter: limits
bricks: 2026-09-07_limits#b001, 2026-09-07_limits#b004
difficulty: 2

题干 Markdown……

### 答案

答案 Markdown……

### 提示 1
……
### 提示 2
……
### 提示 3
……
```

- 题目块以二级标题 `## ` 开始（`###` 为块内小节）；
- `tags:` / `chapter:` / `bricks:` / `难度:` 元数据行必须紧跟标题
  （`bricks:` 兼容别名 `砖块:` / `brick_ids:`）;
- 答案标题别名：`答案` / `参考答案` / `解析` / `Answer` / `Solution`；
- 提示标题：`### 提示 N` / `### Hint N`（`N` 可为 1–3 或 一/二/三）。

JSON 题集（`*.json`）：顶层为数组或 `{"questions": [...]}`，单项字段：
`question_id|id`、`title`、`chapter`、`stem|stem_md|question`、
`answer|answer_md|solution`、`hints[]`（或 `hint1..3`）、
`tags`（数组或逗号分隔字符串）、`brick_ids`、`difficulty`、`source_ref`。
导入时逐题校验，不合格条目跳过并计入 `warnings`。

幂等性：**没有显式 `question_id` 的条目每次导入都会分配新 ID**（内容相同的
重复导入会产生新题）；需要幂等时请提供显式 `question_id`，冲突默认跳过，
`--replace` 覆盖旧题（保留 `created_at`）。

#### 3.7.2 FTS5 索引 `bank/kb_fts.sqlite`

- 由 `import-questions` 重建；临时库构建成功后 `os.replace` 原子替换；
- 表 `questions_fts(question_id UNINDEXED, title, stem, answer, tags)`，
  另附 `meta_kv(key, value)` 记录 `schema_version` 与 `tokenizer`；
- 分词器：优先 `trigram`（对中文子串友好，查询 ≥3 字符），不支持时回退
  `unicode61`；
- 索引为运行期产物：`.gitignore` 已排除，不得提交。

### 3.8 `bank/wrong_book.json`

```json
{
  "schema_version": "1.0",
  "course_slug": "calculus-1",
  "updated_at": "2026-09-15T22:10:00+08:00",
  "items": [
    {
      "question_id": "q-0002",
      "wrong_count": 2,
      "last_wrong_at": "2026-09-15 21:10",
      "due_at": "2026-09-17",
      "status": "red",
      "note": "放缩时忘记说明 n>0。"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `question_id` | str | 指向 `question_bank.json` |
| `wrong_count` | int | 累计错误次数 |
| `last_wrong_at` | str | `YYYY-MM-DD HH:MM` |
| `due_at` | str | 下次重练日期 |
| `status` | str | 掌握度（同 mastery 三色） |
| `note` | str | 错因备注 |

### 3.9 `bank/exams/`：模拟试卷快照

`python -m src.exam paper` 生成 `<exam_id>.json`（机器可读）与
`<exam_id>.md`（不含答案与提示的笔试卷面）：

```json
{
  "schema_version": "1.0",
  "exam_id": "calculus-1-written-20261211-090000-82758f",
  "course_slug": "calculus-1",
  "mode": "written",
  "generated_at": "2026-12-11T09:00:00+08:00",
  "seed": 42,
  "filters": { "chapters": ["limits"], "tags": [], "limit": null, "include_prereq": false },
  "duration_min": 120,
  "counts": { "questions": 2, "points_total": 100 },
  "questions": [
    {
      "question_id": "q-0001",
      "title": "用 ε-δ 定义证明线性函数的极限",
      "chapter": "limits",
      "tags": ["limits", "epsilon-delta"],
      "difficulty": 2,
      "exam_scope": "core",
      "points": 50,
      "stem_md": "……"
    }
  ],
  "warnings": []
}
```

- `mode`：`written`（笔试卷，默认 8 题 / 120 分钟，总分 100）或
  `oj`（限时编程模式，默认 4 题 / 90 分钟，优先选带 `oj/programming/code/编程/机试`
  标签的题目）；
- 抽题使用 `seed` 控制的确定性加权采样：红/黄掌握度与错题会提高权重，
  相同 `seed` 与题库产生相同题目序列；
- 范围闸门：`filters.include_prereq` 默认 `false`（只抽 `exam_scope=core` 或未标注题，
  `excluded` 永远过滤）；设为 `true` 时额外允许 `prereq`；题行透出 `exam_scope`；
- `exams/` 为快照目录，可随时清理；不会影响 `question_bank.json`。

### 3.10 掌握度 SRS 与每日冲刺

`mastery.json` 的 `due_at` 建议使用 ISO 8601 时间（加载时兼容 `YYYY-MM-DD`）。
`python -m src.bricks review` 与模拟考联动都遵循同一调度：

| 评分 | 间隔 | ease | 状态 |
| --- | --- | --- | --- |
| `again`（忘） | 0.5 天 | −0.2（下限 1.3） | red |
| `hard`（模糊） | `max(1, interval×1.2)` 天 | −0.15 | yellow |
| `good`（会） | 首次 1 天、第二次 3 天，之后 `interval×ease` | 不变 | green |

- 每次评分 `lookup_count + 1`；答题错误的联动评分额外 `wrong_count + 1`；
- 每日冲刺（`python -m src.bricks sprint`）按
  **到期红 > 到期黄 > 未复习 pitfall/theorem > 其余未复习** 抽取，
  `reason` 取值 `red_due` / `yellow_due` / `new_key_brick` / `new_brick`；
  `tier=archive_detail` 的归档砖块不计入队列与掌握度统计（看板 / 检索仍可见）；
- 输出的 `days_left` 来自 `course_meta.json` 的 `exam.date`。

### 3.11 `compendiums/`：合订本与资料汇编

Study Pack 1.1 起，每门课程空间可维护汇总型 PDF 资料：

```text
courses/<semester>/<course_slug>/compendiums/*.pdf   # 文件本体
plugin_data/study_pack/compendiums.json             # 索引（唯一事实来源）
```

索引条目字段：

| 字段 | 说明 |
| --- | --- |
| `id` | `cp-` 前缀的稳定标识 |
| `space_id` | 课程空间 slug |
| `title` | 展示标题 |
| `kind` | `compendium`（完整合订本）/ `cheatsheet`（精简速查表）/ `compilation`（背诵 / 讲义汇编；标题或文件名含「习题」时展示为独立的 `习题汇编` 语义徽章，持久化 kind 不变） |
| `source` | `uploaded`（本地上传）/ `bound`（用户装订）/ `generated`（智能汇编）/ `synced`（外部同步） |
| `file_path` | 工作区相对路径，必须位于该课程 `compendiums/` 内 |
| `page_count` / `size_bytes` | 页数与字节数 |
| `updated_at` | ISO 8601 时间 |
| `original_name` | 上传时的原始文件名（可选） |

写入要点：

- 上传走二进制 `POST /api/compendiums/upload`（`Content-Type: application/pdf`，
  ≤ 64 MB），校验 `%PDF-` 文件头并用 `pypdf` 读取页数；
- 装订 / 智能汇编分别写入可点击的 PDF 目录书签（分册标题 / 讲次标题）；
- 读取统一经 `/api/file?root=compendiums`，宿主校验根目录白名单与路径越界；
- 删除仅允许 `uploaded` / `bound` / `generated`，`synced` 由同步流程维护。

### 3.12 `plugin_data/study_pack/review_state.json`

Study Pack 1.1.2 起，复习模式扩展状态独立存放（原子写 + 文件锁，不修改
既有 `bricks` / `mastery.json` / `wrong_book.json`）：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-17T09:00:00+08:00",
  "courses": {
    "<course_slug>": {
      "independent": {
        "checklist": [{"id": "c-1a2b3c4d", "text": "自填备考事项",
                       "done": false, "created_at": "…", "done_at": ""}],
        "resources": [{"id": "r-1a2b3c4d", "label": "资料名",
                       "url": "https://example.edu/guide", "created_at": "…"}]
      },
      "coding": {
        "problems": {"<problem_id>": "independent_ac | hint_ac | redo"},
        "hint_levels": {"oj-<problem_id>": 1},
        "root_causes": {
          "wrong:oj-<problem_id>": {"verdict": "WA | TLE | RE",
                                     "tags": ["边界特判"], "updated_at": "…"},
          "brick:<brick_id>": {"verdict": "", "tags": ["数组越界"]}
        }
      }
    }
  }
}
```

- `independent` 清单支持 `add` / `toggle` / `update` / `remove` / `clear_done`，
  资料入口支持 `add` / `remove`（动作 `independent.checklist` /
  `independent.resource`）；不预置固定题型，空清单 / 空入口合法；
- `coding` 题型状态支持手动标记（动作 `coding.mark`）与模考结果联动：
  答错 → `redo`；答对且抽过提示 → `hint_ac`；答对且未看提示 →
  `independent_ac`。错题 / 红砖根因标签通过 `coding.rootcause` 写入
  （`verdict`: `WA` / `TLE` / `RE`；`tags`: `边界特判`、`多测未清零`、
  `数组越界`、`复杂度超时`、`题意漏读`）；
- `coding` 看板与 OJ 模考复用 `knowledge_map/kp_sources.json` 的
  `by_kp_id[*]` 下 OJ 旁挂题目列表（条目 `source == "oj"`，`hints` 恰好 3 级）
  以及可选的 `knowledge_map/oj_pool.json` 完整题池导出（按 `problem_id`
  去重合并，导出缺失时回退旁挂列表）作为题目池；本地题库仍保留供笔试 /
  检索与兜底。

---

## 4. 监控与消息

### 4.1 `watch_rules.json`

兼容上游 `web_watch_rules.example.json`（无 `schema_version` 也能加载），
并扩展为通用公开数据源规则（`rss` / `github_release` / `html_selector`）。

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `schema_version` | str | `"1.0"` | 可省略 |
| `enabled` | bool | `false` | 总开关；停用时 `run` 只返回提示（可用 `--target` 强制） |
| `notify` | bool | `true` | 预留：命中后是否自动入通知队列 |
| `timeout_sec` | int | `10` | 单次抓取超时 |
| `min_interval_sec` | int | `900` | 同一目标最小轮询间隔 |
| `allow_past` | bool | `false` | 是否保留截止时间已过的事件 |
| `keywords` | list[str] | `[]` | 全局关键词白名单（与目标关键词取并集） |
| `targets` | list | `[]` | 数据源列表（字段见下） |

`targets[]` 公共字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `name` | str | 目标唯一名（事件去重/状态键） |
| `type` | str | `rss` / `github_release` / `html_selector`；缺省按 URL 推断 |
| `course` | str | 事件关联的 `course_slug`（DDL 归并使用） |
| `url` | str | 公开页面 / 订阅源 / API 地址 |
| `keywords` | list[str] | 目标级关键词（与全局并集；为空则不过滤） |
| `min_interval_sec` / `allow_past` / `timeout_sec` | — | 覆盖全局设置 |

各类型专属字段：

| type | 专属字段 |
| --- | --- |
| `rss` | 无（支持 RSS 2.0 与 Atom） |
| `github_release` | `repo: "owner/name"`；`kind: "releases"`（默认）或 `"tags"`；`url` 可覆盖 API 地址 |
| `html_selector` | `selector`（必填，如 `li.notice`）；`link_selector`（默认 `a`）；`title_selector`；`date_selector`；`published_selector`；`base_url` |

引擎行为（`python -m src.watchers run`）：

1. **关键词白名单**：标题+摘要命中任一关键词才保留；未配置关键词时全部保留；
2. **日期提取**：支持 `2026-09-28`、`2026/9/28`、`2026年9月28日`、
   `9月28日`、`Sep 28, 2026`、`28 Sep 2026 11:59 PM` 等，可带 `HH:MM`；
   优先取「截止/考试/报名/due/deadline」提示词之后的日期；无年份的月日
   按今年推断，已过去则顺延明年（最多 180 天）；
3. **过期跳过**：提取出的截止时间早于当前时间且未开 `allow_past` → 丢弃；
4. **去重**：`event_id = evt-<sha1(source_type|target|uid/url)[:12]>`，
   与既有 `watch_events.json` 及同批事件比对；
5. **DDL 归并**：带 `due` 的事件按 `(course,title,due)` 或 `link` 幂等匹配
   `ddls.json`，命中则只回填 `ddl_id`，未命中才新增（`status=pending`，
   `source_label=watch:<target>`）；事件状态置为 `queued`；
6. **状态**：`state/watch_state.json` 记录每个目标的 `last_run_at`、
   `last_status`、`recent_event_ids`；轮询间隔内未 `--force` 则跳过。

```json
{
  "schema_version": "1.1",
  "enabled": false,
  "notify": false,
  "timeout_sec": 10,
  "min_interval_sec": 900,
  "allow_past": false,
  "keywords": ["exam", "deadline", "取消"],
  "targets": [
    {
      "name": "Demo RSS Notices",
      "type": "rss",
      "course": "calculus-1",
      "url": "https://example.edu/feeds/notices.xml",
      "keywords": ["deadline", "exam"]
    },
    {
      "name": "Demo Public Releases",
      "type": "github_release",
      "course": "intro-cs",
      "repo": "example/demo-course-tools",
      "kind": "releases"
    },
    {
      "name": "Demo Course Notices",
      "type": "html_selector",
      "course": "calculus-1",
      "url": "https://example.edu/notices/calculus-1",
      "selector": "li.notice",
      "link_selector": "a",
      "date_selector": ".date"
    }
  ]
}
```

### 4.2 `watch_events.json`

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-09-21T09:00:00+08:00",
  "events": [
    {
      "event_id": "evt-demo-0001",
      "target": "Demo Course Notices",
      "course": "calculus-1",
      "title": "Problem Set 2 released (Demo)",
      "url": "https://example.edu/notices/calculus-1/ps2",
      "summary": "Problem Set 2 已发布，截止 2026-09-28 23:59。",
      "published_at": "2026-09-21",
      "detected_at": "2026-09-21 09:00:00",
      "status": "confirmed",
      "matched_keywords": ["deadline"],
      "ddl_id": 2,
      "due": "2026-09-28 23:59",
      "source_type": "html_selector"
    }
  ]
}
```

- `event_id` 唯一；加载兼容 `id` 别名；
- `status`：`new` / `queued` / `confirmed` / `ignored` / `dropped`；
- `due`：自动提取的截止时间（`YYYY-MM-DD[ HH:MM]`），可为空串；
- `source_type`：`rss` / `github_release` / `html_selector`；
- `ddl_id`：已归并进 `ddls.json` 后指向其 `id`（事件同时置为 `queued`），
  否则 `null`。

### 4.3 `ddls.json`

顶层为**数组**（兼容 `{"items": [...]}` 包裹）。

```json
[
  {
    "id": 2,
    "course": "calculus-1",
    "title": "Problem Set 2（演示）",
    "due": "2026-09-28 23:59",
    "status": "pending",
    "time_precision": "exact",
    "repeat": "",
    "source_label": "demo site 09-21",
    "due_confirmed": true,
    "confirmed_at": "2026-09-21 09:10"
  }
]
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | int | 正整数，全局唯一 |
| `course` | str | 关联 `course_slug`（或上游课程别名） |
| `title` | str | 必填 |
| `due` | str | `YYYY-MM-DD[ HH:MM]`，结束 / 截止时间基准 |
| `start_at` | str | 可选起始时间 `YYYY-MM-DD[ HH:MM]`；留空表示仅设截止时间；与 `due` 同时存在时必须 `start_at <= due`；`kind=event` 且带 `start_at` 时，早报/提醒/分桶/排序以 `start_at` 为锚点，`due` 仅作结束时间 |
| `status` | str | `pending` / `completed` / `dropped` / `cancelled` / `archived` |
| `completed_at` / `completed_by` | str | 完成时间 / `manual`、`auto-sweep` 等 |
| `time_precision` | str | `exact` / `period` / `date_only` / `fallback` / `""`；任何抓取日/明日 23:59 兜底时间必须标 `fallback`，禁止标 `exact` |
| `repeat` | str | `daily` / `weekly` / `monthly`；空串为一次性待办 |
| `semester` | str | 可选学期路由；空串按 `course` 绑定的学期自动映射 |
| `source_label` / `source` | str | 来源标签（邮件、网页通知、录播…） |
| `kind` | str | `homework` / `event` / …（自由字符串） |
| `place` | str | 地点（考试/活动） |
| `link` / `published_at` | str | 来源链接与发布日期 |
| `due_confirmed` / `confirmed_at` / `last_action_at` | bool\|null / str / str | 确认状态 |
| `summary` / `note` / `quote` | str | 摘要 / 备注 / 原文引用 |
| `lecture_date` / `timestamp` | str | 音频/录播溯源 |
| `category` / `inferred_due` / `early_lecture` | str / bool\|null / bool\|null | 分类与推断标记 |
| `source_notes` / `sources` | list[str] | 多来源备注 / 来源类型 |

> 上游 `ddls.json` 中的其余字段（见真实样例）均被加载器容忍；缺失字段取
> 上表默认值。未知 `status` 视为契约错误。

### 4.4 `notify_queue.json`

对齐上游队列（version 1）：

```json
{
  "version": 1,
  "items": [
    {
      "id": "20260913080000-demo00000001",
      "target": "demo-channel",
      "content": "【演示】今日复习提醒……",
      "file_path": "",
      "image_path": "",
      "fallback_text": "",
      "priority": "normal",
      "webhook_sent_at": "",
      "webhook_type": "",
      "webhook_error": "",
      "timestamp": "2026-09-13 08:00:00",
      "status": "sent",
      "attempts": 1,
      "sent_at": "2026-09-13 08:00:05",
      "last_error": "",
      "last_cause": "",
      "origin": "demo",
      "tag": "Demo_Brief",
      "key": "demo:brief:2026-09-13",
      "sender_opts": {},
      "updated": "",
      "reused": false,
      "archived": false,
      "archived_at": "",
      "archive_reason": ""
    }
  ]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | 唯一（时间戳+随机后缀） |
| `target` / `content` | str | 收件目标 / 正文 |
| `file_path` / `image_path` / `fallback_text` | str | 附件路径 / 图片 / 降级文本 |
| `priority` | str | 规范值 `urgent` / `normal` / `digest`；兼容别名 `crit/high→urgent`、`low/info→digest` |
| `webhook_sent_at` / `webhook_type` / `webhook_error` | str | webhook 结果 |
| `timestamp` | str | 入队时间 |
| `status` | str | `pending` / `queued` / `sending` / `sent` / `dropped` / `failed` / `skipped` |
| `attempts` / `sent_at` | int / str\|null | 尝试次数 / 发送时间 |
| `last_error` / `last_cause` | str | 最近错误与原因码 |
| `origin` / `tag` / `key` | str | 来源 / 标签 / 幂等键 |
| `sender_opts` | obj | 发送器选项（`timeout` 等） |
| `updated` / `reused` | str / bool | 复用与更新时间 |
| `archived` / `archived_at` / `archive_reason` | bool / str / str | 归档信息 |

队列语义（`python -m src.notifier`）：

1. **入队状态**：普通入队为 `queued`；`--confirm` 入队为 `pending` 并写入
   待确认记录；`flush` 只发送 `queued`；
2. **去重键防抖**：同 `key` 已存在 `pending/queued/sending/sent` 条目时跳过
   （`--force` 绕过）；
3. **digest 折叠**：新条目为 `digest` 且同 `(target, tag)` 已有待发 digest 时，
   内容以 `\n\n---\n\n` 合并进原条目（`reused=true`）；`queue fold` 可手动
   合并所有待发 digest；
4. **发送与重试**：按 `urgent > normal > digest` 顺序发送；失败累计
   `attempts`，达到 3 次置 `failed`；通道未配置时不增加尝试次数，保留
   `queued` 并记录 `last_cause=channel_unavailable`；
5. **通道**：`bark`（GET/POST）、`webhook`（JSON POST）、`telegram`（Bot API）、
   `smtp`；凭证可用环境变量或 `workspace.json.notifier.channels` 配置
   （环境变量优先），不含任何桌面客户端 UI 自动化。

待确认状态 `state/notify_pending_confirm.json`：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-11T09:00:00+08:00",
  "pending": [
    {
      "confirm_id": "confirm-demo0001",
      "item_id": "20261211090000-demo0001",
      "tag": "Demo",
      "summary": "前 120 字摘要",
      "created_at": "2026-12-11T09:00:00+08:00",
      "expires_at": "2026-12-11T09:05:00+08:00"
    }
  ]
}
```

- 批准 → 对应条目 `pending→queued`；拒绝 → `dropped`（`last_cause=user_cancelled`）；
- 过期未处理 → 条目自动 `dropped`（`last_cause=confirm_expired`）。

### 4.5 日历与晨间简报输出

**`calendar.ics`**（`python -m src.planner ics`）：

- RFC 5545 文本，CRLF 行尾、75 字节折行（续行前导空格）；
- 事件来源：未完成 DDL（`UID: ddl-<id>@folioforge.local`）与各课程
  `course_meta.json` 的考试日期（`UID: exam-<slug>@folioforge.local`）；
- 时间：带钟点的 DDL 用浮动本地时间，仅日期用全天事件（`VALUE=DATE`，
  `DTEND` 为次日）；
- 可选同步：`workspace.json.calendar.sync_path`（外部文件/目录，原子复制）；
  `calendar.gist`（GitHub Gist PATCH，凭证只读环境变量
  `STUDY_WORKBENCH_GIST_TOKEN` 或 `GITHUB_TOKEN`；内容指纹见
  `state/calendar_sync.json`，未变化时跳过推送）。

**`briefs/morning_brief_<YYYY-MM-DD>.{md,txt,html}`**（`python -m src.planner brief`）：

- 汇总各课程每日冲刺砖块数与掌握度分布（调用 `src.bricks.daily_sprint`）、
  逾期/24h/7 天 DDL 分档、最新 `watch_events`、可选天气文本钩子；
- 天气钩子：`workspace.json.brief.weather_command`（字符串数组，标准输出作为
  纯文本）；失败仅提示，不阻断简报；
- HTML 预览：存在可选 `markdown` 依赖时渲染表格，否则降级为转义 `<pre>`。

### 4.6 健康监控、智能解析与外部同步状态

**`state/health_reports.json`**（插件心跳）：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-13T10:00:00+08:00",
  "plugins": {
    "study_pack": {
      "study_pack.bricks": {
        "status": "healthy", "summary": "2 个课程、4 个讲次、13 块知识砖。",
        "metrics": {"bricks": 13}, "reported_at": "2026-12-13T09:59:00+08:00"
      }
    }
  }
}
```

- 状态只有 `healthy / degraded / stale / error`；`GET /api/v1/health` 聚合
  2 项宿主基础探针、所有 `enabled` 插件的 `health_checks` 与外部连接器探针；
- 插件通过生命周期 `ctx["host_api"].report_health(check_id, status, summary, metrics)`
  上报；宿主也会调用清单声明的 `handler` 做实时探测。

**可选 Core 引擎判定**：`local-study-core`（8768）未常驻时，只要
`FOLIOFORGE_STUDIO_HOME`（或默认同级目录）下的入口存在且
`state/core_engine_status.json` 最近 24 小时无失败记录，即判定
`healthy` 并标注「按需待命（Standby）」；仅当显式配置的路径不可达或最近
任务报错时才降级。唤醒结果由 `POST /api/v1/studio/open` 自动记录。

**`state/health_external.json`**（外部连接器探针，TTL 续报）：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-13T16:00:00+08:00",
  "probes": {
    "external.im_bridge": {
      "label": "外部通道连接器", "group": "private-connector",
      "status": "healthy", "summary": "监听器运行中",
      "metrics": {"listener_processes": 1},
      "reported_at": "2026-12-13T16:00:00+08:00",
      "expires_at": "2026-12-13T17:00:00+08:00",
      "ttl_seconds": 3600
    }
  }
}
```

- `POST /api/v1/health/report` 接受单个探针或 `{"probes": [...]}`；
  必填 `probe_id`（小写 slug）与 `status`，其余字段可选；
- `ttl_seconds` 默认 900，范围 30–604800；超过 `expires_at` 未续报的探针
  在聚合结果中自动显示为 `stale`，原记录保留供排查；
- Web（8765）与网关（8766）使用同一套 Bearer Token 鉴权；本机免密模式下
  仅回环地址可写入。

**`state/affairs_parse.json`**：智能解析的 300 秒核对记录（`token` /
`expires_at` / 结构化字段）；`POST /api/v1/affairs/parse` 生成，
`POST /api/v1/affairs/confirm` 在有效期内写入 DDL，过期需重新解析。

**`state/sync_status.json`**（可选，外部脚本 / 插件上报）：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-13T08:00:00+08:00",
  "sources": [
    {"source": "外部轮询示例", "status": "ok",
     "last_run_at": "2026-12-13T08:00:00+08:00", "next_run_at": "",
     "items_found": 2, "summary": "拉取 2 条公告",
     "highlights": ["高优先：考试安排"]}
  ]
}
```

`status` 建议使用 `ok / degraded / error / idle`；宿主只做通用展示，不绑定
邮箱、IM 或任何私有协议。

### 4.7 周期课表 `timetable.json`

按学期分桶的每周固定课程；日期由 `semesters.json` 的 `start_date` 计算
（第 1 教学周从开学日当天开始，周一为每周首日）。

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-13T19:30:00+08:00",
  "semesters": {
    "2026-2027-fall": {"entries": [
      {"id": "tt-1a2b3c4d", "title": "高等数学（示例）", "space_id": "math-1",
       "weekday": 2, "start_time": "08:00", "end_time": "09:50",
       "location": "教一 101", "weeks": [11, 12, 13, 14, 15, 16], "note": ""}
    ]}
  }
}
```

- `weekday` 1–7（周一到周日）；`weeks` 为生效教学周列表；
- `space_id` 可关联 `courses.json` 里的空间；空串表示不归属具体空间；
- 对外派生字段（只读）：`weeks_text`（`11-16` / `11,13,15-16`）、
  `weekday_label`、`dates`（逐周具体日期）与 `rrule`
  （`FREQ=WEEKLY;BYDAY=TU;COUNT=6`，非连续周自动拆段）；
- 导入：`POST /api/timetable/import` 支持 JSON 条目数组与 ICS
  （VEVENT + `RRULE:FREQ=WEEKLY` + `COUNT`/`UNTIL`，按开学日换算教学周）；
- `calendar_sync` 默认把课表与已确认 DDL、考试合并进同一个订阅文件；
  分源模式下课表单独写入 `timetable.ics`。

API：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/timetable` | 当前学期课表、展开日期、今日/下一节高亮 |
| POST | `/api/timetable/save` | 新增 / 更新条目 `{entry: {...}}` |
| POST | `/api/timetable/delete` | 删除条目 `{id}` |
| POST | `/api/timetable/import` | 导入 `{format: "json"\|"ics", content, replace?}` |

---

## 5. CLI 命令与输出规范

统一以 `python -m src.<模块>` 调用；所有命令支持 `--data-dir`（缺省见 1.1），
写命令均原子覆盖，错误退出码为 `2`。

```bash
# 资料入库
python -m src.ingest init-course --data-dir <dir> --slug <slug> --name "<名>" \
  --source "source_id=..;kind=lecture;layout=core_output;root=..;prefix=.."
python -m src.ingest import-questions --data-dir <dir> --course <slug> --input <file.md|json>

# 确定性知识砖块
python -m src.bricks build   --data-dir <dir> --course <slug> [--dry-run]
python -m src.bricks search  --data-dir <dir> --course <slug> \
  --query "<关键词>" [--kind theorem,pitfall] [--section "<章节>"] [--semantic]
python -m src.bricks sprint  --data-dir <dir> --course <slug> [--limit 12]
python -m src.bricks review  --data-dir <dir> --course <slug> \
  --brick-id <id> --rating again|hard|good
python -m src.bricks feynman --data-dir <dir> --course <slug> \
  --brick-id <id> --answer "<费曼解释>" [--no-llm]
python -m src.bricks stats   --data-dir <dir> --course <slug>

# 浓缩速查表
python -m src.compendium build --data-dir <dir> --course <slug> \
  [--only-kinds theorem,pitfall] [--weak-only] [--no-pdf] [--timeout 600]

# 模拟自测
python -m src.exam paper --data-dir <dir> --course <slug> \
  [--chapter limits --chapter derivatives] [--tags a,b] [--limit N] \
  [--mode written|oj] [--duration 90] [--seed 42]
python -m src.exam hint  --data-dir <dir> --course <slug> --question q-0001 --level 1..3
python -m src.exam grade --data-dir <dir> --course <slug> --question q-0001 \
  --result wrong|correct [--note "<错因>"]
python -m src.exam stats --data-dir <dir> --course <slug>

# 公开网页监控
python -m src.watchers list --data-dir <dir>
python -m src.watchers run  --data-dir <dir> [--target "<名称>" ...] \
  [--force] [--dry-run]

# 日程与晨间简报
python -m src.planner ddl list   --data-dir <dir> [--bucket all|pending|overdue|24h|7d]
python -m src.planner ddl add    --data-dir <dir> --title "<标题>" --due "2026-12-20 23:59" \
  [--course <slug> --kind --place --link --note]
python -m src.planner ddl update --data-dir <dir> --id 5 [--title --due --status ...]
python -m src.planner ddl complete --data-dir <dir> --id 5 [--by manual]
python -m src.planner ddl delete --data-dir <dir> --id 5 --yes
python -m src.planner ics --data-dir <dir> [--out <path>] [--no-sync] [--force-sync]
python -m src.planner brief --data-dir <dir> [--date 2026-12-11]

# 多通道通知
python -m src.notifier queue add --data-dir <dir> --content "<正文>" \
  [--priority urgent|normal|digest] [--target webhook] [--tag <标签>] \
  [--key <去重键>] [--confirm] [--title <标题>]
python -m src.notifier queue list --data-dir <dir> [--status queued]
python -m src.notifier queue fold --data-dir <dir>
python -m src.notifier confirm --data-dir <dir> --id <confirm_id>
python -m src.notifier reject  --data-dir <dir> --id <confirm_id>
python -m src.notifier flush   --data-dir <dir> [--channel webhook] [--limit 10] [--dry-run]
python -m src.notifier channels --data-dir <dir>

# 指令网关与 Web 控制台
python -m src.gateway --data-dir <dir> --cmd "/today"
python -m src.gateway --data-dir <dir> --serve [--host localhost] [--port 8766] \
  [--token <token>] [--print-token]
python -m src.web --data-dir <dir> --port 8765 [--lan] [--print-token]
```

关键输出约定：

| 命令 | 主要产物 |
| --- | --- |
| `bricks build` | `bricks/<session_id>.bricks.json` + `bricks/bricks_index.json`（确定性、可复现） |
| `bricks sprint` | 终端输出；`--json` 输出结构化冲刺清单 |
| `bricks feynman` | `--json` 输出评级/命中/遗漏；无 LLM 或 LLM 故障时自动本地规则兜底 |
| `compendium build` | `cheatsheets/<course_slug>_cheatsheet.{md,tex,pdf}` 与 `_weak_pack.{md,tex,pdf}`（见 3.5） |
| `exam paper` | `bank/exams/<exam_id>.json|.md`（见 3.9） |
| `exam grade` | 更新 `wrong_book.json`，联动 `mastery.json`（错误→`again`） |
| `watchers run` | 更新 `watch_events.json`、`ddls.json` 与 `state/watch_state.json`（见 4.1） |
| `planner ics` | `calendar.ics`（可选外部路径 / Gist 同步，见 4.5） |
| `planner brief` | `briefs/morning_brief_<date>.{md,txt,html}`（见 4.5） |
| `notifier flush` | 更新 `notify_queue.json` 状态与 `sent_at/attempts`（见 4.4） |
| `gateway --serve` | `POST /api/bot/command`（见 6.1） |
| `web` | 三基础标签 + 插件动态标签控制台、聊天历史与动作触发（见 6.2） |

---

## 6. HTTP 网关与 Web 控制台契约

### 6.1 `POST /api/bot/command`

网关命令：`python -m src.gateway --data-dir <dir> --serve [--host --port --token]`；
命令行调试：`python -m src.gateway --data-dir <dir> --cmd "/today"`。

- 默认监听 `localhost:8766`；非本机监听必须配置 Token；
- Token 解析顺序：`--token` > 环境变量 `STUDY_GATEWAY_TOKEN` >
  `workspace.json.gateway.token` > `state/gateway_token.txt`；
  配置了 Token 时要求 `Authorization: Bearer <token>`（或 `X-Gateway-Token`），
  否则返回 401；
- 指令请求体 JSON 上限 64KB；导入接口与插件 `api_handlers` 路由上限 128,625,322 字节；
  `GET /health` 无鉴权返回服务状态与可用接口（含 `commands` 路径）；
- 插件的 `api_handlers`（GET / POST）在 8766 与 8765 同路径动态注册；
  POST 插件路由与其它网关 POST 共用 Bearer Token 校验；
- 响应 `message` 为可直接转发到 IM 的纯文本；`confirm` 在自然语言写操作
  待确认时返回 `{id, summary, expires_at}`；
- 请求体可带 `attachment_ids: ["att-..."]`（来自 6.1.4 上传接口）：有效附件路径
  会传给多模态 LLM 上下文并自动追加到当前会话活跃邮件草稿；活跃草稿存在时精确
  「确认 / 发 / 发送 / 取消」走本地快速通道（不调用 LLM）；LLM 可返回邮件工具
  `draft_email` / `mail_confirm` / `mail_cancel` / `mail_update`，响应可携带
  `mail_draft` 结构供前端渲染 `MailDraftCard`。

#### 6.1.1 插件指令发现 `GET /api/bot/commands`

供外部桥接器（如私有 IM 适配器）动态发现插件指令；鉴权与
`POST /api/bot/command` 完全一致，只读、不产生任何副作用：

```json
{
  "ok": true,
  "schema_version": "1.0",
  "plugins": [
    {"id": "study_pack", "name": "学习与考试（Study Pack）",
     "enabled": true, "gateway_commands": []},
    {"id": "habit_pulse", "name": "习惯脉冲（Habit Pulse）",
     "enabled": false,
     "gateway_commands": [
       {"name": "habit", "usage": "/habit [...]", "summary": "习惯打卡：…"}
     ]}
  ],
  "commands": [
    {"plugin_id": "habit_pulse", "plugin_name": "习惯脉冲（Habit Pulse）",
     "name": "habit", "usage": "/habit [...]", "summary": "习惯打卡：…"}
  ]
}
```

- `plugins`：全部已发现插件（含未启用），供“未启用插件”友好提示；
- `commands`：仅启用插件的指令平铺列表（`plugins[].enabled=true` 的子集）；
- 不返回 handler 名等内部实现细节。

请求支持三种形态（`session` 可选，缺省 `default`，用于多轮上下文）：

```json
{"request_id": "req-1", "text": "/today", "session": "wechat:demo"}
{"request_id": "req-2", "command": "/ddl list 24h"}
{"request_id": "req-3", "command": "add_ddl",
 "args": {"course": "calculus-1", "title": "演示任务",
          "due": "2026-12-20 23:59"}}
```

响应：

```json
{
  "ok": true,
  "request_id": "req-1",
  "command": "/today",
  "message": "今日冲刺\n- Calculus I (Demo)：…",
  "result": { "courses": [] },
  "error": null,
  "warnings": [],
  "confirm": null,
  "session": "wechat:demo"
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | bool | 业务成功 / 失败（失败仍返回 200） |
| `request_id` | str | 回显，便于对账 |
| `command` | str | 原始输入回显 |
| `message` | str | 人类可读文本（IM 转发直接使用） |
| `result` | obj | 结构化结果；Agent 模式含 `mode`（chat/tool/confirm） |
| `error` | `{code,message}` \| null | 失败原因 |
| `warnings` | list[str] | 非致命提示 |
| `confirm` | obj \| null | 待确认动作摘要 |
| `session` | str | 会话标识回显（Agent 多轮上下文用） |

确定性斜杠指令（零模型依赖）：

| 指令 | 说明 |
| --- | --- |
| `/status` | 课程 / 砖块 / DDL / 通知 / 事件总览 |
| `/today` | 各课程今日冲刺 + 临近 DDL |
| `/brick <关键词或 brick_id>` | 检索；精确 ID 返回详情 |
| `/brick <brick_id> red\|yellow\|green` | 标记掌握度 |
| `/brick mark <课程> <brick_id> <评级>` | 显式标记 |
| `/mock <课程> [题量]` | 生成笔试练习卷 |
| `/mock oj <课程> [题量]` | OJ 限时练习卷 |
| `/mock hint <课程> <题目ID> [1-3]` | 展开渐进提示 |
| `/ddl [list] [pending\|overdue\|24h\|7d\|all]` | DDL 列表 |
| `/ddl add <课程> <截止> <标题…>` | 新增 DDL（截止可加引号含时间） |
| `/ddl update <id> 字段=值 …` | 更新 DDL |
| `/ddl done <id>` / `/ddl delete <id>` | 完成 / 删除 |
| `/reset` | 清空当前 `session` 的多轮对话上下文 |
| `/help` | 指令帮助 |

兼容旧版结构化命令：`status`、`list_ddls`、`add_ddl`、`complete_ddl`、
`queue_notify`、`refresh_sessions`（`command` 字段不带斜杠 + `args` 对象）。

自然语言与多轮 Agent（`workspace.json.llm.enabled=true`）：

- 未配置 LLM 时，非斜杠输入返回斜杠指令引导（`result.handled=false`），
  并在帮助文本里提示到 Web「设置 → AI 助手」或初始化向导启用；
- 配置后按 `session` 维护最近 `history_turns` 轮（默认 12 轮）对话，
  超过 `history_ttl_min`（默认 30 分钟）无交互自动过期；`/reset` 立即清空；
- 模型只输出一个 JSON 对象，三路响应：

```json
{"mode": "chat", "reply": "自然语言回复"}
{"mode": "tool", "tool": "ddl_list", "args": {"bucket": "24h"}}
{"mode": "confirm", "tool": "ddl_delete", "args": {"id": 3},
 "summary": "口语化确认摘要"}
```

- `chat` 直接回复；`tool` 只读工具执行后由模型把结果总结成人话；
  `confirm` 写入类操作进入 `state/pending_actions.json`，
  60 秒内回复「确认 / 发吧 / 行」执行、「取消」放弃，过期自动失效
  （`llm.confirm_writes=false` 可跳过二次确认）；
- 待办工具 `ddl_add(args: course,title,due,start_at?,kind?,place?)` 与
  `ddl_update(args: id + 要改的字段)` 支持 `start_at` 与 `due` 起止区间：
  原文/图片/输入包含明确时间段（如 `15:00-15:40`、`14:00～16:30`）时必须同时
  提取 `start_at` 与 `due`，单截止节点仅写 `due`、`start_at` 置空；
  确认摘要与执行回执必须包含完整开始与结束时间；
- 待办只读工具 `ddl_list(args: status?=pending|done|dropped|all, bucket?, kind?, keyword?, course?, id?, limit?=20, offset?=0)`：
  默认 `status=pending`（仅未完成，按 `start_at`/`due` 时间升序）且默认列表不返回
  `dropped/cancelled/archived`（仅显式 `status=all`/`dropped` 或指定 `id` 才返回）；
  `status=done` 查已完成，`status=all` 返回全部且 pending 优先；`kind` 支持
  `task` / `event` / `exam` / 原始 kind 精确匹配；`course` 按 NFKC/去空白/全半角括号/
  大小写归一后的课程键匹配（`高等数学 A（一）` 与 `高等数学A(一)` 视为同一门课）；
  显式传 `id` 等价于 `ddl_get` 精确直查并绕过过滤；`keyword` 在课程/标题/备注/
  地点/来源中不区分大小写检索；`limit` 默认 20、上限 100。返回
  `total / returned / shown / offset / limit / next_offset / has_more / truncated / matched_ids / items`
  （`items` 仅当前页，且带 `id/course/kind/status/title/start_at/due/end_at/
  time_precision/location/notes/source_excerpt`）。`_summarize` 同步透传分页字段。
- 按 `#id` 精确直查工具 `ddl_get(args: id)`：只读单条、绕过默认过滤与分页，返回
  `id/course/kind/status/title/start_at/due/end_at/time_precision/location/notes/
  source_excerpt` 及完整条目；纯 `#数字` 输入由确定性快路径直接调用 `ddl_get`。
- 确定性考场工具 `resolve_exam_room(args: ddl_id)`：读取本地私有 `student_id`
  （`workspace.json.assistant.student_id` 或环境 `STUDY_STUDENT_ID`，由外部桥接注入）
  与公告正文，解析 `≤/≥/</>`、`A-B`/`A~B`、`其余/其他` 规则，返回
  `{status, location, matched_rule, confidence, ddl_id, ...}`；未配置学号返回
  `no_student_id`、规则冲突返回 `ambiguous`，不猜且不回显学号原文。
- 写操作分级：单条已精确命中的 `ddl_update` 仅改 `title`/`location`/`note`
  （`location` 需 `resolve_exam_room` high 置信度或用户原话）及 `memory_note_add`
  为 `L1_auto`（`llm.allow_light_write_without_confirm` 默认 true）——免 60 秒确认、
  写入前写 `state/assistant_l1_undo.json` 快照、回执含完整字段旧值→新值 diff 与
  `undo_id`，`撤回/undo`/`/undo` 快路径一键回滚；删除、`status=dropped`、批量、
  修改 `start_at/due/course`、低置信度地点、通知/邮件/课表等一律 `L2_confirm`（60 秒
  确认摘要与 `已执行：` 回执均带实际字段 diff）。开关也支持 `llm.allow_light_write_without_confirm=false`
  全局回到全量确认。`state/assistant_memory.md`（模板 `assistant_memory.example.md`）
  每次调用只读注入，`memory_note_add` 追加非敏感偏好/课程别名（拒绝学号/密码/Cookie）。
- `/api/chat` 支持 `ui_context`（`{tab,view,filters:{status,course,kind},
  selected_ddl_id,visible_ddl_ids,page}`）与 `debug_trace`；会话在
  `state/agent_sessions.json` 内持久化 `active_entities(last_ddl_id/last_course/
  last_action_id)` 与 `tool_log`（含 `matched_ids/status/error/result_count/undo_id/
  write_tier`）；每轮脱敏轨迹写 `state/assistant_tool_trace.jsonl`（`turn_id/entry/
  user_query_preview/route/model/fallback_used/latency_ms/tokens/tool_name/
  sanitized_args/result_count/matched_ids/status/error/write_tier/undo_id/
  step_parse_error/raw_mode`）；`按学号填/查 #id [的]考场/地点` 走确定性快路径
  `ddl_get → resolve_exam_room`（high 置信度且与当前 `location` 相同则 0ms 幂等回执
  「DDL #id 地点已为 XX（已按学号规则核对），无需修改」，不调用 LLM；未配置学号/歧义
  如实返回状态）；模型在无工具 error 记录时声称工具失败/未连接会被守卫拦截并补做提示。
- 只读工具 `exam_list（args: upcoming?）`：合并各课程 `course_meta.json.exam`、
  `sprint/sprint_summary.json.exam` 与 `ddls.json` `kind=event` 考试事件，按
  NFKC/去空白归一后的课程名去重，返回 `total / in_todo_count / missing_todo / matched_ids / exams[]`；
  每行含 `id,course,kind,ddl_kind,status,title,slug,name,date,start_time,end_time,
  start_at,end_at,time_text,time_status,time_precision,time_source,time_source_label,
  location,place,place_source,notes,source_excerpt,form,days_left,in_todo,todo_ids,
  todo_status`。`in_todo=true` 表示 ddls 已有同课程考试事件（pending 或 completed），
  `missing_todo` 仅列未在待办课程。`AGENT_SYSTEM` 要求涉及考试/待考/加入待办时先查
  `exam_list` + `ddl_list(status="pending")`，禁止只凭前 15 条已完成作业下结论；
  `in_todo=true` 不得重复 `ddl_add`。`_ddl_add` 对考试事件按“归一课程名 + 考试日期”
  幂等：已有 pending/completed 考试条目时返回 `skipped=true` 且不写盘。
- **考完软归档（Soft Archive）**：`CourseBinding` 新增可选 `archive_status`（`active|completed|archived`，
  缺省空串按 `active` 兼容）、`review_active`（显式重新激活复习，覆盖自动过期兜底）、`evergreen`
  （常青参考，归档视图置顶）、`archived_at` / `archived_by`；`DdlItem` 新增可选 `review_active`、
  `evergreen`、`archived_at`、`archived_by`、`archive_mode`。`src/common/course_archive.py` 统一判定：
  考试结束时间（`due`，无则退化到 `start_at` / 考试日期 23:59）已过去超过 2 小时 → 自动视为已考完
  （读时判定，不改写生产数据）；`review_active=True` 优先级最高；`completed`/`archived` 归档语义与
  `ddl_delete` 的 `deleted` 严格区分。`exam_list` / `ddl_list` 与网关动作新增 `include_archived`
  （默认 false，不返回已归档/已过期/已考完考试）；`ddl_update` 支持 `status=archived|completed`、
  `review_active|force_active=true`、`evergreen=true`，`undo_last` 回滚时同步恢复课程绑定镜像；
  `search_knowledge` 默认仍检索已归档科目知识砖（支持 `course` / `archive_status` 过滤）；
  新增 MCP 工具 `course_complete` / `course_reactivate` / `course_evergreen` 与 Web 动作
  `course.complete` / `course.reactivate` / `course.evergreen`（写前在 `state/backups/` 生成时间戳备份）。
  `GET /api/sprint|recall|board|exam|review_modes|workshop?include_archived=1` 可查看归档视图；
  各复习视图默认只展示活跃备考科目，显式指定 `course` 时不受归档拦截；全部归档时返回空态。
  应用壳缓存 `folioforge-shell-v23`，`study_pack` 2.3.0。
  **附属课跟随归档**：`CourseBinding` 新增可选 `parent_course`（主课课程 ID/slug，缺省 `None`）；
  `src/common/course_archive.py` 读时继承主课有效状态（`archived`/`expired`），优先级：
  附属课自身 `review_active=True` 保持活跃 → 自身显式手动归档（`archive_status="archived"`）
  保持归档 → 主课归档/过期则附属课跟随归档并记录 `inherited_from` / `inherited_parent_state`；
  主课恢复活跃后未单独手动归档的附属课随之恢复；A→B→A 循环引用或缺失 parent 引用安全降级
  为活跃且不死循环不报错。`/api/overview` 的 `spaces` 行透出 `parent_course` / `inherited_from`，
  归档视图（看板/复习/考试）对 `inherited_from` 非空行显示「沿用主课归档」角标。
  **对话归档/常青闭环**：网关自然语言确定性解析「把 XX 标记已考完 / 归档 XX」「重新激活 XX 复习」
  「把 XX 设为常青 / 取消 XX 常青」到 `course_complete` / `course_reactivate` / `course_evergreen`，
  先创建 60 秒确认 `pending`，确认后执行并登记可撤销快照；同时提供 `/archive <课程>`、
  `/reactivate <课程>`、`/evergreen <课程> [on|off]`、`/undo` 快捷指令。`_course_soft_archive`
  写前备份 `courses.json`（`kind=courses`）与 `ddls.json`（`kind=ddls`），`undo_last` /
  「撤销 / 撤回 / 回滚」按记录同时恢复两份快照；`assistant_state` 支持 `extra` 多文件快照还原。
- `calendar_sync`：构建 `schedule.ics` 时，若同课程已有**实际输出的 pending DDL
  考试事件**，则跳过该课程的全年 `exam-<slug>@folioforge.calendar_sync` 全天事件
  （每门课最多 1 条）；当该 DDL 考试条目完成后回退输出全天 `exam-*`，避免课程从日历消失。
  示例：`calendar_sync` 1.2.7，`study_pack` 1.1.6（Recall / 模考快捷深链
  `openRecallCourse(slug)` / `openExamCourse(slug)`）。
- 工具清单 = 原生只读/写入动作 + 已启用插件指令（清单项可标
  `"write": false` 按只读处理）+ info_feed 的 `academic_calendar`
  与 `feed_widgets`（教学周 / 校历 / 空教室与场所负载）；插件写指令以
  `{"mode":"confirm","tool":"plugin","args":{"name":"...","argv":[...]}}`
  形式进入同一确认状态机；
- 插件指令返回 `{"confirm": {"summary","argv","token"}}` 时，网关会创建
  `plugin_command` 待确认动作；确认执行时把 `--confirm-token <token>`
  追加到 argv 交给插件 handler；
- 待确认状态文件示例：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-11T09:00:00+08:00",
  "pending": {
    "id": "act-demo0001",
    "action": "ddl_add",
    "args": { "course": "calculus-1", "title": "演示任务",
              "due": "2026-12-20 23:59" },
    "summary": "新增 DDL「演示任务」截止 2026-12-20 23:59",
    "created_at": "2026-12-11T09:00:00+08:00",
    "expires_at": "2026-12-11T09:01:00+08:00"
  }
}
```

会话上下文文件：`state/agent_sessions.json`（按 session 保存 `messages[]`
与 `updated_at`，滑动窗口裁剪，30 分钟过期）。

所有写命令必须走原子写 + 文件锁；失败时不得产生半写文件。

#### 6.1.2 LLM 双模式配置与连通性测试

```json
{
  "enabled": true,
  "mode": "http",
  "persona": "简洁直接，像靠谱的同学",
  "confirm_writes": true,
  "history_turns": 12,
  "history_ttl_min": 30,
  "http": {"base_url": "https://api.example.com/v1", "api_key": "…",
           "model": "demo-model", "temperature": 0.7, "timeout": 60,
           "headers": {}},
  "cli": {"command": ["my-llm-cli", "--flag"], "timeout": 60}
}
```

- `http`：标准 OpenAI 兼容 `POST {base_url}/chat/completions`（云端 API、
  本地 Ollama 的 `/v1` 基址均可）；响应用 `choices[0].message.content`；
  带图片附件时最后一条 user 消息内容转为 `[{type:"text",...},{type:"image_url",...}]`
  且图片为 `data:<mime>;base64,...`；
- `cli`：把完整的多轮转录经 stdin 交给命令；命令模板里含 `{prompt}`
  时改为参数替换，不再写 stdin；带附件时为每个本地路径追加
  `--attachment <path>`（私有 CLI 桥可转发给多模态模型）；本仓库不硬编码任何具体 CLI 名称；
- 旧版顶层 `{enabled, command[], timeout}` 在加载时自动迁移为
  `mode="cli"` + `cli.command`/`cli.timeout`，缺失字段回填默认值；
- `POST /api/llm/test`（8765 / 8766 同路径）接受可选
  `{"llm": {...}}` 覆盖当前配置做一次真实调用，返回
  `{ok, mode, elapsed_ms, reply, error, detail}`；
- `GET /api/llm/config` 返回掩码后的配置（`has_api_key` / `api_key_hint`）；
  `POST /api/llm/config` 原子写回 `workspace.json.llm`；表单只显示掩码时
  可带 `http.keep_api_key=true` 保留原密钥。

#### 6.1.3 DDL 外部投递钩子

`workspace.json.ddl.submit_webhook` 非空时，DDL 卡片操作栏出现
「投递附件…」按钮（未配置时界面完全不变）。Web 只在收到用户选择文件后
调用 `POST /api/ddl/submit`，由宿主校验后转发：

```json
{
  "ddl_id": 7,
  "course_id": "calculus-1",
  "title": "演示作业",
  "filename": "answer.pdf",
  "filedata_b64": "<Base64>",
  "submitted_at": "2026-12-14T15:00:00+08:00"
}
```

- 只允许 `http(s)://` + 本机回环地址（`localhost` / 127.0.0.0/8 / ::1）；
- 请求/响应均为 JSON，附件上限 25MB（原始字节）；
- 钩子返回 `{ok:true, message}` 时界面用 `message` 作为投递回执；
- 投递钩子本身不写 DDL 状态，是否登记附件由外部系统自行决定。

#### 6.1.4 网页助手附件与邮件草稿接口

网关 8766 与网页 8765 同路径提供（均按宿主当前鉴权方式保护）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/assistant/attachments` | `multipart/form-data` 多文件上传（不限定字段名，需带 filename）；单文件 ≤15MB、总大小 ≤30MB、单次 ≤9 个；落盘 `<工作区>/state/assistant_attachments/<att-id>_<安全文件名>` 并写 `state/assistant_attachments.json` 索引；返回 `{ok, attachment_ids, attachments:[{id, name, path, size, mime, created_at, preview_url}], count}`；非 multipart 或空文件返回 400 `upload_invalid` |
| GET | `/api/assistant/attachments/<id>/preview` | 同宿主鉴权，按索引校验路径位于附件目录内后内联返回原始字节；不存在返回 404 |
| POST | `/api/assistant/mail_draft/<action>` | `action` ∈ `confirm` / `update` / `cancel` / `get`；JSON 会话键支持 `session` / `session_id` / `client_id`（后者映射 `web:<client_id>`，缺省 `web`），可用同名 query 参数回退 |

- `update` 请求字段：`to` / `subject` / `body`、`add_attachment_ids`（别名
  `attachment_ids`）、`remove_attachment_ids`（别名 `remove_attachments`，可传 id /
  路径 / 文件名）；返回 `{ok, session, mail_draft, draft, message, preview}`；
  无活跃草稿返回 `ok:false` 与 `error.code="no_draft"`；
- `confirm` 可同时带 `to` / `subject` / `body` 更新后再校验发送；成功返回
  `{ok:true, sent:true, code:"sent", message}` 并清空草稿；空附件硬拦截返回
  `{ok:false, sent:false, blocked:true, code:"attachment_required", message}`
  并保留草稿，工作台侧 `message` 为「正文提到「附件」但附件列表为空，请先添加
  附件后再确认发送，或取消草稿。」；校验失败字段 `draft` / `mail_draft` 始终为完整
  公开草稿（含 `attachments[].{id,name,path,preview_url}`、`attachment_count`、
  `needs_attachment`、`warning`、`preview`、`status:"pending"`）；
- `cancel` 返回 `{ok, cancelled, message}` 并清空当前会话草稿；`get` 返回活跃草稿或
  `null`；
- 邮件钩子解析顺序：显式注入 > 环境变量 `STUDY_WORKBENCH_MAIL_HOOK`（模块名或
  `.py` 路径）> `workspace.json.assistant.mail_hook`；钩子需提供
  `create_draft(channel, session_id, to=, subject=, body=, attachments=, workspace_root=)`、
  `get_draft`、`update_draft(channel, session_id, patch, workspace_root=)`、
  `confirm_draft(channel, session_id, workspace_root=)`、`cancel_draft`（可选 `get_hook`）。
  未加载钩子时返回 `ok:false` 与 `error.code="mail_unavailable"`，不静默降级；
- 附件索引与文件保留时间与工作区生命周期一致（测试与生产数据隔离由调用方负责）。

### 6.2 Web 控制台

```bash
python -m src.web --data-dir <dir> --port 8765           # 仅本机
python -m src.web --data-dir <dir> --port 8765 --lan     # 局域网 + 强制 Token
python -m src.web --data-dir <dir> --print-token         # 查看/生成 Token
```

- **基础三标签页**：`概览`（今日待办倒计时、活跃空间、监控提醒、插件卡片）、
  `空间与资料`（生活 / 项目 / 工作 / 学习空间、资料手风琴、PDF / Markdown
  内嵌预览、Note Studio 唤醒）、`事务与监控`（DDL 与周期性琐事、网页监控、
  通知队列、`.ics` 日历导出）；
- **插件动态标签**：`GET /api/plugins` 返回已启用插件的 `nav_tabs`，
  页面运行时注入（Study Pack 启用后出现 `看板` / `笔记` / `复习` / `考试`），
  渲染脚本从 `/plugin-assets/<plugin_id>/<path>` 加载；
- 右上角 **插件中心**：一键启停插件、展示 Note Studio（外部插件，
  `localhost:8768`）连接状态；
- 统一 Design Tokens（圆角、阴影层级、字重、语义色徽章）；窄屏单列、
  导航横向滚动不折行；深链 `/#spaces` 等可直接定位；
- 公式渲染复用仓库内 vendored KaTeX（`src/web/assets/katex/`），
  完全离线，不依赖任何 CDN；
- 默认 `localhost` 无需 Token；`--lan` 监听 `0.0.0.0` 并强制校验
  `state/web_token.txt`。**本机回环请求免 Token**；外部设备可通过 `?token=`、
  `Authorization: Bearer`、`X-Web-Token` 或 Cookie `folioforge_token` 提供。
  首次带 `?token=` 访问页面会写入 `HttpOnly; SameSite=Strict; Max-Age=30d`
  Cookie，前端同时备份到 `localStorage` 并用 `history.replaceState` 清除地址栏参数；
  Token 可由 device_bridge 插件热轮换，服务端每次鉴权读取 `state/web_token.txt`
  与 `state/web_token_rotation.json` 完成热更新；轮换支持 `grace_seconds`（0–3600，
  默认 0 立即失效），宽限期内旧 Token 仍有效并返回 `X-Token-Grace-Active: 1` /
  `X-Token-Grace-Until`，元数据仅保存旧 Token 的 SHA-256 哈希与截止时间。
  本机回环访问首页 `/` 且 URL 未带 `?token` 时，前端初始化脚本自动请求
  `GET /api/auth/local_bootstrap`（同时接受 POST；仅回环同源且校验 Host 为本机，
  否则 403 `local_only`），响应返回当前有效 `token` 并下发同源 `HttpOnly` Cookie，
  前端写入 `localStorage` 供 BridgeRouter 等链路使用；Token 热轮换后重连会再次自动刷新。
- 鉴权失败限流：配对 `?token=` 与受保护 API 共用来源计数，同一来源 15 分钟内连续
  校验失败达到 5 次即锁定 15 分钟（第 5 次失败当场返回 HTTP 429 + `Retry-After`；
  锁定期间正确 Token 亦 429），成功校验或锁定到期后清零；直连回环豁免，经反代 /
  隧道转发的回环请求按 `CF-Connecting-IP` / `X-Forwarded-For` 等真实来源 IP 计数；
  公共 GET 路由自带的 `?token=`（如日历订阅源）不计为宿主密钥失败。限流计数保存在
  Web 进程内存，重启后清零。
- 所有响应带 `Referrer-Policy: no-referrer` 与 `X-Content-Type-Options: nosniff`；
  SSE 流同样带安全头。`/api/*` 对携带 `Origin` 的跨源请求回显 CORS 头，`OPTIONS`
  预检仅返回 204 协议头；跨源请求永不视为本机回环，必须提供 Web Token。
  携带 `Idempotency-Key` 的 POST 在 10 分钟 TTL 内按 `(path, key)` 重放同一 JSON 响应
  （响应头 `Idempotency-Replayed: 1`），防止断网重试/Outbox 回放重复写入。
- 移动端 / 平板：`?layout=mobile`（或窄屏自动）为单栏 + 底部快捷导航，
  `?layout=tablet` 为 PDF/讲义 + 闪卡双栏，`?layout=desktop` 强制桌面布局；
  不改变默认桌面布局。移动端/平板自动生成 `client_id`，AI 会话为
  `web:<client_id>`；`/api/chat` 的 GET/POST 分别接受 `client_id` 查询/字段，
  聊天历史按会话过滤；`pending_actions` 按 session 哈希拆分为
  `state/pending_actions/<hash>.json`（`default` 会话仍用旧路径），
  多端确认互不串线。
- 网页 AI 助手附件：输入区支持按钮多选、拖拽上传与 `Ctrl+V` 粘贴截图，发送前在
  输入框上方展示缩略图列表（单张移除 + 数量统计）；`POST /api/chat` 支持
  `{message, client_id, attachment_ids}`，GET `/api/chat?client_id=` 同时返回当前会话
  活跃 `mail_draft`；「指令缺失」时用 `请查看附件` 作为纯附件消息文本。消息流中的
  `MailDraftCard` 展示收件人、主题、可编辑正文与已绑定附件（可增删附件、保存、确认
  发送、取消），正文匹配 `附件|attach` 且附件列表为空时禁用「确认发送」并高亮提示；
  后端仍执行 6.1.4 的空附件硬拦截。
- PWA：device_bridge 插件启用时提供 `/manifest.webmanifest` 与 `/sw.js`；
  Service Worker 只缓存应用壳、`/offline-diag` 离线自诊断页与 `/assets/`、
  `/plugin-assets/` 静态资源，`/api/*` 与 `/ws/*` 永不缓存；仅在安全上下文注册。
  离线导航返回诊断页，读取 IndexedDB `folioforge_bridge.meta["bridge"]` 中保存的
  链路清单与 Token 逐条探测 `/api/bridge/ping`，区分局域网/Tailscale 未通
  （提示检查代理是否将 `100.64.0.0/10` 设为直连）、公网隧道 429 限流与 PC 服务未启动/已休眠。
  全局生命周期通过 `createForegroundSync` 监听 `document.visibilitychange`
  （仅 `visible`）与 `window.online`，4 秒前缘防抖（首次立即、突发合并一次尾随）；
  触发时并行执行 `GET /api/health`、`GET /api/info_feed?summary=1`、
  `GET /api/daemons/heartbeats` 与 `BridgeRouter.handleForeground`（熔断复位 /
  Outbox 回放 / SSE 重连）。
  `GET /api/info_feed?summary=1` 返回 `counts`（`total/read/unread/unread_today/
  unread_channels`）与最近 5 条 `unread_items` 轻量元数据；可见的「资讯」页通过
  `folioforge:info-feed-refresh` 事件同步重载，未读角标同时更新桌面标签与移动端菜单。
- 后台守护心跳：`GET /api/daemons/heartbeats`（别名 `/api/v1/health/daemons`）只读解析
  `<data_dir>/../state/daemon_heartbeats.json`（环境变量
  `WORKBENCH_DAEMON_HEARTBEATS_FILE` 可覆盖），返回
  `available`、`source`（`file/missing/invalid/empty`）、`updated_at`、
  `expected[]`（来自心跳文件 `expected_daemons`）、`daemon_labels{}`、
  `summary{total,healthy,stale,error}` 与 `daemons[]`。每个守护包含 `id` / `label` /
  `status`（`healthy`/`stale`/`error`）/ `reported_status` / `last_run_at` /
  `duration_ms` / `summary` / `next_expected_interval_sec` / `stale_after_sec`
  （`round(interval × 2)`，默认间隔 300 秒）/ `age_sec` / `last_node` / `missing`；
  上报 `error` 优先判 `error`，时间戳缺失或超时判 `stale`，其余 `healthy`；文件缺失 /
  损坏 / 字段缺失均返回 `200` 空状态或占位记录。前端在「设置」弹窗与「系统健康监控」
  抽屉渲染紧凑卡片，前台同步时自动刷新。
- 多链路：配对二维码 URL 附加 `bridge=<base64url(JSON [[kind,url],...])>`，仍兼容
  旧版单 URL 配对码；`GET /api/bridge/ping` 返回按 `lan → mesh → tunnel_named →
  tunnel_quick` 优先级排序的 `endpoints[]`。前端 `/assets/bridge-router.js` 的
  `BridgeRouter` 持久化清单到 `localStorage`，按 180ms 交错竞速（`Promise.any`），
  429 冷却 120 秒、连续失败按 `min(60s, 5s × 失败次数)` 退避并切换次优链路；
  非幂等写操作自动附加 `Idempotency-Key`；离线时写操作进入 IndexedDB Outbox
  （库名 `folioforge_bridge`，仓库 `outbox` / `meta`）。
- SSE：`GET /api/device_bridge/events` 为 `text/event-stream`，事件包括
  `ready` / `heartbeat` / `ddl_changed` / `chat_changed` / `delivery_changed` /
  `notify_changed` / `disabled` / `busy`；每 15 秒发送 `heartbeat` 帧，最多 8 个连接；
  前端 22 秒未收到心跳降级为 3s→10s 自适应短轮询并在后台异步探测恢复；插件停用后不再建立连接。

HTTP API（宿主）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 服务名、Token 状态、当前动态标签数、已启用插件 |
| GET | `/api/plugins` | 插件清单、启停状态、导航标签、概览卡片与 Note Studio 状态（`?probe=0` 跳过探测） |
| POST | `/api/plugins/<id>/toggle` | 热启用 / 停用插件（立即影响导航、接口与概览卡片） |
| GET | `/api/overview` | 空间 / 资料 / DDL / 通知 / 事件总览 + 已启用插件的概览卡片 |
| GET | `/api/spaces` | 空间列表：分类、资料、笔记、学习插件扩展（速查表 / 合订本） |
| GET | `/api/materials?course=` | 旧版资料视图（字段与 v1.5 一致） |
| GET | `/api/lecture?course=&stem=` | 只读笔记 Markdown |
| GET | `/api/file?course=&root=&source=&path=` | 资料内嵌预览（PDF/图片/文本，支持 Range） |
| GET | `/api/calendar.ics` | 按需生成并返回 RFC 5545 日历（不触发 Gist 同步） |
| GET / POST | `/api/chat` | 隔离问答（GET 读历史，可带 `client_id`，返回活跃 `mail_draft`；POST `{message, client_id, attachment_ids?}`） |
| POST | `/api/assistant/attachments` | 助手附件上传（`multipart/form-data`，单文件 ≤15MB、总大小 ≤30MB、单次 ≤9 个），返回 `attachment_ids` 与附件元数据 / 预览 URL |
| GET | `/api/assistant/attachments/<id>/preview` | 助手附件内联预览（同宿主鉴权） |
| POST | `/api/assistant/mail_draft/<action>` | 邮件草稿 `confirm` / `update` / `cancel`（`get` 只读）：复用私有 `MailDraftManager` 钩子、空附件硬拦截与发信器 |
| GET | `/api/bridge/ping` | device_bridge：多链路健康探测，返回 `service`、`port`、`heartbeat_sec` 与按优先级排序的 `endpoints[]`（`kind`/`label`/`url`/`priority`）；支持 CORS 与 OPTIONS 预检 |
| POST | `/api/bridge/bind-code` | 生成 6 位通道绑定码（仅本机回环；`state/channel_bind.json` 仅存 `sha256(secret:code)`，默认 5 分钟有效） |
| GET | `/api/bridge/web-push/key` | 返回 `state/web_push_vapid.json` 中的 VAPID 公钥（`configured` / `key`） |
| POST | `/api/bridge/web-push/subscribe` | 保存手机 PWA 的 Web Push 订阅 `{subscription:{endpoint,keys:{p256dh,auth}}}` 到 `state/web_push_subscriptions.json` |
| GET | `/api/info_feed?summary=1` | info_feed：轻量未读摘要（`counts` 与最近 5 条未读元数据），供前台唤醒 / 恢复联网刷新未读角标 |
| GET | `/api/device_bridge/network` | device_bridge：地址、`endpoints[]`、配对链接（含 `bridge=` 多链路参数）、内联 SVG 二维码、`token_policy`（限流参数与当前轮换宽限状态）（仅本机；`?address=` 指定地址） |
| POST | `/api/device_bridge/rotate-token` | device_bridge：轮换访问密钥，body `{"grace_seconds": 0..3600}`（默认 0 立即失效）；宽限期内旧 Token 可用并返回 `X-Token-Grace-Active` / `X-Token-Grace-Until`（仅本机） |
| GET | `/api/device_bridge/events` | device_bridge：SSE 变更流 |
| GET | `/api/device-bridge/preflight` | 8765 内部转发到 8766：8765 局域网绑定、网络类别、防火墙 8765/8766 覆盖情况（仅本机；拒绝转发头与 Cloudflare 头） |
| POST | `/api/device-bridge/fix-firewall` | 8765 内部转发到 8766：UAC 提权刷新 `FolioForge Device Bridge` 入站规则（仅本机） |
| GET / POST | `/api/device-bridge/tunnel/status`、`/start`、`/stop` | device_bridge：Cloudflare Quick Tunnel 状态、启动、关闭（仅本机）；`/tunnel/heartbeat` 供外部设备续期 |
| GET | `/manifest.webmanifest` | device_bridge 提供的 PWA Manifest |
| GET | `/sw.js` | device_bridge 提供的 Service Worker（仅缓存应用壳） |
| POST | `/api/action` | 控制台动作 `{action, args}`（宿主 + 已启用插件） |
| POST | `/api/v1/studio/open` | 探测并静默唤醒 Note Studio |
| POST | `/api/v1/onboarding/demo/load` | 加载内置演示数据（`{"kind": "life"\\|"study"}`，缺省按插件状态选择） |
| POST | `/api/v1/onboarding/demo/clear` | 清空演示空间与演示数据，保留用户后建内容 |
| POST | `/api/v1/onboarding/course` | 创建首个空间 `{name, slug?, category?, domain?}` |
| GET | `/api/semesters` | 学期注册表、活跃学期、教学周与课程数 |
| POST | `/api/semesters/active` | 切换活跃学期 `{id}` |
| POST | `/api/semesters/register` | 登记学期 `{id, display_name?, start_date?, aliases?}` |
| GET | `/api/search?q=` | 跨学期全局搜索（讲次 / 知识砖 / 资料） |
| GET | `/api/v1/health` | 宿主 + 已启用插件 + 外部连接器动态探针聚合 |
| POST | `/api/v1/health/report` | 外部连接器注册 / 续报探针（TTL 过期自动 stale） |
| GET | `/api/daemons/heartbeats` | 后台守护心跳聚合（只读，别名 `/api/v1/health/daemons`）：解析外部守护脚本写入的 `state/daemon_heartbeats.json`（节点名来自 `expected_daemons` / `daemons`，按任务名后缀映射中文标签），按 `next_expected_interval_sec × 2` 计算 `healthy/stale/error`，缺失或字段残缺优雅降级 |
| GET | `/api/affairs` | DDL 分档 + `brief` / `notify_detail` / `sync` / `parse_pending` / 事件 NEW 标记只读面板 |
| POST | `/api/v1/affairs/parse` | 智能解析 `{text}` → 结构化字段 + 300 秒 token |
| POST | `/api/v1/affairs/confirm` | 核对写入 `{token, fields?}` |
| POST | `/api/v1/affairs/events/read` | 监控事件标记已读 `{ids?: [...], all?: true}`（不改写 `watch_events.json`；NEW 高亮 48 小时自动过期） |

插件专属接口（仅在启用对应插件时注册，未启用返回 404）：

| 方法 | 路径 | 插件 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/sprint` | study_pack | 各空间每日冲刺清单；`?course=&offset=&limit=` 时按批分页返回单科队列（含正文摘要） |
| GET | `/api/recall` | study_pack | 到期 / 未来 7 天复习砖块 |
| GET | `/api/board` | study_pack | 砖块列表与逐讲热力图 |
| GET | `/api/exam` | study_pack | 题库统计与最近试卷（机试空间附加 OJ 题量与提示数） |
| GET | `/api/review_modes` | study_pack | 五档模式枚举、各空间解析结果与独立考前卡片 |
| GET | `/api/coding_board?course=` | study_pack | 机试靶向看板：T1–T4 分档、题型矩阵、错题 / 红砖根因、模板速查与 pitfall 砖 |
| GET | `/api/workshop` | study_pack | 速查表产物、讲次与合订本清单（旧版兼容） |
| GET | `/api/cheatsheet?course=` | study_pack | 速查表 Markdown |
| GET | `/api/notes` | study_pack | 课程目录、置顶、统一讲次与产物 |
| GET | `/api/notes/search?q=&course=` | study_pack | 笔记 FTS5 全文检索 |
| POST | `/api/notes/pin` | study_pack | 课程 / 讲次 / 合订本 / 速查表置顶 |
| POST | `/api/ingest/wrong-image` | study_pack | 图片 / 文本错题入库 |
| GET | `/api/habits` | habit_pulse | 习惯列表、Streak、周达成率与热力图 |
| POST | `/api/habits` | habit_pulse | 新建每日 / 每周习惯 `{name, period}` |
| POST | `/api/habits/checkin` | habit_pulse | 今日打卡 `{habit_id}`（同日自动去重） |
| GET | `/api/clips?q=&include_archived=&limit=` | quick_inbox | 剪藏检索、归档筛选与最近记录 |
| POST | `/api/clips` | quick_inbox | 新建剪藏 `{content, tags?, title?}` |
| POST | `/api/clips/archive` | quick_inbox | 归档 / 恢复 `{id, archived}` |
| POST | `/api/clips/save-to-space` | quick_inbox | 转存为 life / project 空间的 Markdown 资料 `{id, space}` |
| GET | `/api/plugins/calendar_sync/config` | calendar_sync | 日历同步配置（Gist Token 只返回 `token_set`，不下发原文）与订阅链接 |
| POST | `/api/plugins/calendar_sync/config` | calendar_sync | 更新配置 `{gist?, webcal?, events?}`；`clear_gist_token` 可清除本地 Token |
| POST | `/api/plugins/calendar_sync/sync` | calendar_sync | 立即同步：重建本地 `.ics` 并按需推送 Gist |
| POST | `/api/plugins/calendar_sync/token/reset` | calendar_sync | 重置本地 WebCal 订阅令牌（旧链接立即失效） |
| GET | `/api/plugins/calendar_sync/calendar.ics` | calendar_sync | 单次下载 `.ics`（raw 响应，需宿主鉴权） |
| GET | `/api/plugins/calendar_sync/feed.ics?token=` | calendar_sync | 只读订阅源（raw + public 路由，由插件校验令牌） |

`GET /api/overview` 额外返回 `demo`、`plugins` 与 `widgets` 字段：

```json
{
  "demo": {
    "loaded": false, "kind": "",
    "can_load": true, "can_clear": false,
    "slugs": [], "loaded_at": "", "present": []
  },
  "plugins": { "plugins": [], "nav_tabs": [], "widgets": [] },
  "widgets": [
    {
      "id": "due_recall", "title": "到期复习", "tab": "recall",
      "plugin_id": "study_pack",
      "stats": [{"label": "到期 / 薄弱", "value": 5}],
      "items": [{"title": "…", "meta": "…", "status": "red"}]
    }
  ]
}
```

- `POST /api/v1/studio/open` 只做本地探测/唤醒：先请求
  `localhost:8768/api/health`（要求 `service=note-studio`）；未运行且能找到
  同级 `../local-study-core/app_launcher.py` 时，用 `pythonw.exe` 以
  `--no-browser` 静默拉起并等待健康检查。找不到仓库时返回 `ready=false`
  与安装/改用 PDF·Markdown 的友好提示；不向页面暴露本机绝对路径。
  可用 `FOLIOFORGE_STUDIO_HOME` 覆盖同级目录（测试/非标准安装）。
  网关（`localhost:8766`）同样提供该路径，鉴权与 `/api/bot/command` 一致。
- 演示数据只允许在空库加载；`kind=life` 现场生成两个虚构生活 / 项目空间
  （不写任何学习产物），`kind=study` 沿用 `examples/demo_workspace`。
  加载记录写入 `state/demo_workspace.json`，清空时只移除该记录中的演示
  空间、演示 DDL/事件/规则与 `_demo_upstream`，用户后建内容保留。

`GET /api/overview` 的 `exams[]`（按 `日期 + 时段` 升序，每门课一行，前端默认展示全部 `days_left >= 0` 待考场次）：

```json
{
  "slug": "calculus-a1", "name": "高等数学 A（一）", "review_mode": "written", "kind": "final",
  "date": "2026-12-31", "start_time": "08:30", "end_time": "10:30",
  "time_text": "08:30–10:30", "time_status": "exact", "time_precision": "exact",
  "time_source": "ddl", "time_source_label": "教学网通知原文（#65）",
  "place": "二教306 / 二教301（按学号）", "place_source": "ddl_note", "form": "笔试",
  "days_left": 10, "in_todo": true, "todo_ids": [65], "todo_status": "pending",
  "review": {"kind": "core_bank", "core": 34, "total": 81},
  "links": [{"type": "pdf", "label": "冲刺 PDF"}, {"type": "recall", "label": "Recall"},
            {"type": "mock", "label": "模考"}]
}
```

- 合并优先级：`ddls.json` `kind=event` 考试事件 > `sprint/sprint_summary.json.exam`
  > `course_meta.json.exam`；DDL 只有日期而 sprint_summary 有同日精确时段时按字段向下补齐。
  `time_status` 取 `exact` / `tentative` / `unspecified`（仅日期时 `time_text=""`，
  前端显示「时段待通知」；有单点时间但无结束时间时为 `tentative` 且建议「待核对」）。
- `review`：`{"kind":"sprint", "total","unrated","red","yellow","green","graded"}`
  （冲刺极简卡队列未评/总数）或 `{"kind":"core_bank","core","total"}`（数学题库
  `exam_scope=core` 题数）或 `{"kind":"coding"}` 或 `null`；`links[].type` 为
  `pdf`（冲刺 PDF/精简速查）、`recall`（跳转 Recall 并聚焦该课程）、`mock`
  （跳转模考并预选该课程）。

资料根 `root` 仅允许：`materials`、`cheatsheets`、`imports`、`upstream`
（`upstream` 必须带已绑定的 `source`）；路径会做 resolve + relative_to 收敛，
拒绝目录穿越；单文件上限 256MB。

控制台动作：宿主提供 `ddl.add`、`ddl.update`、`ddl.complete`、
`material.status`、`watchers.run`、`notifier.flush`、`sessions.refresh`；
`bricks.build`、`bricks.review`、`compendium.build`、`exam.paper`、
`exam.hint`、`exam.grade`、`review.mode`、`independent.checklist`、
`independent.resource`、`coding.mark`、`coding.rootcause` 由启用中的
Study Pack 插件注册。插件未启用时调用这些动作返回 `plugin_disabled` 错误。

聊天历史 `state/web_chat_history.json`：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-11T09:00:00+08:00",
  "messages": [
    { "role": "user", "content": "/status", "at": "2026-12-11T09:00:00+08:00" },
    { "role": "assistant", "content": "FolioForge 状态…", "at": "2026-12-11T09:00:00+08:00" }
  ]
}
```

最多保留 200 条，与网关/旧 IM 通道历史相互隔离。

图片错题入库请求：

```json
{
  "course": "calculus-1",
  "text": "手动题干（可选）",
  "image_base64": "…（可选）",
  "question_id": "q-0001（可选，附加到已有题目）",
  "brick_ids": ["2026-09-07_limits#b002"]
}
```

转写顺序：`text` > `workspace.json.vision.command` 视觉钩子（图片路径参数，
标准输出为文本）> 可选本地 OCR（`rapidocr_onnxruntime`）。
全部不可用时返回 `{ok:false, status:"needs_text"}` 并提示手动录题。
成功后写入 `question_bank.json`（必要时新建题目）、重建 FTS 索引、
写入 `wrong_book.json`（答错 +1），并把关联砖块标记为 `red`。

### 6.3 标准插件导入 `POST /api/v1/import/bundle`

供 `local-study-core` Note Studio 或任意第三方工具推送笔记包。
网关默认 `localhost:8766`，鉴权与 `/api/bot/command` 一致。

请求字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `schema_version` | 否 | 固定 `1.0` |
| `import_id` / `bundle_id` | 否 | 缺省按日期 + 会话 + 哈希生成；重复默认 409 |
| `overwrite` | 否 | `true` 时覆盖同名导入 |
| `course.slug` | 是 | `^[a-z0-9][a-z0-9._-]{0,63}$`；不存在时自动注册 |
| `course.display_name` / `domain` / `semester` | 否 | 课程元数据 |
| `session` | 否 | `session_id` / `title` / `lecture_date` / `section` |
| `notes.markdown` / `notes.tex` | 否 | 单文本字段 ≤ 5,242,880 **字符**（`MAX_TEXT_CHARS = 5 * 1024 * 1024`）；纯 ASCII 下大于约 5 MiB 会先被长度上限拒绝，中文 UTF-8 通常不受 8 MiB 字节上限触发 |
| `notes.pdf_base64` / `pdf_name` | 否 | 必须 `%PDF-` 开头，解码后 PDF ≤ 80 MiB（`83,886,080` 字节，`MAX_PDF_BYTES`）；文件名会清洗 |
| `bricks` | 否 | 数组或含 `bricks` 的对象；每块至少 `brick_id` + `title` |
| `questions` | 否 | 数组或含 `questions` 的对象；启用 Study Pack 后由导入钩子写入 `bank/question_bank.json` 并重建 FTS |
| `metadata` | 否 | 原样写入 `metadata.json`，不参与索引 |

落盘位置（全部在课程目录内，原子替换）：

```text
courses/<slug>/imports/<import_id>/
├─ metadata.json          # 收到时间、来源、会话/课程元数据、文件校验和
├─ notes/notes.md
├─ notes/notes.tex
├─ notes/<pdf_name>.pdf
└─ bricks/<lecture_stem>.bricks.json
```

安全与边界：

- 新课程自动注册 `source_id=imported-bundles` 的 `flat_dir` 只读源，
  指向 `courses/<slug>/imports`，不触碰任何外部上游；
- **按空间分类分流**：目标空间 `category` 为 `life` / `project` / `work`
  时，只做 Markdown / PDF 落盘与原始载荷归档（`payload/bricks.json`、
  `payload/questions.json`），不触发学习钩子；`study`（以及未分类的历史
  工作区）在 Study Pack 启用时触发学习钩子；
- 知识砖只存档，不自动合并进 `bricks/` 与掌握度，避免污染复习状态；
- 载荷键 `bricks` / `questions` 交给已启用插件声明的 `import_hooks` 处理；
  插件未启用时 `bricks` 仍按旧契约归档，`questions` 忽略并给出 warning；
- **导入上限（与服务端常量精确对齐）**：
  - 单文本字段上限 `5,242,880` **字符**（`MAX_TEXT_CHARS = 5 * 1024 * 1024`）；纯 ASCII
    下大于约 5 MiB 会先被长度上限拒绝，中文 UTF-8 通常不受 8 MiB 字节上限触发；
  - PDF 解码上限 `80 MiB`（`83,886,080` 字节，`MAX_PDF_BYTES`）；
  - 整包 HTTP 请求体上限 `128,625,322` 字节（`MAX_IMPORT_BYTES = int(80 MiB * 4 / 3) + 16 MiB`，
    含 base64 膨胀与 JSON 开销；理论极限 80 MiB PDF + 双 8 MiB 文本会超限，网关在读取正文前
    直接返回 HTTP 400 `请求体为空或过大`）；
- 非法 Base64、非 PDF、非法 slug、缺砖块字段均返回 400；
- 响应：

```json
{
  "ok": true,
  "import_id": "2026-03-05-lecture-3-1a2b3c4d",
  "course_slug": "linear-algebra",
  "course_created": true,
  "overwritten": false,
  "files": [{"path": "notes/notes.md", "bytes": 1234, "sha256": "…"}],
  "preview": {
    "pdf": "/api/file?course=linear-algebra&root=imports&path=…",
    "markdown": "/api/file?course=linear-algebra&root=imports&path=…"
  },
  "warnings": []
}
```

`GET /api/v1/import/schema` 返回同一契约的机器可读摘要。

### 6.4 与 `local-study-core` 的互链

- 空间的「Note Studio」按钮打开 `http://localhost:8768`（Note Studio）；
- Note Studio 生成完成后通过本节接口推送 PDF / Markdown / 知识砖；
- 导入文件自动出现在 8765 空间的「导入笔记」资料组，可内嵌预览。

---

## 7. 微内核插件系统（v1.6）

宿主只内置三个通用标签与事务 / 监控能力；学习与考试等能力全部以插件
交付。插件代码安装目录在仓库根（git 忽略），官方包源在 `registry/bundles/`：

```text
plugins/                # 安装区（git 忽略；克隆后为空）
└─ <plugin_id>/
   ├─ plugin.json        声明式清单
   ├─ plugin.py          生命周期钩子与 handler 入口
   └─ web/*.js           前端渲染脚本（经 /plugin-assets/ 提供）
registry/
├─ catalog.json         插件目录清单（official / github / zip）
└─ bundles/<plugin_id>/ 官方安装包源
```

工作区还可以声明**私有插件目录**（不进公开仓库、不参与目录分发）：

```json
"plugins": { "extra_dirs": ["private_plugins"] }
```

- 只接受工作区内的相对路径，绝对路径与 `..` 越界一律忽略；
- 与主 `plugins/` 目录合并扫描，同 id 时主目录优先；
- 私有插件与官方插件享有同一套清单 / 路由 / 健康探针能力。

### 7.1 清单字段 `plugin.json`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | 小写字母开头；必须与目录名一致 |
| `name` / `version` / `description` | str | 展示信息 |
| `host_api` | str | 必填；宿主 API 版本（当前 `1.6`），不兼容时拒绝加载 |
| `default_enabled` | bool | 首次加载默认值（空工作区） |
| `entry` | str | 入口模块文件名，默认 `plugin.py` |
| `nav_tabs[]` | list | `{id,label,icon,render,handler}`；`render` 为相对插件目录的前端脚本 |
| `overview_widgets[]` | list | `{id,title,handler,tab}`；handler 返回卡片数据 |
| `api_handlers[]` | list | `{method,path,handler,raw?,public?,binary?,local_only?,stream?}`；Web / Gateway 动态注册的 HTTP 接口 |
| `actions[]` | list | `{id,handler}`；接入 `POST /api/action` 的动作 |
| `import_hooks[]` | list | `{id,handler}`；按载荷键接入 `POST /api/v1/import/bundle` |
| `gateway_commands[]` | list | `{name,handler,usage,summary,write?}`；接入 `POST /api/bot/command` 的快捷指令；`write:false` 表示只读，可被 Agent 直接当工具调用，缺省按写入（需确认）处理 |
| `health_checks[]` | list | `{id,label,handler?}`；启用时参与动态健康监控；`handler(workspace) -> {status,summary,metrics}` 可选 |
| `permissions[]` | list | 权限声明（只读元数据，如 `host.events.read` / `network.gist`），用于插件中心展示与审阅 |
| `settings` | object | 可选配置面板 `{render,label,handler?}`；`render` 为相对插件目录的脚本，按需经 `/plugin-assets/` 加载 |
| `shortcuts[]` | list | 宿主页面快捷入口 `{surface,label}`（当前支持 `surface: "affairs"`） |
| `calendar_view` | object | 可选可视化日历挂载 `{render,label}`；脚本需调用 `window.FolioForge.registerCalendarView(id, mountFn)` 注册挂载函数，插件停用时宿主降级为内置只读排期 |

`api_handlers[]` 额外支持三个可选项：`raw: true` 表示 handler 返回
`{body, content_type, status?, headers?}` 并原样输出（如 `.ics`）；
`public: true` 表示该路由跳过宿主 Token 校验，由插件自行校验访问令牌
（如日历订阅源的 `?token=`）；`binary: true` 表示该 POST 路由接受
`Content-Type: application/pdf` 的原始二进制体（上限 64 MB），handler
收到 `{"body": bytes, "content_type": str}`（如本地 PDF 上传）。

另外两个可选项：`local_only: true` 表示仅接受回环客户端且拒绝带
`Forwarded` / `X-Forwarded-*` 头的请求，局域网请求返回 403；
`stream: "sse"` 表示 GET handler 返回 SSE 文本迭代器，宿主直接写
`text/event-stream`（自动带安全头，客户端断开即结束，不占后台连接）。

### 7.2 生命周期钩子与扩展点（均为可选）

```python
on_load(ctx)            # 模块首次导入（进程内一次）
on_enable(ctx)          # 启用时（服务启动或热切换）
on_disable(ctx)         # 停用；禁止清删任何数据

on_host_event(ctx, event, payload)       # 宿主事件广播（DDL 增删改 / 课表变更）
extend_spaces(workspace, rows) -> rows   # 向 /api/spaces 追加学习产物
overview_extension(workspace) -> dict    # 向 /api/overview 追加统计字段
```

`ctx` 至少包含 `workspace_root`、`plugins_dir`、`plugin_data_dir`、
`plugin_id`、`registry`、`host_api`。插件私有数据统一写入
`<工作区>/plugin_data/<plugin_id>/`（`clips/`、`habits/` 等历史路径继续兼容）。

`host_api.report_health(check_id, status, summary, metrics)` 用于上报插件
心跳（见 4.6）；启用 / 停用插件时健康监控项数量自动增减。
`host_api.add_ddl(title, due, note, link, course, semester, source_label)`
通过宿主待办状态机写入一条 DDL，写入成功后广播 `ddl.added`
（`calendar_sync` 等监听方据此自动刷新订阅），返回 DDL 条目。
handler 签名：`api(workspace, payload, query)`、`action(workspace, args)`、
`widget(workspace)`、`import_hook(ctx)`（`ctx.write_file(relative, data)`
统一登记响应 `files` 清单）、
`gateway(workspace, argv) -> {ok, message, result}`。

`on_host_event` 的 `event` 目前包括 `ddl.added` / `ddl.updated` /
`ddl.completed` / `ddl.deleted` / `timetable.updated`（周期课表保存 / 删除后由
`/api/timetable/save`、`/api/timetable/delete` 广播）；监听方应自行防抖，异常不得影响写入请求。

### 7.3 笔记栏目与置顶（study_pack）

- `plugin_data/study_pack/pins.json`：`{courses: {<slug>: {starred,
  pinned_lectures[]}}, artifacts: {<slug>: {compendium, cheatsheet}}}`；
- `plugin_data/study_pack/review_state.json`：独立备考清单 / 机试题型状态 /
  提示级别 / 根因标签（结构见 §3.12）；状态文件损坏时按空表降级；
- `bank/notes_fts.sqlite`：按课程惰性构建的笔记 FTS5 索引（讲次标题 +
  知识砖正文 + 讲义 Markdown），来源文件变化时原子重建；
- 统一讲次条目不区分「资料区 / 笔记区」，Markdown、compiled PDF 与知识砖
  统计在同一个条目内呈现。

### 7.4 状态与平滑迁移

`state/plugins.json`：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-12T15:00:00+08:00",
  "auto_enabled": ["study_pack"],
  "plugins": {
    "study_pack": {"enabled": true, "source": "auto", "updated_at": "…"}
  },
  "meta": {"learning_data_hits": ["courses/calculus-1/bricks"]}
}
```

- 首次加载（文件不存在）：按清单 `default_enabled` 初始化；
- **自动兼容**：若工作区已存在 `bricks/`、`banks/` 或
  `courses/*/{bricks,bank,mastery.json,cheatsheets}` 等历史学习数据，
  自动将 `study_pack` 置为启用（`source=auto`）；
- **升级补齐**：状态文件中 `enabled: true` 的官方插件若缺少
  `plugins/<id>/` 代码目录，宿主会在启动 / 校验时从
  `registry/bundles/<id>` 自动补齐；
- 首次启动向导结果写入 `state/setup.json`
  （`{completed_at, skipped, installed, mode}`），写入后不再弹出；
- 全新空工作区：`study_pack` 默认关闭，呈现纯净的事务与空间底座；
- 启停经 `POST /api/plugins/<id>/toggle` 实时落盘，下一请求立即生效；
- 停用绝不清删数据；重新启用后知识砖、题库与掌握度原样可用。

### 7.5 兼容转发层

`src/bricks`、`src/exam`、`src/compendium` 保留为轻量转发模块（含
`python -m src.bricks` 等 CLI 入口），实现与路由注册完全位于
`registry/bundles/study_pack/`。外部脚本按旧路径导入（包括
`src.bricks.library._collect_index`、`src.bricks.splitter.build_lecture_payload`、
`src.bricks.llm.feynman_check`）保持不变。

### 7.6 纯生活插件示例：`habit_pulse`

`habit_pulse`（习惯脉冲）演示了不含学习依赖的生活插件：

- `default_enabled=false`；启用后注入「习惯」导航标签与「今日习惯」概览卡片；
- 接口：`GET /api/habits`、`POST /api/habits`、`POST /api/habits/checkin`；
- 动作：`habit.checkin`；网关指令：`/habit [list|new|done|stats]`；
- 数据独立存放在 `<工作区>/habits/habits.json`（原子写 + FileLock）：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-12T09:00:00+08:00",
  "habits": [
    {"id": "h-0001", "name": "晨跑", "period": "daily",
     "created_at": "2026-12-01T08:00:00+08:00", "archived": false}
  ],
  "checkins": {"h-0001": ["2026-12-10", "2026-12-11", "2026-12-12"]}
}
```

- `period`：`daily` / `weekly`；同一天重复打卡返回 `already=true` 不重复写入；
- 连续天数：daily 按自然日、weekly 按 ISO 周计算；本周达成率按“已过天数 /
  每周 1 次”计算并封顶 100%；
- 热力图覆盖最近 56 天；插件停用不会删除任何打卡记录；
- 脚手架可生成同类插件：`python tools/create_plugin.py <plugin_id>`，
  详细规范见 `docs/plugin-guide.md`。

### 7.7 个人剪藏插件：`quick_inbox`

`quick_inbox`（灵感剪藏，默认关闭）演示“本地小数据 + 后台轻量网络增强”：

- 启用后注入「剪藏」导航标签、最近 3 条概览卡片，以及
  `GET/POST /api/clips`、`POST /api/clips/archive`、
  `POST /api/clips/save-to-space`；
- 网关指令：`/clip <内容或链接>`（快速保存）、`/clips`（最近 5 条），
  分别由 `gateway_clip` / `gateway_clips` 处理；
- 数据独立存放在 `<工作区>/clips/clips.json`（原子写 + FileLock）：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-12T09:00:00+08:00",
  "clips": [
    {
      "id": "c-0001",
      "kind": "link",
      "content": "https://example.com/post",
      "url": "https://example.com/post",
      "title": "示例文章",
      "tags": ["灵感"],
      "archived": false,
      "created_at": "2026-12-12T09:00:00+08:00",
      "updated_at": "2026-12-12T09:00:04+08:00",
      "saved_to": [
        {
          "space": "life-space",
          "space_name": "生活手账",
          "path": "剪藏/2026/c-0001-示例文章.md",
          "url": "/api/file?course=life-space&root=materials&path=…",
          "at": "2026-12-12T09:01:00+08:00"
        }
      ]
    }
  ]
}
```

- `kind`：`text` / `link`；链接先本地保存，再由后台线程以 4 秒超时、
  256 KiB 上限抓取网页 `<title>`，失败 / 离线 / 解析不到时标题保留原链接；
- 转存只在用户显式操作时写入目标空间，目标是
  `<空间>/materials/剪藏/<年份>/<id>-<标题>.md`；仅允许
  `category` 为 `life` 或 `project` 的空间，`saved_to` 记录转存历史；
- 插件停用只解除导航与接口挂载，不删除 `clips/` 或已转存的资料。

### 7.8 资讯与公告聚合：`info_feed`

`info_feed`（默认关闭，完全与学校 / 机构无关）的状态文件统一位于
`<工作区>/state/`，首次访问从插件目录的 `feed_*.example.json` /
`academic_calendar.example.json` / `widgets.example.json` 初始化：

| 文件 | 说明 |
| --- | --- |
| `feed_catalog.json` | `groups[{id,name,sources[]}]` 与 `quick_links[{id,label,type,url,widget_id?}]`；信源字段 `id/name/type/default_subscribed`，类型 `web` / `rss` / `local_push` |
| `feed_items.json` | 同步条目：`id/source_id/group_id/category/title/published_at/event_time/event_end/time_precision/location/deadline/requires_signup/summary/url`；通知卡片另含可选字段 `channels`（`course_site` / `email`）、`channel_label`、`dedup_key`、`base_key`、`course`、`course_id`、`tier`（`action` / `info`）、`kind`（含 `exam` / `exam_scope` / `announcement` 等）、`kind_label`、`email_summary`、`email_body`、`email_url`；`category` ∈ 教务 / 学术 / 就业 / 活动 / 通知 / 其他 |
| `feed_subscriptions.json` | `{source_ids: [...]}` 用户订阅勾选 |
| `feed_added.json` | `{items: {<item_id>: {ddl_id, added_at, auto?}}}` 加待办去重映射；通知流强行动类自动转入时 `auto=true` |
| `feed_read.json` | `{items: {<item_id>: {read_at}}}` 已阅收纳；`POST /api/info_feed/sync` 与目录更新不会重置 |
| `academic_calendar.json` | 多学期学年校历（§7.8.1），含 `source` 与 `source_priority` |
| `academic_calendar_hook.json` | 可选本地视觉 / OCR 钩子 `{webhook, timeout_sec}`；只接受 `127.0.0.1` / `localhost` / `::1` |
| `delivery_queue.json` | 外部 Bot 推送的投递队列摘要与最近记录（§7.8.4） |
| `feed_widgets/<widget_id>.json` | 快捷子视图最新数据 `{schema_version, saved_at, widget}`（§7.8.3） |
| `feed_widgets/webhooks.json` | 可选刷新钩子 `{widgets: {<id>: {webhook, cooldown_sec}}}`；只接受本机地址，默认冷却 60 秒 |
| `feed_widgets/refresh_state.json` | 刷新冷却与上次结果（插件内部状态） |

- `quick_links[].type`：`calendar_widget`（前端内置学年校历面板）、
  `widget`（`widget_id` 指向 `feed_widgets/` 中的原生子视图）或 `link`（外链）；
- `POST /api/info_feed/catalog` 整体更新目录时保留仍有效的订阅；若旧信源
  全部失效，则按新目录的 `default_subscribed` 自动回填；目录同步会保留已启用的
  `notify`（学习通知）分组，新增的默认信源自动加入订阅；
- 接口：`GET /api/info_feed?filter=subscribed|all&q=&show_read=0|1&channel=course_site|email&unread=0|1`
  （`channel` 按通知来源筛选，合并卡片同时命中教学网与邮箱；`unread=1` 仅返回未读）、
  `POST /api/info_feed/subscriptions`（`source_ids` 或 `toggles`）、
  `POST /api/info_feed/add-ddl`（去重写入待办）、
  `POST /api/info_feed/sync`（`items` 按 id 合并，`replace` 可整体替换）、
  `POST /api/info_feed/catalog`（整体更新目录，失效订阅自动清理）、
  `POST /api/info_feed/read`（`item_id` + `read`）、
  `POST /api/info_feed/read-all`（`channel?` 一键全部已读，返回 `marked/read_count/unread`）、
  `POST /api/info_feed/notify`（通知卡片幂等入库 + 跨源合并 + 分层自动 DDL，见 §7.8.5）；
- 视图 `counts`：`total` 为全部条目，`visible` / `today` 按订阅、关键词、来源通道与
  已阅筛选后的结果实时计算，`read` 为已阅总数，`unread` 为全部未读总数，
  `unread_channels{course_site,email}` 为各通道未读数（合并卡片在两类中均计 1 次）；
- 导航未读角标：插件可选导出 `nav_badge(workspace_root) -> {<tab_id>: 未读数}`，
  宿主导航聚合时写入 `nav_tabs[].badge`；前端可通过 `FolioForge.setTabBadge(tabId, count)`
  在已读状态变化后即时刷新；
- 网关指令：`/feed <标题> | <链接>` 写入第一条 `local_push` 信源，
  id 由标题 + 链接哈希生成，重复转发不会产生新条目；
- 加待办截止时间优先取 `deadline`，其次 `event_time`、`published_at`；
  备注带入摘要、来源与地点，课程写入 `course`，原文链接写入 `link`；
  若工作台已有同课程 / 同标题 / 同截止的待办则直接关联已有 DDL，不重复创建；
- 示例数据仅使用 `org_main` / `dept_cs` 等中性分组与 `example.com` 链接。

#### 7.8.1 学年校历：`academic_calendar.json`

```json
{
  "schema_version": "1.0",
  "academic_year": "2026-2027",
  "title": "2026–2027 学年校历",
  "source": "manual",
  "source_priority": 100,
  "saved_at": "2026-12-14T08:00:00+08:00",
  "semesters": [{
    "id": "2026-2027-fall",
    "name": "第一学期",
    "start_date": "2026-09-07",
    "end_date": "2026-12-27",
    "teaching_weeks": 16,
    "closures": [{"label": "中秋节", "start": "2026-09-25", "end": "2026-09-25"}],
    "makeups": [{"label": "照常上课", "date": "2026-09-26"}],
    "exam_weeks": {"label": "考试周", "start": "2026-12-28", "end": "2027-01-10"},
    "vacation": {"label": "寒假", "start": "2027-01-11", "end": "2027-02-21"}
  }]
}
```

- `start_date` 必填且为 `YYYY-MM-DD`；`teaching_weeks` 1–30（默认 16），
  `end_date` 缺省按教学周推导；`closures` 停课区间、`makeups` 照常上课日期、
  `exam_weeks` 考试周与 `vacation` 假期均可省略，`vacation.end` 允许为空
  （如暑假「6月28日起」）。
- 来源优先级：`sync` 10 / `image` 60 / `import` 90 / `manual` 100；
  `POST /api/info_feed/academic-calendar` 写入 `{calendar, source, source_priority, force?}`，
  低优先级来源不得覆盖高优先级，返回 `{ok:false, error:{code:"calendar_protected"}}`，
  `force:true` 可强制替换。`source_priority >= 50` 视为受保护，自动同步应跳过。
- `GET /api/info_feed/academic-calendar` 返回原样契约 + 派生字段：
  每个学期 `weeks[{index, monday, label, is_current}]`，以及
  `current{semester_id, semester_name, week, phase, banner}`；
  `phase` ∈ `teaching` / `closure` / `makeup` / `exam` / `vacation` /
  `before` / `after`。`banner` 形如「第一学期 · 第 15 周 · 12月14日 周一」。
- `POST /api/info_feed/academic-calendar/parse-image`：`{image_base64, mime_type}`
  只做预览不落盘；配置钩子时转发到本机 webhook 并归一化返回，未配置时返回
  `{ok:false, error:{code:"hook_unavailable"}}` 并引导「复制提示词 + 粘贴 JSON」模式。
  图片上限 1.6 MB，仅支持 PNG / JPEG / WEBP / GIF。

#### 7.8.2 已阅收纳

- `POST /api/info_feed/read`：`{item_id, read}`；`read=false` 即取消已阅。
- `POST /api/info_feed/read-all`：`{channel?}` 一键全部标为已读（可按通知通道限定），
  返回 `{ok, marked, read_count, unread, channel}`；重复调用幂等（`marked=0`）。
- `GET /api/info_feed` 默认隐藏已阅条目；`show_read=1` 时返回并带 `read/read_at`；
  `unread=1` 时无论 `show_read` 如何都只返回未读条目。
- `feed_read.json` 与 `feed_items.json` 完全解耦：增量同步、目录更新、跨源合并、
  订阅切换都不会重置已阅状态。

#### 7.8.3 快捷子视图：`feed_widgets/`

`widget` 统一信封（推送到 `POST /api/info_feed/widgets/<widget_id>`，
正文 `{widget: {...}}`）：

```json
{
  "schema_version": "1.0",
  "id": "sample_grid",
  "view": "slot_grid",
  "title": "场所时段",
  "subtitle": "",
  "source_label": "示例推送",
  "note": "",
  "updated_at": "2026-12-14T09:00:00+08:00",
  "payload": {}
}
```

- `slot_grid.payload`：`areas[{id,label}]`、`days[{date,label,weekday,available}]`（≤14）、
  `periods[{index,label,time}]`（1–24）、`current{date,period,label,in_session}`、
  `filter{label,mode}`（可选，单一筛选框：`mode` 为 `now` 只看当前节次空闲，
  `rest` 看当前及剩余节次全空；`label` 为自定义文案，缺省 `现在空的` / `当前可用`）、
  `rooms[{area,name,seats,note,slots:{<date>:{<period>:"free"|"busy"}}}]`（≤2000）。
- `occupancy_list.payload`：`days[...]`、`default_date`、
  `places[{name,area,open_periods,status,status_label,note,count,capacity,updated_at}]`
  （≤500）；`status` ∈ `open` / `closed` / `planned` / `unknown`，
  `count` 可为 `null` 表示当日无实时人数。
- `GET /api/info_feed/widgets/<widget_id>`：优先读取 `feed_widgets/<id>.json`，
  缺失时回退到 `widgets.example.json` 的中性示例并标记 `example:true`；
  同时返回 `refresh{configured, cooldown_sec}`。
- `POST /api/info_feed/widgets/<widget_id>/refresh`：读取 `webhooks.json`，
  仅允许本机 webhook；冷却期内返回 `{ok:true, cooldown:true, retry_after}`，
  触发成功返回 `{ok:true, started|running:true}`；未配置钩子返回
  `{ok:false, error:{code:"hook_unavailable"}}`。状态持久化在
  `feed_widgets/refresh_state.json`，重启后冷却仍然有效。
- 动态路径 `<widget_id>` 由宿主插件注册表统一匹配：命中的路径参数会并入
  handler 的 `query`（如 `query["widget_id"]`），Web 与 Gateway 行为一致。

#### 7.8.4 投递队列：`delivery_queue.json`

外部 Bot 把通知投递摘要与最近记录推送到工作台，工作台只负责存储、过滤与展示：

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-14T09:00:00+08:00",
  "summary": {"total": 40, "pending": 5, "sent": 30, "dropped": 5},
  "records": [{
    "id": "rec-001",
    "source": "通知队列",
    "status": "dropped",
    "timestamp": "2026-12-14 08:12",
    "title": "早报投递",
    "detail": "丢弃原因：目标通道未绑定"
  }]
}
```

- `summary` 四个计数均为非负整数；缺省时按 `records` 计算，提供时以推送值为准
  （`total` 可大于记录数——记录列表只保留最近一部分）。
- `records[]` 字段固定为 `id/source/status/timestamp/title/detail`；`status` ∈
  `sent` / `pending` / `dropped`，未知状态会被跳过，`queued/sending` 归一为 `pending`；
  记录按 `timestamp` 倒序、按 `id` 去重，最多保留 300 条。
- 接口：`GET /api/info_feed/delivery-queue?status=sent|pending|dropped&q=` 只读查询
  （支持状态与关键词过滤）；`POST /api/info_feed/delivery-queue` 推送
  `{summary?, records?, updated_at?}`，至少提供 `summary` 或 `records`。
- 状态文案：`sent=已发` / `pending=待发` / `dropped=丢弃`；前端「投递记录」面板
  用状态胶囊筛选并高亮 `dropped` 原因。
- 示例：`plugins/info_feed/delivery_queue.example.json`（中性数据）。

#### 7.8.5 多源通知入库、跨源合并与已读闭环

`POST /api/info_feed/notify` 接收外部 Bot 的结构化通知卡片；全流程幂等，可安全重试：

```json
{
  "channel": "course_site",
  "kind": "assignment",
  "tier": "action",
  "course": "示例课程A",
  "course_id": "",
  "title": "第五章作业",
  "summary": "请于12月20日 23:59前提交",
  "url": "https://example.com/assign/5",
  "deadline": "2026-12-20 23:59",
  "event_time": "",
  "event_end": "",
  "time_precision": "exact",
  "kind_label": "作业",
  "published_at": "2026-12-15 10:00",
  "dedup_key": "nf-…（可省略，由工作台按同一算法生成）",
  "base_key": "nf-base-…（可省略）",
  "email_summary": "",
  "email_body": "",
  "email_url": ""
}
```

- **来源通道**：`channel` ∈ `course_site`（教学网）/ `email`（邮箱）；首次入库会确保目录
  存在 `notify` 分组（`notify_course` 教学网通知、`notify_mail` 邮箱同步，
  `type=local_push`）并订阅默认信源；
- **确定性 dedup_key**：对课程名 / 课程 ID 与标题先做规范化——去掉空白与常见标点、
  去掉「教学网通知 / 新作业提醒 / 教务处 / 邮件同步」等前后缀并剥离课程名前缀，
  再按 2 天（`ordinal // 2`）近似时间窗口哈希：
  `nf-<sha1(课程键|标题键|窗口桶)[:20]>`；`base_key = nf-base-<sha1(课程键|标题键)[:16]>`
  不含时间，用于时间窗口内（48 小时）的跨源兜底匹配；
- **跨源合并**：同 `dedup_key`（或同 `base_key` 且发布时间相差 ≤ 48 小时）再次到达时
  不新增条目：`channels` 取并集，`channel_label` 变为 `教学网 · 邮件同步`，优先保留
  教学网原网页 `url`，邮件摘要与原文留在 `email_summary` / `email_body` / `email_url`；
  条目 `id` 不变，未读只计 1 次，已读状态不被覆盖；同源重复投递返回 `action=duplicate`；
- **时间解析与精度**：载荷未显式给出时间时，`parse_notice_schedule` 从标题 / 摘要提取
  单个时间点或时间段（支持 `M月D日(周X)上午/下午/晚上HH:MM-HH:MM`、`-`/`–`/`~`/`至`、
  中英文括号、跨年与仅日期）；时间段写入 `event_time`（开始）与 `event_end`（结束），
  不合成 `deadline`。`time_precision` 仅在明确钟点时为 `exact`、仅日期为 `date_only`；
  自动转待办时 `event_end` 作 `due`、`event_time` 作 `start_at`，考试类 `kind=exam`
  生成 `kind=event` 的日程而非普通待办；`exam_scope`（命题范围 / 考试范围 / 复习范围 /
  考试大纲等）无明确时间时 `tier=info`，不建 DDL；任何兜底时间（抓取日/明日 23:59）
  必须标 `time_precision=fallback`，`src/planner/ddl.py add_ddl` 不再把带冒号的兜底值默认当 `exact`；
- **分层路由**：`tier=action`（强行动类：含明确截止时间、新作业发布、考试 / 调课通知）
  自动写入工作台待办（`source_label=info_feed`，首页「近期紧急 DDL」展示「通知入库」角标）
  并在 `feed_added.json` 记录 `auto=true`；若解析出的截止时间已早于当前系统时间
  （已过期），自动降级为 `tier=info`，仅进资讯流留档、不再自动写入待办；
  `tier=info` 只沉淀进资讯流；`tier=system`（系统运维类）直接忽略并返回
  `action=ignored`，不进入学习通知流；
- **响应**：`{ok, action: created|merged|duplicate|ignored, item_id, dedup_key, base_key,
  channels[], channel_label, tier, ddl_id, ddl_created, unread, item}`；
- **前端**：「资讯」页提供「全部 / 未读 / 教学网 / 邮箱」筛选与未读数、导航未读角标、
  「一键全部已读」「标为已读 / 标为未读」「一键转为 DDL」「打开原链接」；
  「全部 / 教学网 / 邮箱」展示已阅条目，「未读」仅展示未读条目；
- **三层分流**：常规信息类仅进资讯流，不写入首页监控事件或概览主版面；系统运维类只走
  外部通道与后台健康简报。

#### 7.8.6 多端伴侣：`device_bridge`

`registry/bundles/device_bridge/` 是官方插件，默认关闭。它只在本机
`python -m src.web --lan` 部署中启用，接口与状态如下：

| 项 | 契约 |
| --- | --- |
| 地址发现 | `GET /api/device_bridge/network?port=8765[&address=<IP>]`（仅本机）：`lan_ips[]`、`tailscale_ips[]`、`urls[]`、`primary_url`、`selected_url`、`endpoints[]`、`named_tunnel_url`、`quick_tunnel_suppressed`、`token`、`pairing_url`、`qr_svg`、`lan_enabled`、`token_policy`（`fail_limit=5`、`fail_window_sec=900`、`lock_sec=900`、`grace_default_sec`、`grace_max_sec=3600`、`rotation_grace_active`、`grace_remaining_sec`、`grace_until_at`、`previous_token_expires_at`）、`token_grace_active`、`paired_devices_notice`；`selected_url` 优先 `lan_ips[0]`，可显式选择 Tailscale 地址，无局域网/组网地址时退回固定域名隧道或已运行的临时隧道 |
| 多链路清单 | `GET /api/bridge/ping`：返回 `quick_tunnel_suppressed` 与按优先级排序的 `endpoints[]`：`lan`（priority 1，局域网 IP:8765）→ `mesh`（priority 2，100.64.0.0/10 组网/Tailscale）→ `tunnel_named`（priority 3，固定域名隧道，读取顺序：`WORKBENCH_TUNNEL_NAMED` 进程环境变量 → 本地未入库 `.env` → `state/device_bridge/config.json` / `named_tunnel.json` → `workspace.json`；兼容旧 `STUDY_TUNNEL_NAMED_URL`）→ `tunnel_quick`（priority 4，当前 Quick Tunnel，重启后自动刷新）；配对 URL 附带 `bridge=` 紧凑清单参数，旧单 URL 配对码继续兼容 |
| 链路调度与离线 | 前端 `/assets/bridge-router.js`：`BridgeRouter` / `bridgeFetch()` / `createForegroundSync()`；180ms 交错竞速，429 冷却 120s，连续失败退避 `min(60s, 5s×n)`，自动切换次优链路；非幂等写携带 `Idempotency-Key`（服务端 TTL 600s 重放缓存）；离线写操作进 IndexedDB `folioforge_bridge/outbox` 并提示「已离线暂存」，`online`/前台恢复时（4 秒前缘防抖后）重置熔断、回放队列并增量拉取；页面实例 `autoListeners:false` 由全局生命周期统一调度 |
| Token 轮换 | `POST /api/device_bridge/rotate-token?port=8765`（仅本机）：body `{"grace_seconds": <int>}`（0–3600，缺省 0，或环境变量 `WORKBENCH_TOKEN_ROTATION_GRACE_SEC`）；原子写入 `state/web_token.txt`，元数据写 `state/web_token_rotation.json`（`rotated_at`、`grace_seconds`、`grace_until_ts`/`grace_until`、`previous_token_sha256`，不保存旧 Token 明文）；响应含 `token`、`rotated`、`token_grace_active`、`token_grace_seconds`、`grace_until_at`、`previous_token_expires_at`、`token_policy`；Web 服务每次鉴权重读文件热更新，宽限期内旧 Token 通过并带 `X-Token-Grace-Active` / `X-Token-Grace-Until` |
| 事件流 | `GET /api/device_bridge/events`：`text/event-stream`，事件 `ready` / `heartbeat` / `ddl_changed` / `chat_changed` / `delivery_changed` / `notify_changed` / `disabled` / `busy`；每 15 秒 `heartbeat` 帧，最多 8 连接；前端 22 秒无心跳降级为 3s→10s 自适应短轮询并后台探测恢复 |
| 访问预检 | `GET /api/device-bridge/preflight`（8765 → 8766，仅本机）：读取 `state/web_server.json` 判断 8765 是否绑定 `0.0.0.0`；Windows 下读取活动网络类别与防火墙规则，返回 `needs_lan_start` / `needs_firewall` / `can_fix`，不返回个人 IP |
| 防火墙放行 | `POST /api/device-bridge/fix-firewall`（8765 → 8766，仅本机）：UAC 提权创建/刷新 `FolioForge Device Bridge`，TCP 8765/8766，远端固定为 `LocalSubnet,100.64.0.0/10`，`Profile Any` |
| 临时公网隧道 | `GET /api/device-bridge/tunnel/status`、`POST .../start`、`POST .../stop`（仅本机）；`POST .../heartbeat`（已配对设备）：仅当未配置有效 HTTPS 固定域名隧道（`WORKBENCH_TUNNEL_NAMED` / 本地 `.env` / `state/device_bridge/config.json|named_tunnel.json` / `workspace.json`）时才运行 `cloudflared tunnel --url http://127.0.0.1:<port> --no-autoupdate --protocol http2 --edge-ip-version 4`；已配置固定域名时 `POST .../start` 返回 `skipped: true`、`reason: named_tunnel_configured`、`quick_suppressed: true`、`named_tunnel_url`、`named_pairing_url`、`named_qr_svg`，不拉起也不保留运行中的临时隧道（避免 429 与后台进程占用）；正常启动时从输出解析 `https://*.trycloudflare.com`，二维码/链接自动附加当前 Token；启动 90 秒超时，30 分钟无心跳自动停止，进程退出 / 插件停用 / atexit 回收子进程；状态包含 `named_tunnel_url`、`quick_suppressed`、`error` 与 `error_detail`（退出前最后 5 行有效日志，代理凭据会打码） |
| 二进制准备 | 优先 `PATH` 中的 `cloudflared`；缓存文件启动前执行 `--version` 校验，非零退出或损坏则删除重下；缺失时从官方 GitHub Release 下载到 `state/device_bridge/`（已忽略提交），下载字节数与总量通过状态接口回报给前端 |
| 代理 | 下载与隧道子进程优先读取 `HTTPS_PROXY`/`HTTP_PROXY` 等环境变量，未设置时读取 Windows 当前用户 `Internet Settings` 的 `ProxyEnable`/`ProxyServer`；子进程注入缺失的 `HTTPS_PROXY`/`HTTP_PROXY`，并为本机 origin 补充 `NO_PROXY` |
| 安全边界 | `local_only` 路由只允许回环且拒绝 `Forwarded` / `X-Forwarded-*` / `CF-Connecting-IP` / `CF-Ray` / `CF-Visitor` 等转发头，避免隧道用户获得本机管理权限；隧道只公开 8765，8766 始终只监听本机 |
| PWA | `GET /manifest.webmanifest`、`GET /sw.js`：独立窗口主题 `#f5f7fb`，含待办 / 笔记快捷方式；应用壳缓存 `folioforge-shell-v18`；`/api/*`、`/ws/*` 永不缓存；离线导航返回 `/offline-diag` 自诊断卡片；仅安全上下文注册；SSE 22 秒无心跳降级为 3s→10s 自适应短轮询；`push` 事件显示通知，`notificationclick` 按 `deep_link` / 按钮 `url` 聚焦或打开工作台页面 |
| 通道绑定与锁屏通知 | 工作台设置页「生成通道绑定码」调用 `POST /api/bridge/bind-code`（仅本机）；文件格式与私有消息网关 `channels.bind` 一致：`secret` + `codes[{hash=sha256(secret:code), expires_at, used_at, source}]` + `whitelist`；任意通道 `/bind <6位码>` 校验通过后把 `sender_id` 写入白名单。`POST /api/bridge/web-push/subscribe` 保存订阅；同目录 `pwa_inbox.json` 承载 `silent` 优先级消息 |
| 顶栏配对入口与设置面板 | 顶栏 `#pairing-toggle`（紧邻 `#service-status`）在桌面与 `.layout-mobile` 均保持可见；点击调用 `openPairingModal()` 以 `showModal("手机访问 / 配对码")` 展示多链路二维码、逐条链路 `/api/bridge/ping` 实时状态与一键复制链接（不是「系统健康监控」抽屉）。「设置」弹窗的「多端伴侣 · 手机访问 / 配对码」区域与插件配置抽屉（`settings.js`）均渲染二维码与「生成通道绑定码」按钮（`settings-bind-code` / `data-db-bind-code`） |
| 移动端 | `< 768px` 自动启用单列卡片流与底部五入口导航；可视化日历改用按天分组的单列日程卡，桌面周网格保留；顶栏、底栏、抽屉、聊天与全屏阅读器使用 `env(safe-area-inset-*)`；弹窗、监控侧栏、笔记目录与更多入口使用底部抽屉；可见按钮 / 表单触控高度不小于 44px；桌面宽屏布局不受影响 |
| 依赖 | 地址发现与 SSE 只用标准库；二维码使用可选的 `reportlab`（合订本已可选依赖），缺失时降级为可复制链接；`cloudflared` 由官方 Release 按平台自动准备 |
| 状态文件 | `state/web_token.txt`（Token 明文文件，权限由宿主控制）；`state/web_token_rotation.json`（轮换时间、宽限窗口与旧 Token 的 SHA-256 哈希，仅运行期生成）；`state/web_server.json`（绑定与 PID）；`state/device_bridge/{tunnel.json,tunnel.log,config.json,named_tunnel.json}`（隧道状态、日志与可选 `named_tunnel_url` 配置）；本地 `.env` 可存 `WORKBENCH_TUNNEL_NAMED`（仅本机，仓库 `.gitignore` 排除，不进默认模板）；`state/channel_bind.json`、`state/web_push_vapid.json`、`state/web_push_subscriptions.json`、`state/pwa_inbox.json`（通道绑定 / 锁屏推送 / 静默收件箱）；另浏览器端使用 IndexedDB `folioforge_bridge` 的 `outbox`/`meta` 仓库 |

---

## 8. 版本与兼容策略

1. 新增字段 = 次版本（如 1.0 → 1.1），加载端忽略未知字段；
2. 删除/改义字段 = 主版本，必须迁移脚本 + 本文件变更记录；
3. `sessions_index.json` 是派生文件，可随时由上游重建，不应手工编辑；
4. `bricks_index.json` / `coverage_summary` / `counts` 同样是派生统计，
   重建优先于修补。

## 9. 变更记录

| 日期 | 版本 | 说明 |
| --- | --- | --- |
| 2027-01-01 | 1.43 | 对话归档/常青/撤销闭环与归档徽标：网关确定性自然语言「把 XX 标记已考完 / 归档 XX」「重新激活 XX 复习」「把 XX 设为常青 / 取消 XX 常青」与快捷指令 `/archive`/`/reactivate`/`/evergreen`/`/undo` 接入 `course_complete`/`course_reactivate`/`course_evergreen`，写入先 60 秒确认；`_course_soft_archive` 记录 `courses.json`+`ddls.json` 双快照，`undo_last` 同步恢复；看板/复习/考试归档视图对 `inherited_from` 显示「沿用主课归档」角标；应用壳缓存 `folioforge-shell-v23` |
| 2027-01-01 | 1.42 | 附属课跟随主课归档：`CourseBinding` 与 `courses.json` 新增可选 `parent_course`（缺省 `None` 兼容旧数据）；`course_archive.resolve_course_states` 读时继承主课 `archived`/`expired` 状态并输出 `inherited_from`/`inherited_parent_state`，优先级为自身 `review_active` → 自身手动归档 → 主课归档继承，循环或缺失引用安全降级；`/api/overview` 的 `spaces` 行透出 `parent_course`/`inherited_from`，`study_pack` 归档字段透传同步 |
| 2027-01-01 | 1.41 | 考完软归档（Soft Archive）：`CourseBinding` 新增 `archive_status`/`review_active`/`evergreen`/`archived_at`/`archived_by`，`DdlItem` 新增 `review_active`/`evergreen`/`archived_at`/`archived_by`/`archive_mode`（缺省向后兼容 active）；新增 `src/common/course_archive.py`（2 小时自动过期兜底、手动切换与 review_active 防覆盖、备份、evergreen 置顶）；`exam_list`/`ddl_list` 新增 `include_archived` 默认不返回已归档/已过期考试；`ddl_update` 支持归档/完成/重新激活/常青并保持 `undo_last` 回滚；`search_knowledge` 默认保留归档科目检索并支持 `course`/`archive_status` 过滤；新增 MCP 工具 `course_complete`/`course_reactivate`/`course_evergreen`；工作台复习看板/看板/考试页新增「已结课 / 归档」开关与一键切换按钮，归档科目可浏览笔记合订本/知识砖/错题；全部归档优雅空态；`study_pack` 2.3.0、应用壳 `folioforge-shell-v22` |
| 2026-12-21 | 1.40 | 助手升级与 DDL `location`：`DdlItem`/planner/同步契约新增可选 `location`（空串默认、旧数据兼容；`sync_ddls`/`info_feed` 不覆盖已确认非空值）；`ddl_get(id)` 与 `ddl_list(id=)` 精确直查、课程归一化 helper、默认不返回 `dropped`；`resolve_exam_room(ddl_id)` 用本地私有学号确定性解析阈值/区间/其余考场规则；`exam_list`/`ddl_get` 统一返回 `id/course/kind/status/title/start_at/end_at/time_precision/location/notes/source_excerpt`；L1 轻量写（单条 `title/location/note`、`memory_note_add`）免确认 + undo 栈 + 完整 diff 回执，其余 L2 60 秒确认；`/api/chat` 接收 `ui_context`、会话持久化 `active_entities`/`tool_log`、有界工具循环、`assistant_memory.md`、脱敏 `assistant_tool_trace.jsonl`、`primary_model`/`fallback_models` 分层回退；事务与监控状态文案 `未完成` + 类型筛选（`task/event/exam` 纯考试）+ 列表/日历双视图筛选 + 行内地点与 `时间待定/结束待定` 精度提示；`calendar_sync` 1.2.7、`info_feed` 1.3.3、应用壳 `folioforge-shell-v17` |
| 2026-12-21 | 1.39 | 考试清单归口与助手 DDL 分页：新增 `src/common/exams.py` 统一合并 `ddls.json` 考试事件（`kind=event`）/ `sprint_summary.json.exam` / `course_meta.json.exam`（NFKC/去空白归一课程名去重）；`/api/overview` 的 `exams[]` 补齐 `start_time/end_time/time_text/time_status/time_precision/time_source/time_source_label/place/place_source/form/in_todo/todo_ids/todo_status/review/links`，概览卡片取消 `.slice(0,3)` 硬截断并改为紧凑双行（课程/日期时段/地点形式/倒计时 + 复习摘要与 PDF/Recall/模考快捷入口）；`ddl_list` 新增 `status`（pending/done/all，默认 pending 按时间升序）、`kind`、`keyword`、`limit`（默认 20，上限 100）、`offset`，返回 `total/returned/offset/limit/next_offset/has_more` 并在文本中给出翻页提示；新增只读工具 `exam_list`（含 `in_todo/todo_ids/todo_status/missing_todo`）与 `AGENT_SYSTEM` 考试查询/禁止只看前 15 条已完成作业/幂等规则；`_ddl_add` 对同课程同日期考试事件返回 `skipped=true` 不重复写盘；`calendar_sync` 输出 `.ics` 时同课程已有实际输出的 pending DDL 考试事件则不再重复输出全天 `exam-*`（completed 时回退全天事件兜底）；`study_pack` 1.1.6、`calendar_sync` 1.2.6 |
| 2026-12-21 | 1.38 | 三档考试范围闸门 `exam_scope`（`core` / `prereq` / `excluded`）+ 可选 `scope_verify`：`QuestionItem` 模型读写保留并对 `ExamView` 题目行透出 `exam_scope`；`exam_stats` 题目计数、`/api/exam` 题目索引与 `create_paper`/`select_questions` 默认仅抽 `core`（未标注旧题按 core 兼容），`excluded` 永远过滤；动作 `exam.paper` 与 CLI `python -m src.exam paper` 新增 `include_prereq` / `--include-prereq` 显式拉入 `prereq`；试卷 `filters.include_prereq` 与题行 `exam_scope` 落盘；考试页工具栏新增「含先导题」勾选；`study_pack` 1.1.5 |
| 2026-12-21 | 1.37 | 知识砖分层 `tier`：`archive_detail` 归档砖块保留在 library / 看板 / 笔记与全局检索中，但从每日冲刺队列、`/api/sprint?course=`、`/api/recall` 与掌握度分母（含 `/api/overview` 砖块统计）排除；`GET /api/recall` 与 `GET /api/board` 砖块行透出 `tier`，看板按讲次热力图仍统计全部砖块；`study_pack` 1.1.4 |
| 2026-12-21 | 1.36 | 资讯通知时间段与类型透传：`info_feed` 新增 `event_end` / `time_precision` / `kind_label`，支持 `HH:MM-HH:MM` 时间段、跨年、仅日期与无时间解析；考试类 `kind=exam` 自动生成 `kind=event`、带 `start_at`/`due` 的日程，命题范围等无时间通知归 `kind=exam_scope` + `tier=info`（不建 DDL/不进 `.ics`）；兜底时间统一 `time_precision=fallback` 禁止标 `exact`；待办卡片时间段显示 `MM-DD HH:MM–HH:MM`、类型/时间精度中文标签，关联资料按总复习/速查/真题/习题/最新讲义排序限量并对考试类默认折叠；`kind=event` 且有 `start_at` 的条目在 `bucketize`/`list_ddls`/早报/首页 `ddlTone` 中按 `start_at` 提醒排序、`due` 作结束；`info_feed` 1.3.2；应用壳缓存 `folioforge-shell-v15` |
| 2026-12-17 | 1.34 | 五档 `review_mode`（`written` / `memorization` / `coding` / `independent` / `none`）：`CourseBinding` 新增可选 `review_mode` 字段，缺省按是否有考试数据兜底（有→`written`，无→`none`）；新增 `src/common/review_modes.py` 统一解析（工作区覆盖 > `courses.json` > `course_meta.json` > 本地初始映射 > 兜底，支持别名 / 展示名 / 前缀 / 上游目录匹配且不新增空间）；`none` 从冲刺 / Recall / 看板 / 模拟考 / 考试倒计时 / 掌握度分母过滤，`independent` 不计入分母且仅保留考前卡片；合订本与全文检索对所有空间保留；新增 `GET /api/review_modes`、`GET /api/coding_board?course=` 与动作 `review.mode` / `independent.checklist` / `independent.resource` / `coding.mark` / `coding.rootcause`；机试题型矩阵 / 根因标签 / 模板速查 / pitfall 砖复用现有 OJ 提示、合订本与砖块数据，模考判分联动状态；`study_pack` 1.1.2 |
| 2026-12-17 | 1.33 | AI 助手结构化写权限与长期记忆：新增确认式写工具 `timetable_add` / `timetable_update` / `timetable_delete`（支持 id 或唯一标题、`stop_from_week` 截断保留历史周、精确字段 diff 预览、写入前滚动备份 `state/backups/assistant_timetable_*.json`、广播 `timetable.updated`）；`CourseBinding` 与 `courses.json` 新增可选 `archived` 软归档字段（默认 `false`，磁盘笔记/视频不物理删除），新增 `course_archive` / `course_restore`（写入前备份 `courses.json`，默认隐藏并支持 `/api/spaces?include_archived=1`、`/api/overview?include_archived=1` 查询）；新增受限长期记忆 `state/assistant_memory.json`（`memory_list` 只读，`memory_add` / `memory_delete` 走 confirm，限 20 条 / 2000 字 / 单条 300 字，注入 `_system_prompt` 且不得覆盖安全边界）；新增 `undo_last` 恢复最近一次助手修改的 `timetable.json` / `courses.json` 快照并在恢复课表后重新广播 `timetable.updated` |
| 2026-12-17 | 1.32 | AI 助手能力边界与课表同步：`AGENT_SYSTEM` 明确无课程/空间/课表/学期/配置写工具、无长期记忆与统计排除功能，禁止声称「已记下 / 已排除 / 告诉我我再处理」或虚构设置页删课入口，并区分「停课截断未来周次」与「彻底删除课程」；`ddl_list` 支持可选 `course` 过滤并标注总数与「仅展示前 15 条」截断提示，`_summarize` 精简 `ddl_list` 字段；新增只读 `timetable` 工具（`week` 可选，基于 `timetable.view_payload` 精简返回当前周/指定周课表与全学期清单）；`/api/timetable/save`、`/api/timetable/delete` 成功后广播宿主事件 `timetable.updated`，`calendar_sync.on_host_event` 监听并自动重建 `.ics` / 推送 Gist；`calendar_sync` 1.2.4 |
| 2026-12-17 | 1.31 | 周日历全天行与时间轴动态布局：周视图顶部「全天 / 截止」行不再渲染已完成待办（保留下方小时时间轴中的已完成块与移动端日程、月视图原样），该行取消固定 `min-height` 按未完成项紧凑收缩、整周为空时不渲染该行；周视图改为外层 flex 列（表头 `sticky`、全天行随内容伸缩、时间轴主体 `flex:1; min-height:0; overflow-y:auto` 单滚动容器），桌面端按视口剩余空间动态设定周容器高度并在 0 / 1 / 多条全天项时重算小时像素高度，列宽与表头/时间轴共用同一滚动宽度保持对齐；`calendar_sync` 1.2.3（含 1.2.2 待办地点透出叠加） |
| 2026-12-17 | 1.30 | 日历视图待办地点透出：`GET /api/plugins/calendar_sync/grid` 的待办行补齐 `place`（并同步 `location` 别名，空值 / null / 空白字符串归一为空串）；周日历待办时段块显示 `时间 · 地点`（无地点不追加分隔符），沿用 `.cal-ddl-block-meta` 单行省略并在 `title` 悬停提示完整信息，移动端日程与月视图详情同步显示地点；点击浮层副标题为 `空间 · 地点 · 起止`（无地点保持原样）；`calendar_sync`（随 1.2.3 一并发布） |
| 2026-12-16 | 1.29 | 网页 AI 助手乐观更新：发送时立即渲染用户气泡（含已选附件缩略图/文件名预览）、清空输入框与附件区，并在下方插入「正在思考主人的问题喵......」呼吸动画占位气泡；发送按钮在请求期间锁定防重复提交但不阻塞页面其他操作；成功后按服务端历史与 `MailDraftCard` / 确认组件覆盖且不产生重复气泡，失败或超时替换为错误提示并解锁；应用壳缓存升级 `folioforge-shell-v13` |
| 2026-12-16 | 1.28 | 待办起止时间段 AI 提取与展示：网关 / 网页 Agent 的 `ddl_add` / `ddl_update` 工具目录与系统提示词升级，支持可选 `start_at` 并与 `due` 组成起止区间（原文/图片含 `15:00-15:40` 等时间段时必须同时提取 `start_at` 与 `due`，避免只取开始时间写入 `due`；单一截止节点 `start_at` 置空仅写 `due`）；确认摘要与执行回执强制包含完整开始与结束时间，`/api/bot/command`、`/api/chat`、待办增改接口与 `ddls.json` 完整落盘透传；前端列表 `fmtDdlWindow` 明确显示「开始 … ~ 结束 …」，详情卡片显示「开始时间 / 结束 / 截止」，日历视图保持区间显示；应用壳缓存升级 `folioforge-shell-v12` |
| 2026-12-16 | 1.27 | 网页 AI 助手附件与邮件草稿对齐：新增 `POST /api/assistant/attachments`（multipart 多图/多文件上传至 `state/assistant_attachments/`，返回 `attachment_ids`、本地路径与缩略图 `preview_url`）、`GET /api/assistant/attachments/<id>/preview`、`POST /api/assistant/mail_draft/{confirm\|update\|cancel\|get}`；`/api/chat` 与 `/api/bot/command` 支持 `attachment_ids`，附件同时传入多模态 LLM（`CliChatLLM` 追加 `--attachment`，`HttpChatLLM` 转 `image_url` data URL）与邮件草稿；Agent 新增 `draft_email` / `mail_confirm` / `mail_cancel` / `mail_update` 工具与活跃草稿快速确认/取消通道；通过 `STUDY_WORKBENCH_MAIL_HOOK` / `workspace.json.assistant.mail_hook` 复用私有 `MailDraftManager` 与空附件硬拦截（未加载钩子返回 `mail_unavailable`）；前端输入区支持多选/拖拽/粘贴缩略图列表，消息流渲染可编辑 `MailDraftCard` 并在正文提到附件但附件为空时禁用「确认发送」；应用壳缓存升级 `folioforge-shell-v11` |
| 2026-12-16 | 1.26 | 桌面端本机自动鉴权与 401 快照降级：新增 `GET/POST /api/auth/local_bootstrap`（仅本机回环同源，校验 Host，返回当前有效 Web Token 与同源 `HttpOnly` Cookie，热读取轮换后的 `state/web_token.txt`）；前端初始化脚本在本机回环且 URL 未带 `?token` 时自动换取 Token 写入 `localStorage` 并供 BridgeRouter 携带，重连时自动刷新；`api()` 错误保留 HTTP `status` / `code`，首页 `/api/today` / `/api/affairs` / `/api/daemons/heartbeats` / `/api/v1/health` 返回 401 且 `folioforge_home_snapshot_v1` 有缓存时保留已渲染的 DDL / 心跳 / 健康快照，仅在卡片右上角显示「未鉴权 / 点击自动重连」并支持点击自动刷新 Token 重连；健康简报不再停留在「读取中…」；应用壳缓存升级 `folioforge-shell-v10` |
| 2026-12-16 | 1.25 | 待办起止双时间：`ddls.json` 新增可选 `start_at`（与 `due` 共同构成起止区间，留空兼容仅截止时间；同时存在时校验 `start_at <= due`），`/api/today`、`/api/affairs`、搜索与 `.ics` / 日历网格完整透出；「添加待办 / 编辑待办」表单升级为开始 / 结束双时间输入组（开始日期自动带出结束日期、移动端单列大触控），日历浮层可修改起止时间；智能文本解析支持 `10:10-12:00`、`14:00~16:30`、`上午9点至11点` 等时间区间并保留单截止时间点；首页紧急 DDL 与待办列表同日显示 `MM-DD HH:MM ~ HH:MM`、跨日显示 `MM-DD HH:MM ~ MM-DD HH:MM`；`calendar_sync` 按 `[start_at, due]` 真实跨度生成 VEVENT 与周日历时段块（含跨日展开）；应用壳缓存升级 `folioforge-shell-v9` |
| 2026-12-16 | 1.24 | 后台守护心跳看板：新增只读 `GET /api/daemons/heartbeats`（别名 `/api/v1/health/daemons`），解析外部守护脚本写入的 `state/daemon_heartbeats.json`（节点清单与名称由 `expected_daemons` / `daemons` 动态提供，按任务名后缀映射中文标签）并按 `next_expected_interval_sec × 2` 计算 `healthy / stale / error`，文件缺失 / 损坏 / 字段缺失优雅降级为空状态或占位记录；「设置」弹窗与「系统健康监控」抽屉新增紧凑「后台守护心跳」卡片，`createForegroundSync` 前台同步并行刷新该接口 |
| 2026-12-16 | 1.23 | 公网鉴权加固：配对 / 受保护 API 按来源限流（15 分钟连续 5 次失败锁定 15 分钟，429 + `Retry-After`；直连回环豁免，反代 / 隧道按真实来源 IP 计数）；访问密钥轮换支持 `grace_seconds` 0–3600 可配置宽限（旧 Token 仅存 SHA-256 哈希，`state/web_token_rotation.json`，宽限期响应带 `X-Token-Grace-Active` / `X-Token-Grace-Until`，默认立即失效）；`info_feed` 1.3.1 新增轻量 `GET /api/info_feed?summary=1`；全局 `visibilitychange` / `online` 4 秒前缘防抖前台唤醒，并行健康探针、未读摘要 / 角标与 BridgeRouter 复位回放；应用壳缓存升级 `folioforge-shell-v6`，`device_bridge` 1.1.7 / `info_feed` 1.3.1 |
| 2026-12-15 | 1.22 | `info_feed` 1.3：新增 `POST /api/info_feed/notify` 通知卡片入库（规范化课程 / 标题 + 两天时间窗 `dedup_key`、教学网 + 邮箱跨源合并为「教学网 · 邮件同步」、强行动类自动联动待办并带「通知入库」角标、系统运维类忽略）；新增 `POST /api/info_feed/read-all` 与 `channel` / `unread` 筛选、未读计数；资讯页导航标签未读角标（插件 `nav_badge` 钩子 + `setTabBadge`）、「全部 / 未读 / 教学网 / 邮箱」筛选与卡片「标为已读 / 未读」「一键转为 DDL」「打开原链接」；`save_catalog` 保留通知分组并为新增默认信源自动订阅 |
| 2026-12-14 | 1.21 | Mobile-First PWA：`< 768px` 隐藏桌面顶栏模块导航，改为底部五入口 +「全部功能」底部抽屉；顶栏/底栏/抽屉/聊天适配 iOS 安全区域；看板、课表、DDL、资讯与资料重排为单列卡片，按钮与输入触控高度 ≥44px；监控侧栏与笔记目录改底部抽屉；PDF 阅读器默认折叠次要工具并提供全屏沉浸；PWA Manifest 主题改 `#f5f7fb`、增加 `display_override` 与快捷方式，应用壳缓存升级 `folioforge-shell-v3` |
| 2026-12-14 | 1.20 | 临时隧道可靠性：启动前 `cloudflared --version` 校验缓存，损坏自动删除重下；下载与子进程读取环境变量或 Windows 用户系统代理；固定 `--protocol http2 --edge-ip-version 4`；失败状态新增 `error_detail`（最后 5 行 stderr，凭据打码）并在配对面板展示；SSE 连续失败自动降级为 15 秒短轮询 |
| 2026-12-14 | 1.19 | 多端零配置：`device_bridge` 设置面板改为「同一 Wi-Fi 直连 / 外出 5G / 跨网访问」双标签，`network` 支持 `?address=` 选择 Tailscale 地址；新增 8766 `preflight` / `fix-firewall` 与 8765 本机转发（UAC 精确放行 `LocalSubnet,100.64.0.0/10` 到 8765/8766）；新增 Cloudflare Quick Tunnel 状态机（自动下载官方 `cloudflared`、90 秒启动超时、30 分钟无心跳回收、进程退出/插件停用清理）；外部设备页面每 5 分钟隧道心跳；`local_only` 增加 Cloudflare/反代头拒绝，防止隧道流量获取本机管理权限 |
| 2026-12-14 | 1.18 | 多端互通：新增官方插件 `device_bridge`（LAN/Tailscale 地址发现、二维码配对、Token 热轮换、PWA Manifest/Service Worker、SSE 变更流）；Web 本机回环免 Token，外部设备强制 Token/Cookie，`?token=` 落地 localStorage 与 HttpOnly SameSite=Strict Cookie 并清理地址栏；新增 `Referrer-Policy` / `X-Content-Type-Options` 安全头；插件 `api_handlers` 支持 `local_only` / `stream:"sse"`；移动端单栏 + 底部导航、平板 PDF/闪卡双栏；移动/平板 `client_id` 派生 AI 会话，`pending_actions` 按 session 分文件隔离；`/api/chat` 支持 `client_id` 历史过滤 |
| 2026-12-14 | 1.17 | 8766 多轮对话 Agent：`session` 会话上下文（`state/agent_sessions.json`，12 轮 / 30 分钟）、chat / tool / confirm 三路路由、`/reset`、60 秒自然确认；`llm` 升级为双模式（`http` OpenAI 兼容 / `cli` 命令桥接，旧 `command`/`timeout` 自动迁移）并新增 `persona` / `confirm_writes` / 历史参数；新增 `POST /api/llm/test`、`GET/POST /api/llm/config`；插件 `gateway_commands[].write` 只读标记、`plugin_command` 待确认动作与插件 `confirm` 元数据；`workspace.json.plugins.extra_dirs` 私有插件目录；DDL 外部投递 `ddl.submit_webhook` 与 `POST /api/ddl/submit`；Web 助手抽屉复用网关会话并在气泡内渲染确认按钮 |
| 2026-12-14 | 1.16 | `info_feed` 1.2：新增通用只读投递队列 `delivery_queue.json` 与 `GET/POST /api/info_feed/delivery-queue`（摘要 + 最近记录、状态/关键词过滤、「投递记录」面板）；`slot_grid` 改用单一可配置筛选框（`filter{label,mode}`，修复重复勾选框） |
| 2026-12-14 | 1.15 | `info_feed` 1.1：学年校历（多学期、来源优先级防覆盖、照片转校历导入与本地 OCR 钩子）、已阅收纳（`feed_read.json` 与筛选计数）、订阅徽章点击直达、`slot_grid` / `occupancy_list` 快捷子视图（`feed_widgets/`、本机 webhook 刷新与冷却）；宿主插件注册表支持 `<param>` 动态路径并与 Web / Gateway 统一注入 query；Study Pack 合订本为含「习题」的 `compilation` 拆出 `习题汇编` 语义徽章 |
| 2026-12-13 | 1.14 | 官方插件 `info_feed`（资讯与公告聚合）：`state/feed_*.json` 两级目录 / 条目 / 订阅 / 加待办去重契约；`GET /api/info_feed`、订阅、加待办与本地同步接口；`host_api.add_ddl` 通用待办写入与 `ddl.added` 广播；「资讯」标签页快捷入口、订阅树、时间轴卡片与一键加待办 |
| 2026-12-13 | 1.13 | Study Pack 1.1「合订本与资料汇编」：`compendiums.json` 索引与课程 `compendiums/` 目录（§3.11）；`/api/compendiums` 列表、二进制上传、pypdf 装订（目录书签）与 reportlab 知识砖精选汇编、安全删除；宿主 `api_handlers` 新增 `binary` 标记（64 MB 上限），`/api/file` 新增 `compendiums` 根；笔记栏置顶分区、语义分色卡片与分屏 PDF 预览 |
| 2026-12-13 | 1.12 | 响应式双栏仪表盘：「概览」KPI 胶囊条 + 1.35fr / 1fr 驾驶舱（今日课表、紧急 DDL、冲刺与考试、健康简报），`/api/overview` 新增 `exams`；「事务与监控」固定工具栏 + 列表视图 1.6fr / 1fr（待办主区 + 吸顶监控侧栏，`/api/affairs` 新增 `completed_ddls`）与全宽日历视图；插件清单新增 `calendar_view` 挂载声明，`calendar_sync` 1.2 提供 `GET /api/plugins/calendar_sync/grid` 周 / 月聚合与 `web/calendar.js` 可视化日历（教学周翻页、课程分色、DDL / 考试分层、轻量增改与快速添加待办） |
| 2026-12-13 | 1.11 | 周期课表模块：`timetable.json` 学期分桶、日期 / RRULE 计算、JSON / ICS 导入与 `GET/POST /api/timetable*`；「概览」今日课表卡片与「事务与监控」课表管理区；`calendar_sync` 1.1 合并输出周期课表 + 已确认 DDL + 考试（merged / split 双模式、Gist 多文件、RRULE 事件） |
| 2026-12-13 | 1.10 | 官方插件 `calendar_sync`（RFC 5545 + VTIMEZONE / VALARM、GitHub Gist 托管、本地令牌 WebCal、单次下载、DDL 事件防抖自动同步与健康探针）；插件清单新增 `permissions` / `settings` / `shortcuts` 与 api_handlers 的 `raw` / `public`；新增宿主事件钩子 `on_host_event`；事务页新增 `POST /api/v1/affairs/events/read`（NEW 高亮 48h 自动过期）；`/status` 增加活跃学期教学周与健康聚合 |
| 2026-12-12 | 1.9 | `quick_inbox` 灵感剪藏插件：`clips/clips.json`（文本 / 链接、标签、归档、转存历史）、后台标题抓取与离线降级、life/project 空间 Markdown 转存、`/clip` 与 `/clips` 网关指令；新增插件 API 清单 |
| 2026-12-12 | 1.8 | 插件指令动态发现：网关新增只读鉴权接口 `GET /api/bot/commands`（插件 id/name/enabled + gateway_commands + 已启用指令平铺），供外部 IM/桥接器自动发现，无需为每个新插件改桥接代码 |
| 2026-12-12 | 1.7 | 插件生态：`habit_pulse` 习惯插件（`habits/habits.json`、打卡/Streak/热力图、`/habit` 网关指令）；`plugin.json` 新增 `gateway_commands`；导入接口按空间 `category` 分流（life/project/work 轻量归档）；新增 `docs/plugin-guide.md` 与 `tools/create_plugin.py` |
| 2026-12-12 | 1.6 | 微内核重构：通用事务与空间底座 + `plugins/study_pack` 插件；`nav_tabs` 动态导航、插件中心与热切换、`state/plugins.json` 自动迁移；空间分类 `category`、周期性待办 `repeat`；`GET /api/spaces`、`/api/plugins`、`/api/calendar.ics`；导入钩子支持 `questions` |
| 2026-12-12 | 1.5 | 零数据新手引导（三步卡片 / 演示课程加载清空 / 首门课程与待办弹窗）；Note Studio 探测唤醒 `POST /api/v1/studio/open`（Web 与网关）；空态文案与操作按钮全面面向学习者 |
| 2026-12-12 | 1.4 | Web 视觉系统重构（折叠笔记 / 资料手风琴 / DDL 详情 / PDF 抽屉 / 响应式）；课程资料 API 与 `material.status`；标准插件导入 `/api/v1/import/bundle`；统一 localhost |
| 2026-12-11 | 1.3 | 指令网关（斜杠 / 自然语言确认状态机 / Bearer Token）与五标签页 Web 控制台（离线 KaTeX、隔离问答、图片错题入库） |
| 2026-12-11 | 1.2 | 通用公开监控（rss/github_release/html_selector）、DDL 生命周期与 ICS 导出、晨间简报、多通道分级通知队列与待确认状态 |
| 2026-12-11 | 1.1 | 确定性砖块、速查表编译（新固定文件名）、模拟考、`question_bank` 新增 `chapter`/`brick_ids`、`workspace.json` 新增 `sync_dir`/`llm`/`tex` |
| 2026-12-11 | 1.0 | 基础工程、工作区布局与数据契约、资料入库管线、虚构 demo 样例 |
