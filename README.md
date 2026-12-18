# 多租户证书管理台

FastAPI + 文件型 SQLite，React + Vite。仅用于本地演示。管理员由 X-Actor 选择，无生产身份验证。

## 启动与验证

在仓库根目录运行，需 Bash、curl、Node.js 22.12+、npm 和 uv（自动使用 Python 3.12）或带 venv、pip 的 Python 3.11+。首次安装需能访问包仓库。

```bash
./start.sh
```

打开 [管理台](http://127.0.0.1:5173/)，[API 文档](http://127.0.0.1:8000/docs) 可查看参数。Ctrl+C 结束两端。首次启动新建 data/demo.sqlite，重启保留更改。需要干净环境时用 `DB_PATH=data/fresh-1.sqlite ./start.sh` 并选未使用的文件名。

```bash
./verify.sh
```

建议先停止开发服务，两个脚本都会执行 npm ci。验证创建隔离库，运行后端测试（含真实 HTTP 十万行验证）、前端组件测试及生产构建。详见 [第二轮实测日志](evidence/round2/verification.log)、[第二轮浏览器记录](evidence/round2/browser.md) 和 [接口契约](openspec/changes/certificate-admin-console/design.md)。

|身份头 X-Actor|时区|Safety 101 课程 ID|已发证的 Alex Lee|
|---|---|---|---|
|alice@east.test|Australia/Sydney|1|1 / E-000001|
|bob@west.test|Australia/Perth|2|2 / W-000001|

## 课程与历史

「本课最新」按租户、课程和学员 ID 分组，先按 issued_at 降序、再按 id 降序取首行，再过滤、分页。撤销后仍显示已撤销，重新签发后只显示新证。不同学员同名仍保留。切至「全部历史」可跨本租户课程搜索旧序列号、打开详情。两种视图均导出全部匹配页。列表与导出 API 指定 course_id 时为本课最新，省略时保留所有历史。跨租户课程返回 404。

升级旧库前先停止旧版服务。启动时自动在事务中迁移旧版唯一约束，仅限制同一租户、课程、学员的一张有效证。迁移保留证书、操作与审计，不删除已有数据库。校验及回滚证据见 [迁移日志](evidence/round2/migration.log) 和 [自动化测试](tests/test_write.py)。

## 复现 A1–A7

按以下顺序使用新库。另开 Bash 终端设置变量。每个场景也可在安装后独立运行 `.venv/bin/python -m pytest -s -k a2`，将 a2 替换为相应场景编号。

```bash
api=http://127.0.0.1:8000/api
alice='X-Actor: alice@east.test'
bob='X-Actor: bob@west.test'
issue_demo() {
  curl -sS -w '\nHTTP %{http_code}\n' -H "$1" -H "Idempotency-Key: $2" \
    -H 'Content-Type: application/json' --data "$4" "$api/courses/$3/issue"
}
```

### A1 租户隔离

Bob 搜索 Alex Lee 和导出只见 West。以下跨租户请求均应返回 404。用末尾的核对命令确认初始 2 张证书、0 个操作和 2 条签发审计未变。

```bash
curl -i -H "$bob" "$api/certificates/1"
issue_demo "$bob" rejected 1 '{}'
curl -i -X POST -H "$bob" "$api/certificates/1/revoke"
curl -H "$bob" "$api/certificates/export?q=Alex"
```

### A2 同键重试

并发发送两个请求，再顺序重试。三次均为 200 且结果完全一致。East 新增两张证书、两条签发审计和一个操作。自动测试另用 8 个线程同时首发。

```bash
issue_demo "$alice" demo 1 '{}' &
issue_demo "$alice" demo 1 '{}' &
wait
issue_demo "$alice" demo 1 '{}'
```

### A3 冲突

以下前两项分别更换课程和正文，均应为 409。第三项仍返回 A2 原结果。

```bash
issue_demo "$alice" demo 3 '{}'
issue_demo "$alice" demo 1 '{"note":"changed"}'
issue_demo "$alice" demo 1 '{}'
```

### A4 逐人结果

查看 A2 响应。Mia Chen、Amir Ali 为 issued，Alex Lee 为 skipped / already_certified，Ella Clark 为 skipped / incomplete。在另一新库点击「批量签发」可查看逐人结果。自动测试模拟序列号碰撞得到 failed / issue_failed，原键重放，新键仅签发仍合格者。审计异常整批回滚。

### A5 本地日期

在页面搜索 Alex Lee，按签发时间排序并查看详情和 CSV。切换管理员后重新搜索。相同 UTC 时刻 2026-01-10T13:30:00Z 分别显示 East 2026-01-11 00:30、West 2026-01-10 21:30。CSV 仅含各自日期。数据库以 UTC 存储，Python ZoneInfo 生成带索引的本地日。同日始终按证书 ID 升序。

### A6 大规模导出

```bash
.venv/bin/python -m backend.seed --large --db data/large.sqlite
DB_PATH=data/large.sqlite ./start.sh
```

先停止原服务。生成器拒绝默认路径与已有文件。East 100000 张、West 1 张。Alice 搜索 Lee，保持签发日期降序，连续下载两次，均应为 90000 行数据，序列号由 E-000001 起，跳过 10 的倍数。第 2 页下载同样导出全部匹配项。另外验证三日期无筛选十万行升降序各两次，按独立预期逐行核对。精确计时用 `.venv/bin/python -m pytest -s -k a6`，该测试自建临时大库，在第一份响应传输期间并发请求列表，验证返回 200 且先于下载结束。两份各须在 60 秒内收完并与独立预期逐行一致。

### A7 撤销

切回原演示库。Alice 打开 E-000001，先取消撤销，确认仍有效，再确认撤销。重复下列请求仍为 revoked，证书 1 只有一条 revoked 审计，历史 issued 保留。再次执行 A2 的 demo 键只回放原结果。执行下方第二个请求用新键为 Alex 重新签发，第三个请求仍只作用于旧证。可在「全部历史」搜索旧序列号。

```bash
issue_demo "$alice" demo 1 '{}'
issue_demo "$alice" replacement 1 '{}'
curl -X POST -H "$alice" "$api/certificates/1/revoke"
```

```bash
curl -X POST -H "$alice" "$api/certificates/1/revoke"
```

### 核对数据库

若指定了 DB_PATH，核对时使用同一路径。

```bash
.venv/bin/python - <<'PY'
from backend import db
with db.connect() as con:
    for table in ('certificates', 'operations', 'audit'):
        print(table, con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0])
    for row in con.execute('SELECT tenant_id, certificate_id, action, COUNT(*) FROM audit GROUP BY 1,2,3 LIMIT 20'):
        print(tuple(row))
PY
```

## A2 锁竞争与验证边界

```bash
PYTHONPATH=. .venv/bin/python evidence/round2/locking.py
PYTHONPATH=. .venv/bin/python evidence/round2/cross_worker.py
```

均使用独立临时库。原始标准要求所有同键调用得到同一结果。默认单进程下，已提交结果无需写锁即可回放。未提交首发持锁 6.5 秒时，同键请求通过进程内锁等待后得到相同 200。按键等待占用同步线程，挂起的首发可能造成长等待。

**跨进程长锁未通过 A2**。两个进程不共享该锁，首次操作未提交时，第二个进程约 5.18 秒后返回 503。之后同键重放成功，三表无额外记录。不能把后续成功算作首次通过。对照 [原版](evidence/round2/before.log)、[仅只读复查](evidence/round2/readonly.log)、[单进程协调](evidence/round2/after.log)、[跨进程](evidence/round2/cross_worker.log)。

可选方案按实现和验证工作量粗估。延长 SQLite 等待时间成本低，但仍有超时且会拖慢无关写入。单机按键使用跨进程文件锁成本中等，需处理平台差异及异常退出。跨主机持久化操作状态和等待通知成本高，涉及状态恢复及部署变更。本轮未引入这些机制。

## 边界及已知问题

- 仅支持固定演示身份和时区。SQLite WAL 仍串行写入，繁忙超时返回 503。操作结果未设过期，客户端刷新页面后会丢失未确认的重试键。
- SQLite LIKE 的非 ASCII 大小写匹配有限。服务端流式输出，浏览器下载会缓存完整文件。性能数字只代表当前本机。
- A1、A3–A7 通过。A2 限定见上。未实施权限分级、审计结构调整或防篡改、异步导出及无实测瓶颈的优化。依赖安装有 npm 提示，Starlette 测试客户端有 AnyIO 弃用警告。未覆盖生产部署或真实认证。
- [AI 索引](ai/session-index.csv)、[审核决定](ai/decision-log.md)、[导出范围与待办](ai/completeness.md)。最终会话收尾、人工声明和提交由负责人核对。
