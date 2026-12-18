## Context

负责人已批准本设计。时间从本次规划开始累计，审核也占用预算。第 45 分钟前完成开发、实测、README 和当时可导出的证据。最后 15 分钟由负责人独立安排及打包。达到题设时限立即停止实现，如实登记未完成项。

## Goals / Non-Goals

以真实 HTTP、磁盘数据库和可操作页面复现 A1–A7。只支持内部演示，所有写操作由服务端判定租户与资格。不引入队列、ORM、组件库、容器或生产身份系统。

## Decisions

### 负责人已批准

按同一版本的契约并行开发。D4 明确使用 UTC 存储、冗余本地日期列、索引和 Python ZoneInfo。

|事项|建议及理由|代价与替代|
|---|---|---|
|D1 撤销后资格|仅有效证书唯一，撤销后新键可重发，旧键只回放|保留所有历史，旧库需事务迁移|
|D2 幂等与失败|按租户和管理员永久保存成功结果。逐人可恢复失败计入结果，重试失败者需新键|结果表增长，同键无法重试失败者。整批回滚更简单但无法保留部分成功|
|D3 并发模型|同步事务、SQLite WAL、流式 CSV，先满足本机实测|写入串行，长读会推迟 WAL 回收。后台任务须另加轮询和清理，超出预算|
|D4 排序及检索|按本地日排序，同日固定按 ID 升序。演示数据用 SQLite 默认 LIKE，转义通配符|同日不按时分排序，非 ASCII 大小写折叠有限。完整语言排序需额外依赖|

### 启动与数据

拟用 `./start.sh` 在 Python 3.11+、Node 22.12+、npm 环境按 requirements.txt 和 package-lock.json 安装依赖，初始化缺失的演示库，启动 FastAPI 127.0.0.1:8000 与 Vite 127.0.0.1:5173，代理 /api，退出时同时清理进程。启动失败返回非零。重启不覆盖用户数据。独立 `./verify.sh` 使用临时库。批量夹具用 `python -m backend.seed --large --db data/large.sqlite`，拒绝默认路径及已存在文件，`DB_PATH=data/large.sqlite ./start.sh` 复用大库。

- East / Australia/Sydney / alice@east.test 与 West / Australia/Perth / bob@west.test 各自有 Safety 101 和 Alex Lee，ID 不同。两边各一条 Alex 已发证记录，时间同为 2026-01-10T13:30:00Z，另有已完成未发、未完成学员。East 增加第二门课程和多名合格者以验证键冲突及逐人失败。
- 大库 East 共 100000 张（含基准行），包含同名、同日、匹配和非匹配行，West 也有匹配干扰行。生成时记录可独立推导的序列号与排序基准，保留足够多匹配行。
- 表约定（id 为整数主键） tenants(id,name,tz)、admins(id,tenant_id,email 唯一)、courses(id,tenant_id,title)、learners(id,tenant_id,name)、enrollments(tenant_id,course_id,learner_id,completed)、certificates(id,tenant_id,course_id,learner_id,serial 全局唯一,issued_at UTC 文本,status)、operations(id,tenant_id,actor_id,key,fingerprint,result_json)、audit(id,tenant_id,actor_id,certificate_id,action,at UTC 文本)。
- 报名和有效证书分别唯一 (tenant_id,course_id,learner_id)，证书引用报名。租户内实体增加 (tenant_id,id) 唯一供复合外键使用，审计唯一 (tenant_id,certificate_id,action)，操作唯一 (tenant_id,actor_id,key)。种子证书也写 issued 审计。连接开启外键、busy_timeout=5000，初始化开启 WAL。证书建 (tenant_id,id)、(tenant_id,serial) 索引。
- UTC 存储，Python zoneinfo 按所属租户转换并在写入时额外保存 certificates.issue_date（YYYY-MM-DD，含种子），索引 (tenant_id,issue_date,id)。时区固定。详情及列表从同一 UTC 转出分钟显示，禁止用浏览器时区或固定偏移。

### HTTP 契约

JSON 使用 UTF-8，字段名按下表。所有路径以 /api 为前缀。每次请求带 X-Actor，值为上述邮箱，缺失或未知返回 401。服务端从管理员绑定取 tenant_id，查询、连接、计数、写入及重放均受其约束。拒绝额外请求字段和未知查询参数（422）。不存在与越权统一 404。错误体为 `{"detail":"错误说明"}`，统一处理校验错误。锁超时若返回 503，须记录 A2 未达标，可用原键重试但不得以此替代首次响应。演示头可伪造，仅限本机。

|方法及路径|请求|成功响应|
|---|---|---|
|GET /courses|无|200，数组，每项含 id、title、completed_count、total_count，计数含已发证报名|
|GET /certificates|公共查询及 page=1、page_size=20（正整数，大小上限 100）|200，{items: Certificate[], total: 整数, page, page_size}，越界空数组|
|GET /certificates/{id}|证书 ID|200，Certificate|
|POST /certificates/{id}/revoke|无正文|200，撤销后的 Certificate，重复返回相同状态|
|POST /courses/{id}/issue|必填 Idempotency-Key（1–128 可见非空 ASCII 字符），正文 {} 或 {"note":"字符串"}，备注最长 100 字，仅用于标记批次|首次和重放均 200，{operation_id: 整数, outcomes: Outcome[]}|
|GET /certificates/export|仅公共查询|200，text/csv; charset=utf-8，附件 certificates.csv，静态路径先于动态 ID 注册|

- Certificate 含整数 id 及字符串 serial、course_title、learner_name、issued_at（UTC 带 Z）、issue_local（YYYY-MM-DD HH:mm）、issue_date、status（valid 或 revoked）。Outcome 含 learner_id（整数）、learner_name、result（issued/skipped/failed）、reason（null/incomplete/already_certified/issue_failed）、serial（仅 issued 有值，其余 null）。按 learner_id 升序返回。
- 公共查询 q 默认为空，去首尾空白后按学员姓名或序列号字面子串匹配。sort 仅 learner_name、serial、course_title、issue_date（默认），order 仅 asc、desc（默认）。主键字段映射白名单，文本用 BINARY，次序始终 certificates.id ASC。值全部参数化。列表与导出复用查询，导出移除分页，含已撤销行。
- CSV 表头依次为 learner_name,course_title,serial,issue_date，标准 CSV 转义。同步生成器用独立只读连接、同一次查询，每批 1000 行，结束或断连关闭游标及连接。列表用独立连接和同步路由，避免阻塞事件循环。固定数据下验证两次输出顺序。

### 写入与页面状态

1. 解析身份并核实课程归属。先在只读事务按租户、管理员和键查已提交结果，命中即核对指纹并返回。未命中退出读事务，再 BEGIN IMMEDIATE 复核课程、作用域与指纹后决定是否执行。以课程 ID 和校验后的完整正文排序序列化后做 SHA-256。相同指纹回放原结果，异指纹 409，不改首批结果。不同租户课程先返回 404。
2. 新操作遍历所有报名。未完成优先跳过，已有有效证书跳过。每位合格者在保存点内插入唯一序列号证书和 issued 审计。仅可隔离的单人错误回滚保存点并返回 failed，系统故障整批回滚返回 500，禁止吞掉审计错误。保存完整结果后一起提交再响应。并发等待者取得锁后重读，断线重试亦可重放。
3. 撤销在事务内带租户及 valid 条件更新，仅影响一行时插入 revoked 审计，失败一起回滚。零行时按租户区分已撤销与不存在。
4. React 身份选择器使用两条演示邮箱。切换时取消或忽略旧响应，清空详情、结果和查询。搜索或排序重置页码。发证按一次意图生成 UUID，处理中禁用，网络不确定时沿用原键与正文，明确新操作才换键。逐人显示结果及原因，成功后刷新列表。详情撤销先确认，取消不发请求。下载用带头 fetch，失败显示错误，完成释放对象 URL。

### 并行边界

|执行者|唯一可写路径|交接约定|
|---|---|---|
|子 Agent W 写入与数据|backend/db.py、backend/seed.py、backend/write.py、tests/test_write.py|提供 db.connect() 返回 sqlite3.Row 连接，db.init_db() 建表，db.actor 作为 FastAPI 依赖返回含 id、tenant_id 的行，write.router 负责两项 POST|
|子 Agent R 查询与导出|backend/read.py、tests/test_read.py、tests/test_export.py|read.router 负责全部 GET，依赖 db.connect 和 db.actor，按表契约写查询和对照测试|
|子 Agent U 界面|frontend/ 全部文件含锁文件和 Vite 代理|按 HTTP 样例独立开发，可临时模拟响应，验收必须连接真实 API|
|主 Agent|其余集成文件，包括 backend/__init__.py、backend/main.py、requirements.txt、start.sh、verify.sh、tests/conftest.py、README.md、.gitignore、openspec/、ai/、AGENTS.md|注册两个无前缀 router 并统一添加 /api，统一异常处理，提供临时库 client 夹具，协调联调、提交和证据|

各子 Agent 仅读其他目录，不改共享文件、不暂存他人改动。主 Agent 按模块提交。W 先交数据库接口，R 可先写查询及预期，U 同时开发。冲突由主 Agent 更新契约并通知三方。验收证据按会话分别导出。

## Risks / Trade-offs

首次安装、等待审核和全量生成会挤占实测时间。优先跑通跨租户、并发与导出，先削减样式。导出计时包含下载到最后字节，需要记录本机环境、两次耗时、重叠请求和差异，不能用推算代替。失败时保留证据并登记，禁止将降量测试算作 A6。

## Migration Plan

新库使用 WHERE status='valid' 的部分唯一索引。旧库在事务内重建证书表以移除原表级唯一约束，保留 ID、时间、序列号、状态及复合外键。逐行对照证书、操作和审计，检查 foreign_key_check、重复启动和故障回滚。禁止删库重建。只对空库建表和播种，验证与演示分库。出现问题停止进程，切回原 DB_PATH，保留故障库排查，禁止覆盖默认库。

## Open Questions

D1–D4 已获批准，进入实施。

## 第二轮补充契约

- D5.1 列表与导出共用可选整数 course_id。先按管理员校验课程归属，越权或不存在均 404。按 tenant_id、course_id、learner_id 分组，按 UTC 实际签发时间降序、ID 降序取首行，再搜索、排序、统计和分页。禁止按姓名合并。最终展示排序仍沿用原公共查询。
- D5.2 页面默认关联选课。切换时回首页、清详情与旧批次、忽略迟到响应。全部历史视图省略 course_id，支持跨课程旧序列号检索与详情。导出跟随当前视图、搜索与排序，忽略分页。
- D5.3 最新证书已撤销时显示其状态。重发生成新 ID、序列号和实际签发时间。旧证书及其审计不变，旧键只回放原始结果。
- A2 未提交时无法读取其他事务的结果。使用受控阻塞实测所有调用，保留超时和恢复证据，报告替代方案及成本。已提交结果遇写锁时必须在释放前回放或返回 409。

### A2 实测后的单进程实现

仅只读回放在首发仍未提交时复现 503。默认服务按 tenant_id、actor_id、key 使用进程内互斥锁，先检查课程归属，等待同键首发结束后再走只读回放和事务复查。锁由弱引用表管理，不保存结果，数据库仍为唯一事实来源。跨进程长锁实测仍为 503，保留任务 10.4，不降低验收标准。详见 README。
