"""Export only the four project sessions from this machine's native Codex logs."""
import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = Path.home() / ".codex/sessions/2026/12/18"
SESSIONS = {
    "01a287e1-7b29-7150-8c83-af2317708649": (
        "主 Agent 规划、协调、集成与验证",
        "b245af1 3cd40e7 e548d46 c102661 28a70eb 7272f65 b2bbe4e 07cbbe0 3eeb093 643d171 06fa4cb 7a70992 d185037 668cc55 3e52b4b 7bc680f 9b2a762 0c983e2"),
    "01a287ef-8619-73f0-946c-468ac11f66c1": ("W 数据、写入与审计", "28a70eb b2bbe4e d185037"),
    "01a287ef-a0c9-71b0-bc63-9d4d2f040e3c": ("R 查询及导出", "7272f65 668cc55"),
    "01a287ef-b66d-77b0-a321-fe07aa03486f": ("U 管理台及交互测试", "07cbbe0 3e52b4b"),
}


def redact(record):
    return re.sub(rb"(\\n)?[a-zA-Z0-9._+-]+@(?:teohcapital\.com|gmail\.com)\b",
                  rb"\1[REDACTED: contact email]", record)


def export(sid, purpose, commits):
    source, = SOURCE.glob(f"rollout-*-{sid}.jsonl")
    lines = source.read_bytes().splitlines(keepends=True)
    events = [json.loads(line) for line in lines]
    model = next(e["payload"]["model"] for e in events if e["type"] == "turn_context")
    dest = ROOT / "sessions" / (sid + ".jsonl")
    raw = []
    pending = set()
    end = ""
    for line, event in zip(lines, events):
        payload = event["payload"]
        kind = payload.get("type")
        if event["type"] == "event_msg":
            if kind == "task_started":
                end = ""
            if kind == "task_complete":
                end = event["timestamp"]
        if event["type"] != "response_item":
            continue
        if kind in ("custom_tool_call", "function_call"):
            pending.add(payload["call_id"])
        elif kind in ("custom_tool_call_output", "function_call_output"):
            pending.discard(payload.get("call_id"))
        elif kind != "agent_message" and not (
            kind == "message" and payload.get("role") in ("user", "assistant")
        ):
            continue
        raw.append(line)
    content = redact(b"".join(raw))
    if dest.exists() and not content.startswith(redact(dest.read_bytes())):
        raise ValueError(f"拒绝覆盖已修改记录 {dest}")
    dest.write_bytes(content)
    print(sid, len(raw), "items;", "ended" if end else "active", "unpaired", sorted(pending))
    return sid, "Codex", model, events[0]["timestamp"], end, "ai/sessions/" + dest.name, purpose, commits


rows = [export(sid, *info) for sid, info in SESSIONS.items()]
with (ROOT / "session-index.csv").open("w", newline="") as file:
    writer = csv.writer(file, lineterminator="\n")
    writer.writerow("session_id tool model started_at ended_at export_file purpose related_commits".split())
    writer.writerows(rows)
