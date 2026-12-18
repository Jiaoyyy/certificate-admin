# AI 交互证据范围

本项目使用 Codex 的主会话和 W、R、U 三个子会话。见 [UTC 索引](session-index.csv) 和 [原始交互](sessions/)。项目指令见根目录 AGENTS.md、.agents/skills 和 openspec/config.yaml。每个子会话保留继承的规划上下文，因此开头有重复。子会话创建调用的返回位于主会话，按 call_id 关联。

工具包括 Codex 协作与命令执行、PDF 技能及 Poppler、OpenSpec CLI 与 apply 技能、浏览器技能和内置浏览器、Git、Shell、Python、uv、SQLite、Node.js、npm、Vite、Vitest、pytest、HTTPX、Uvicorn、curl 及系统文件工具。未使用其他 AI 编码或行内补全服务。版本以会话及验证日志为准。

ai/export.py 按项目四个会话 ID 从本机 Codex 原生 JSONL 保留用户消息、全部公开助手回复、Agent 协调消息、工具调用与返回。原始行含时间、编辑命令、错误及失败结果。模型取自 turn_context 写入索引。内部运行时指令、内部推理和遥测不属于公开交互，未导出。命令工具自身截断的部分无法从返回记录还原，保留截断标记。交互副本对题面联系邮箱和本地 Git 邮箱作 [REDACTED: contact email] 窄替换。本机原日志不变。较早的规划快照及 Git 作者元数据仍可能包含邮箱，公开仓库前请核对历史。

三个子会话均已结束。主会话的最后一次导出无法同时包含导出命令自身的返回和随后发出的最终回复。若索引 ended_at 为空，表示当前仍是阶段快照。会话结束后在原机仓库运行以下命令，再复核交互范围和 Git 历史。新增会话需要另行登记。

```bash
python3 ai/export.py
git status --short
git log --oneline
```

最终完整性声明及独立部分由负责人本人核实。当前没有配置远程仓库，没有对外发送任何材料。
