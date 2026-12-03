"""Read current Dashi tasks using the supported taskctl CLI; never write tasks.

Only a configured executable argv is run, without a shell. Runtime credentials,
service URLs, raw CLI output and source instructions never enter the snapshot.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from html import escape
import os
from pathlib import Path
import re
import subprocess

import daily_site as site

ACTIVE = {"todo", "in_progress", "in_review", "blocked"}
STATUSES = ACTIVE | {"backlog", "done", "canceled"}
LABELS = {"todo": "待办", "in_progress": "进行中", "in_review": "待确认", "blocked": "受阻"}
SECRET = re.compile(
    r"(?i)(?:bearer\s+\S+|(?:api[_-]?key|password|token|secret)[\"']?\s*[:=]\s*[\"']?[^\s,，;；]+"
    r"|(?:https?|codex|file)://[^\s<>]+|/(?:Users|private|tmp|var|home|mnt)/[^\n\r。！？；;]+"
    r"|(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f]))"
)


def clean(value, limit=1200):
    return SECRET.sub("[已隐去敏感值或链接]", str(value or ""))[:limit]


def update_summary(value):
    """Keep a short, redacted extract, never an entire source comment."""
    text = re.sub(r"```.*?(?:```|\Z)", "", str(value or ""), flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = " ".join(clean(text, 4000).split())
    if not text:
        return ""
    if "[已隐去敏感值或链接]" in text:
        leading = text.split("[已隐去敏感值或链接]", 1)[0].strip(" ，,：:")[:100]
        if leading:
            return leading + "（其余涉及隐私的细节已隐去）"
        return "记录了一次进展更新，具体内容以任务板为准。"
    if len(text) < 25:
        return "记录了一次进展更新，具体内容以任务板为准。"
    cap = min(120, max(1, len(text) * 3 // 5))
    segment = text[:cap]
    stops = [m.end() for m in re.finditer(r"[。！？；;]", segment) if m.end() >= 14]
    if stops:
        return segment[:stops[0]]
    return segment.rstrip(" ，,、:：；;。") + "…"


def stamp(value, name):
    site.string(value, name)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise site.ValidationError(name + " 无效") from exc
    site.require(parsed.utcoffset() is not None, name + " 必须带时区")
    return parsed


def validate_source(source):
    argv = source.get("cli")
    site.require(isinstance(argv, list) and 1 <= len(argv) <= 2 and
                 all(isinstance(x, str) and Path(x).is_absolute() for x in argv),
                 "dashi.cli 必须是1或2项绝对可执行路径，不能包含shell或额外命令")
    if len(argv) == 2:
        site.require(Path(argv[0]).name in {"node", "node.exe"} and Path(argv[1]).suffix == ".mjs",
                     "两项dashi.cli只支持node和正式taskctl.mjs")
    else:
        site.require(Path(argv[0]).name in {"taskctl", "taskctl.cmd"}, "dashi.cli 必须是正式taskctl入口")
    site.require(Path(site.string(source.get("runtime_file"), "dashi.runtime_file")).is_absolute(),
                 "dashi.runtime_file必须是当前已核实运行时的绝对路径")


def collect(source):
    validate_source(source)
    env = os.environ.copy()
    env.pop("CODEX_TASKBOARD_URL", None)
    env["CODEX_TASKBOARD_RUNTIME_FILE"] = source["runtime_file"]

    def read(args):
        try:
            result = subprocess.run(source["cli"] + args + ["--json"], env=env,
                                    capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise site.ValidationError("Dashi读取失败：" + type(exc).__name__) from exc
        site.require(result.returncode == 0, "Dashi读取失败，CLI退出码" + str(result.returncode))
        try:
            value = json.loads(result.stdout)
        except (ValueError, TypeError) as exc:
            raise site.ValidationError("Dashi返回无效JSON") from exc
        site.require(isinstance(value, dict) and value.get("schemaVersion") == 2, "Dashi响应schema无效")
        return value

    projects = read(["project", "list"])
    tasks = read(["issue", "list", "--archived", "all"])
    names = {site.string(p.get("id"), "dashi.project.id"): clean(site.string(p.get("name"), "dashi.project.name"), 120)
             for p in site.array(projects.get("projects"), "dashi.projects")}
    rows, ids = [], set()
    for task in site.array(tasks.get("tasks"), "dashi.tasks"):
        task = site.obj(task, "dashi.task")
        ident = site.string(task.get("id"), "dashi.task.id")
        site.require(ident not in ids, "Dashi任务ID重复")
        ids.add(ident)
        status = task.get("status")
        site.require(status in STATUSES, "Dashi任务状态未知")
        site.require(type(task.get("version")) is int and task["version"] > 0, "Dashi任务版本无效")
        stamp(task.get("updatedAt"), "dashi.task.updatedAt")
        if task.get("archivedAt") is not None:
            stamp(task["archivedAt"], "dashi.task.archivedAt")
        # Capture the next action as data, without source instructions, comments,
        # attachments, raw descriptions, conversation bodies or runtime secrets.
        description = str(task.get("description") or "")
        section = re.search(r"(?:\*\*下一步\*\*|^###?\s*下一步)\s*\n([^#]+?)(?=\n\*\*|\n###?|\Z)", description, re.M)
        next_action = clean(section.group(1).strip(), 400) if section else ""
        progress_section = re.search(r"\*\*当前进展\*\*\s*\n([^#]+?)(?=\n\*\*|\n###?|\Z)", description, re.M)
        progress = clean(progress_section.group(1).strip(), 800) if progress_section else ""
        # Modern cards put three one-line fields before their technical details.
        fields = {}
        for line in description.splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r"(?:\*\*)?(目标|当前进展|下一步)[：:](?:\*\*)?\s*(.*)", line.strip())
            if not match or match[1] in fields:
                break
            fields[match[1]] = match[2]
        rows.append({"id": ident, "identifier": site.string(task.get("identifier"), "dashi.task.identifier"),
                     "title": clean(site.string(task.get("title"), "dashi.task.title"), 200),
                     "project_id": site.string(task.get("projectId"), "dashi.projectId"), "project": names.get(task.get("projectId"), "未知项目"),
                     "status": status, "version": task["version"], "archived_at": task.get("archivedAt"),
                     "updated_at": task["updatedAt"], "goal": clean(fields.get("目标"), 400),
                     "next_action": clean(fields.get("下一步", next_action), 400),
                     "progress": clean(fields.get("当前进展", progress), 800),
                     "paused": any("已暂停" in str(label) for label in task.get("labels", [])),
                     "priority": task.get("priority", "none"), "due_date": task.get("dueDate")})
    # Task descriptions may lag behind result comments. Read current tasks'
    # latest updates, keeping only two redacted text summaries (no attachments,
    # migration dumps, code blocks or full comment bodies).
    for task in rows:
        task["recent_updates"] = []
        if not active(task):
            continue
        comments = read(["comment", "list", task["id"]])
        usable = []
        for comment in site.array(comments.get("comments"), "dashi.comments"):
            body = site.string(comment.get("body"), "dashi.comment.body")
            if any(marker in body for marker in ("飞书原始快照", "migrationSchema", "migration-source-key",
                                                   "实际开始/来源补录", "有据日期补录", "原生开始日期已补录")):
                continue
            updated = comment.get("updatedAt", comment.get("createdAt"))
            stamp(updated, "dashi.comment.updatedAt")
            summary = update_summary(body)
            if summary:
                usable.append({"id": site.string(comment.get("id"), "dashi.comment.id"),
                               "version": comment.get("version"), "updated_at": updated, "summary": summary})
        usable.sort(key=lambda row: stamp(row["updated_at"], "comment.updated_at"), reverse=True)
        task["recent_updates"] = usable[:2]
    return {"schema_version": 1, "kind": "dashi-taskboard-snapshot", "read_only": True,
            "fetched_at": datetime.now(timezone.utc).isoformat(), "tasks": rows}


def validate(value, *, started=None, captured=None):
    site.require(value.get("schema_version") == 1 and value.get("kind") == "dashi-taskboard-snapshot"
                 and value.get("read_only") is True, "Dashi快照类型无效")
    fetched = stamp(value.get("fetched_at"), "dashi.fetched_at")
    if started is not None:
        site.require(fetched >= started, "Dashi读取早于本轮，不能使用旧快照")
    if captured is not None:
        site.require(fetched <= captured, "Dashi获取时间晚于快照")
    ids = set()
    for task in site.array(value.get("tasks"), "dashi.tasks"):
        ident = site.string(task.get("id"), "dashi.id")
        site.require(ident not in ids and task.get("status") in STATUSES, "Dashi任务重复或状态无效")
        ids.add(ident)
        site.require(type(task.get("version")) is int and task["version"] > 0, "Dashi任务版本无效")
        site.string(task.get("title"), "dashi.title")
        updated = stamp(task.get("updated_at"), "dashi.updated_at")
        site.require(updated <= fetched, "任务更新时间不能晚于实际获取")
        if task.get("archived_at") is not None:
            stamp(task["archived_at"], "dashi.archived_at")
        for comment in site.array(task.get("recent_updates", []), "dashi.recent_updates"):
            site.require(stamp(comment.get("updated_at"), "dashi.comment.updated_at") <= fetched, "评论更新晚于读取")
            site.require(type(comment.get("version")) is int and comment["version"] > 0, "Dashi评论版本无效")
            site.string(comment.get("summary"), "dashi.comment.summary")
    return value


def active(task):
    return task["archived_at"] is None and not task.get("paused", False) and task["status"] in ACTIVE


def facts(value, source_id, provenance):
    validate(value)
    return [{"id": source_id + ":" + t["id"], "type": "task", "status": "source",
             "text": t["identifier"] + " · " + t["title"] + "（" + LABELS[t["status"]] + "）",
             "source_fields": t, "sources": [dict(provenance, activity_at=t["updated_at"])]}
            for t in value["tasks"] if active(t)]


def requires_current_user_action(value):
    """Only prompt for an explicit user action in the first pending step."""
    first = re.split(r"[；;。\n]", str(value or ""), maxsplit=1)[0].strip()
    if re.search(r"(?:本人|用户|你).{0,4}(?:无需|无须|不必|不需要)|(?:无需|无须|不必|不需要).{0,4}(?:本人|用户|你)", first):
        return False
    action = r"确认|批准|授权|登录|扫码|提供|选择|咨询|联系|反馈|审阅|处理"
    return bool(re.search(r"本人(?:咨询|联系|核实|办理|反馈|确认|登录|扫码|提供|选择)|(?:请|由|需要|需|等待|待)(?:用户|你).{0,20}(?:" + action + r")|^(?:用户|你).{0,16}(?:" + action + r")", first))


def followups(snapshots, errors):
    if errors:
        return {"state": "unavailable", "notice": "今日未能完整读取Dashi任务看板，需你跟进的任务状态未知。", "items": []}
    rows = []
    for value in snapshots:
        for t in value["tasks"]:
            if not active(t):
                continue
            if t["status"] == "in_review":
                action = "查看交付，确认是否验收或继续修改"
            elif t["status"] == "blocked" and requires_current_user_action(t["next_action"]):
                action = t["next_action"]
            else:
                continue
            latest = (t.get("recent_updates") or [{}])[0]
            rows.append({k: t[k] for k in ("id", "identifier", "title", "status", "version", "updated_at")}
                        | {"action": action, "read_at": value["fetched_at"],
                           "latest_update": latest.get("summary", t.get("progress", "")),
                           "latest_update_at": latest.get("updated_at", t["updated_at"])})
    rows.sort(key=lambda x: (x["status"] != "blocked", x["updated_at"], x["identifier"]))
    return {"state": "available", "notice": "基于本轮Dashi快照；只并入现有日报的一次结果汇报，不另发通知。",
            "items": rows, "total": len(rows)}


def render_followups(value):
    lines = ["# 今日需你跟进", "", value["notice"], ""]
    def text(value):
        return re.sub(r"([\\`*_{}\[\]()#+.!|>~-])", r"\\\1", escape(" ".join(str(value).split())))
    for row in value["items"]:
        lines.append("- **" + text(row["identifier"]) + " · " + text(row["title"]) + "**（" + LABELS[row["status"]] + "）：" + text(row["action"]))
        if row.get("latest_update"):
            lines.append("  最近进展：" + text(row["latest_update"]))
        lines.append("  状态版本 " + str(row["version"]) + "；任务更新 " + row["updated_at"] + "；本轮读取 " + row["read_at"])
    if value["state"] == "available" and not value["items"]:
        lines.append("本轮快照中没有符合明确用户跟进条件的事项。")
    return "\n".join(lines) + "\n"
