#!/usr/bin/env python3
"""Durable daily-run checkpoints for data delivery and historical snapshots.

Source responses stay in immutable numbered attempts. workflow.json is a compact
resume index, and workflow-events retain every completed/invalidated checkpoint.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid
from zoneinfo import ZoneInfo

import daily_site as site
import run_audit as gate
import context_profile as context
import editorial_coverage as coverage

PHASES = ("inputs", "editorial", "media", "audit", "preview", "review", "published")
DATA_PHASES = ("inputs", "editorial", "media", "audit", "prepared", "submitted")
NEXT = {
    "inputs": "采集未完成分支；重新读取待办 Page 及实际引用文件，保存 todo/page.json 和 todo/source.html。",
    "editorial": "完整读来源与待办；先按产品/功能价值判断候选并比较取舍，再定栏目和当期JSON。详读包内references/product-selection.md；本提示不能替代原文。",
    "media": "逐条取图/查缺图，实际看图；保存 bindings 和证据，执行 prepare_audit.py create。",
    "audit": "核验来源与素材审计。",
    "preview": "执行 daily_site.py validate --audit ... --preview-root ... 生成候选。",
    "review": "用 Ego 实际验收候选、逐图检查及截图，再执行 prepare_audit.py signoff。",
    "published": "执行 daily_site.py publish --audit ...，并复查当前入口。",
    "prepared": "执行prepare_data_update.py --issue ... --audit ... --output RUN/prepared，仅准备结构化数据和图片。",
    "submitted": "执行upload_issue.mjs --bundle-root RUN/prepared --site-url SITE，回读核验后登记真实receipt.json。",
}


def phase_order(state):
    # Missing delivery belongs to the old snapshot protocol. Never reinterpret
    # historical review/published checkpoints as a new API submission.
    return DATA_PHASES if state["run"].get("delivery") == "data" else PHASES


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    site.write_file(temporary, site.canonical(value))
    os.replace(temporary, path)
    site.fsync_directory(path.parent)


@contextmanager
def file_lock(path):
    with path.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise site.ValidationError("本运行已有操作进行中；不重复采集或抢占锁。") from exc
        try:
            yield handle.fileno()
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def lock(run):
    return file_lock(run / ".workflow.lock")


def day_lock(runs_root, day):
    site.issue_date(day)
    folder = runs_root.resolve() / day
    folder.mkdir(parents=True, exist_ok=True)
    site.require(not folder.is_symlink(), "日期目录不能是符号链接")
    return file_lock(folder / ".daily.lock")


def event(run, state, kind, **values):
    sequence = state.get("sequence", 0) + 1
    record = {"sequence": sequence, "at": now(), "kind": kind, **values}
    path = run / "workflow-events" / f"{sequence:06d}.json"
    site.require(not path.exists(), "工作流事件冲突；保留旧记录，不覆盖。")
    atomic_json(path, record)
    state["sequence"] = sequence


def save(run, state):
    state["updated_at"] = now()
    atomic_json(run / "workflow.json", state)


def init_run(*, runs_root=gate.DEFAULT_RUNS_ROOT, date=None, run_id=None, timezone_name="Asia/Shanghai", delivery="snapshot", today=None):
    day = date or today or datetime.now(ZoneInfo(timezone_name)).date().isoformat()
    site.issue_date(day)
    run_id = run_id or "run-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6]
    site.require(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", run_id)), "run-id 只接受字母、数字、点、横线及下划线")
    run = runs_root.resolve() / day / run_id
    site.require(not run.exists(), "运行目录已存在；用 status/collect 续跑，不覆盖旧运行。")
    run.mkdir(parents=True)
    project = runs_root.resolve().parent.parent
    config_path = project / ".daily-news/config.json"
    configured = config_path.exists() or config_path.is_symlink()
    site.require(delivery in ("data", "snapshot"), "delivery必须为data或snapshot")
    metadata = {"schema_version": 2 if configured else 1, "id": run_id, "date": day, "timezone": timezone_name,
                "started_at": now(), "selection": {"mode": "as-of" if date else "latest", "date": date},
                "delivery": delivery, "editorial_contract_version": 1, "output_contract_version": 1, "title_contract_version": 1, "estimate_contract_version": 1, "presentation_contract_version": 2, "personal_review_contract_version": 1, "task_reference_contract_version": 1}
    if delivery == "data":
        metadata["reading_contract_version"] = 1
        metadata["interest_selection_version"] = 1
        metadata["feed_content_version"] = 1
        metadata["people_posts_version"] = 1
    if delivery == "data" and date is None:
        metadata["submission_contract_version"] = 1
    if configured and any(source["kind"] == "dashi" for source in context.load_config(project)["context"].get("sources", [])):
        metadata["context_source_contract"] = "dashi-taskboard-v1"
    if delivery == "data":
        import design_collect
        design_snapshot = design_collect.freeze(project, run, day)
        if design_snapshot is not None:
            metadata["design_contract_version"] = design_snapshot["schema_version"]
    atomic_json(run / "run.json", metadata)
    state = {"schema_version": 1, "run": metadata, "branches": {}, "phases": {}, "sequence": 0}
    event(run, state, "initialized", selection=metadata["selection"])
    save(run, state)
    personal = None
    if configured:
        try:
            personal = context.snapshot(project, run)
            event(run, state, "context-snapshotted", **personal)
        except (site.ValidationError, OSError, ValueError) as exc:
            # A Page must be read after this run starts. Keep the new identity
            # recoverable while the host fetches the selected Page evidence.
            personal = {"status": "needs-input", "error": str(exc), "run_dir": str(run),
                        "next_action": "保留此运行；宿主补齐本轮真实读取证据，再执行context_profile.py snapshot --run-dir RUN。"}
            event(run, state, "context-pending", **personal)
        save(run, state)
    return {"status": "initialized", "run_dir": str(run), "selection": metadata["selection"],
            "personalization": personal or {"mode": "legacy", "message": "既有工程未配置，保留v1待办流程；新工程先setup。"}}


def load(run):
    state = site.load_json(run / "workflow.json")
    site.require(state.get("schema_version") == 1, "不支持的 workflow schema")
    site.require(state["run"] == site.load_json(run / "run.json"), "run.json 在初始化后改变；请创建新运行。")
    # A process may stop after fsyncing an event but before replacing the index.
    # Keep its record, advance the sequence, and resume from verified checkpoints.
    journal = run / "workflow-events"
    state["sequence"] = max([state.get("sequence", 0)] +
                            [int(path.stem) for path in journal.glob("*.json") if path.stem.isdigit()])
    return state


def adopt(run):
    """Register a direct collection without changing input bytes or fetching."""
    site.require(not (run / "workflow.json").exists(), "工作流已存在；用status/collect续跑")
    metadata = site.load_json(run / "run.json")
    site.require(metadata.get("id") == run.name and metadata.get("editorial_contract_version") == 1
                 and metadata.get("output_contract_version") == 1 and metadata.get("delivery") == "data",
                 "只接入由新版直接采集器创建的契约运行；不补标记伪装旧运行")
    site.require(metadata.get("selection", {}).get("mode") in ("latest", "as-of") and bool(metadata.get("timezone")), "直接采集运行缺少来源选择元数据")
    state = {"schema_version": 1, "run": metadata, "branches": {}, "phases": {}, "sequence": 0}
    for branch in ("builders", "products"):
        output = run / branch
        status = source_state(branch, output)
        state["branches"][branch] = {"status": status, "output_dir": str(output), "attempt": 0,
                                     "sha256": fingerprint(output, "tree")["sha256"]}
    event(run, state, "adopted-direct-collection", note="原输入和真实获取时间未改变；未发出网络请求")
    save(run, state)
    project = run.parents[3]
    if (project / ".daily-news/config.json").is_file():
        try:
            context.snapshot(project, run)
        except (site.ValidationError, OSError, ValueError) as error:
            return {**report(run, state), "collection": "adopted-without-fetch", "context": "needs-input", "message": str(error)}
    return {**report(run, state), "collection": "adopted-without-fetch"}


def fingerprint(path, mode="file"):
    path = Path(path)
    if mode == "tree":
        site.require(path.is_dir(), "目录缺失：" + str(path))
        # A branch pointer is allowed, but no nested symlinks to arbitrary files.
        root = path.resolve()
        files = {}
        for child in sorted(root.rglob("*")):
            site.require(not child.is_symlink(), "来源/候选目录内部不能含符号链接")
            if child.is_file():
                files[child.relative_to(root).as_posix()] = site.sha256(child.read_bytes())
        site.require(bool(files), "目录为空：" + str(path))
        digest = site.sha256(site.canonical(files))
    elif mode == "audit-input":
        value = site.load_json(path)
        value.pop("qa", None)  # Signing does not invalidate input-only audit checkpoints.
        digest = site.sha256(site.canonical(value))
    else:
        digest = site.sha256(path.read_bytes())
    return {"path": str(path.absolute()), "mode": mode, "sha256": digest}


def asset_index_fingerprint(path, identities):
    index = site.load_json(path)["items"]
    fields = ("identity", "path", "sha256", "width", "height", "visual_verified",
              "source_page", "asset_url", "resolved_url")
    selected = {identity: {key: index[identity].get(key) for key in fields}
                for identity in identities}
    return {"path": str(path.absolute()), "mode": "asset-index",
            "identities": sorted(identities), "sha256": site.sha256(site.canonical(selected))}


def checked_artifacts(run, state, record):
    assets_root = run.parents[3] / "resources"
    legacy_index_changed = False
    for row in record["artifacts"]:
        path = Path(row["path"])
        if row["mode"] == "asset-index":
            current = asset_index_fingerprint(path, row["identities"])
        else:
            current = fingerprint(path, row["mode"])
        if current["sha256"] == row["sha256"]:
            continue
        if phase_order(state) == DATA_PHASES and row["mode"] == "file" and path == assets_root / "asset-index.json":
            legacy_index_changed = True
        else:
            return False
    if legacy_index_changed:
        # Old checkpoints fingerprinted the entire shared index. Revalidate
        # the real audit and unchanged issue when unrelated entries are added.
        audit = next(Path(row["path"]) for row in record["artifacts"] if row["mode"] == "audit-input")
        issue = site.load_json(Path(record["artifacts"][0]["path"]))
        gate.validate_input_audit(issue, audit, assets_root, runs_root=run.parents[1])
    return True


def reconcile(run, state):
    invalid = None
    for phase in phase_order(state):
        record = state["phases"].get(phase)
        if not record or record.get("status") != "complete":
            continue
        if invalid is None:
            try:
                changed = not checked_artifacts(run, state, record)
            except (OSError, site.ValidationError, KeyError, TypeError, StopIteration):
                changed = True
            if changed:
                invalid = phase
        if invalid is not None:
            record.update(status="stale", reason="输入或证据变化：" + invalid, invalidated_at=now())
            event(run, state, "invalidated", phase=phase, changed_phase=invalid)
    return invalid


def report(run, state):
    phases = phase_order(state)
    next_phase = next((phase for phase in phases if state["phases"].get(phase, {}).get("status") != "complete"), None)
    action = NEXT.get(next_phase, "数据提交及回读已核验。" if phases == DATA_PHASES else "本地提交已核验；线上部署另行执行。")
    if (state["run"].get("schema_version") == 2 or (state["run"].get("output_contract_version") == 1 and (run / "context/snapshot.json").is_file())) and next_phase in ("inputs", "editorial"):
        action = ("采集未完成分支；核验本运行context/snapshot.json及所选个人参考源，none模式无需个人资料。"
                  if next_phase == "inputs" else "完整读来源与已选择的个人参考；先在工作稿判断具体功能/用户任务/设计启发并比较候选，再定栏目和JSON。详读包内references/product-selection.md。")
        if not (run / "context/snapshot.json").is_file():
            action = "个人参考快照待补齐；宿主读取所选来源后执行context_profile.py snapshot --run-dir RUN。采集可继续。"
    return {"status": "complete" if next_phase is None else "pending", "run_dir": str(run),
            "date": state["run"]["date"], "selection": state["run"]["selection"],
            "delivery": state["run"].get("delivery", "snapshot"),
            "branches": {key: {k: value[k] for k in ("status", "attempt", "output_dir") if k in value}
                         for key, value in state["branches"].items()},
            "phases": {phase: state["phases"].get(phase, {}).get("status", "pending") for phase in phases},
            "next_phase": next_phase, "next_action": action}


def source_state(branch, output):
    filename = "raw.json" if branch == "builders" else "products-manifest.json"
    value = site.load_json(output / filename)
    status = value.get("status") if branch == "builders" else value.get("state")
    if status in ("ok", "fetched_all_sources"):
        return "returned"
    if status in ("partial", "partial_sources"):
        return "partial"
    return "failed"


def collect(run, state, *, package=None, runner=subprocess.run):
    package = (package or site.PROJECT_ROOT / "skills/daily-news-site").resolve()
    collect_design = (state["run"].get("design_contract_version") in (1, 2) and
                      not any(state["phases"].get(p, {}).get("status") == "complete" for p in ("prepared", "submitted")))
    selected = []
    for branch in ("builders", "products"):
        previous = state["branches"].get(branch, {})
        try:
            unchanged = (previous.get("status") == "returned" and
                         fingerprint(Path(previous["output_dir"]), "tree")["sha256"] == previous.get("sha256"))
        except (OSError, KeyError, site.ValidationError):
            unchanged = False
        if not unchanged:
            selected.append(branch)
    if not selected and not collect_design:
        return {**report(run, state), "collection": "reused",
                "message": "沿用本运行已成功的采集及真实获取时间；未重复下载。"}
    if selected:
        attempt_root = run / "attempts"
        attempt_root.mkdir(exist_ok=True)
        number = max([int(p.name) for p in attempt_root.iterdir() if p.name.isdigit()] or [0]) + 1
        attempt = attempt_root / f"{number:04d}"
        attempt.mkdir()
        event(run, state, "collection-started", attempt=number, branches=selected)
    if collect_design:
        import design_collect
        design_started_at = now()
        event(run, state, "design-inputs-started")
    save(run, state)  # Interrupted attempts remain visible and never get overwritten.

    def execute(branch):
        output = attempt / branch
        output.mkdir()
        command = ["node", str(package / "scripts" / (branch + "-source.mjs")), "--output-dir", str(output),
                   "--mode", state["run"]["selection"]["mode"], "--timezone", state["run"]["timezone"]]
        if state["run"]["selection"]["date"]:
            command += ["--date", state["run"]["selection"]["date"]]
        try:
            completed = runner(command, capture_output=True, text=True, timeout=300)
            (output / "collector.stdout.log").write_text(completed.stdout, encoding="utf-8")
            (output / "collector.stderr.log").write_text(completed.stderr, encoding="utf-8")
            status = source_state(branch, output)
            return branch, {"status": status, "exit_code": completed.returncode}
        except (OSError, subprocess.SubprocessError, site.ValidationError) as exc:
            (output / "collector-error.txt").write_text(str(exc), encoding="utf-8")
            return branch, {"status": "failed", "error": str(exc)}

    def record(branch, result):
        output = attempt / branch
        result.update(attempt=number, output_dir=str(output), finished_at=now(),
                      sha256=fingerprint(output, "tree")["sha256"])
        # Stable aliases never overwrite actual files, only our own previous pointer.
        pointer = run / branch
        site.require(not pointer.exists() or pointer.is_symlink(), "拒绝覆盖旧原始目录：" + str(pointer))
        temporary = run / ("." + branch + "-" + uuid.uuid4().hex)
        temporary.symlink_to(output.relative_to(run), target_is_directory=True)
        os.replace(temporary, pointer)
        state["branches"][branch] = result
        event(run, state, "collection-result", branch=branch, **result)
        save(run, state)

    design_error = None
    with ThreadPoolExecutor(max_workers=len(selected)+int(collect_design)) as pool:
        jobs = [pool.submit(execute, branch) for branch in selected]
        design_job = pool.submit(design_collect.collect, run) if collect_design else None
        if design_job is not None:
            jobs.append(design_job)
        for job in as_completed(jobs):
            if job is design_job:
                try:
                    design_report = job.result()
                    event(run, state, "design-inputs", statuses={k: v["status"] for k, v in design_report["sources"].items()})
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    event(run, state, "design-inputs-failed", error_type=type(exc).__name__)
                    try:
                        design_collect.failed_collection(run, design_started_at, exc)
                    except (OSError, ValueError, TypeError, KeyError) as fallback_error:
                        design_error = fallback_error
                save(run, state)
            else:
                record(*job.result())
    reconcile(run, state)
    save(run, state)
    if design_error is not None:
        raise design_error
    if not selected:
        return {**report(run, state), "collection": "reused",
                "message": "沿用本运行已成功的采集及真实获取时间。"}
    return report(run, state)


def _checkpoint(run, state, phase, *, issue_path=None, editorial=None, audit_path=None,
               preview_dir=None, assets_root=site.DEFAULT_ASSETS_ROOT, site_root=site.DEFAULT_SITE_ROOT,
               runs_root=gate.DEFAULT_RUNS_ROOT, bundle_dir=None, receipt_path=None):
    reconcile(run, state)
    phases = phase_order(state)
    index = phases.index(phase)
    site.require(all(state["phases"].get(p, {}).get("status") == "complete" for p in phases[:index]),
                 "前置步骤未完成或已失效；先执行 status 查看断点。")
    artifacts = []
    evidence = {"scope": "artifact-validation-only; semantic and visual decisions remain agent work"}
    if phase == "inputs":
        for branch in ("builders", "products"):
            source = run / branch
            site.require(source_state(branch, source) in ("returned", "partial"), "分支无有效输入：" + branch)
            artifacts.append(fingerprint(source, "tree"))
        if state["run"].get("design_contract_version") in (1, 2):
            artifacts += [fingerprint(run / "design/config.json"), fingerprint(run / "design/manifest.json")]
            design_manifest = site.load_json(run / "design/manifest.json")
            for record in design_manifest.get("source_files", []):
                source = (run / record["path"]).resolve()
                site.require(source.is_relative_to((run / "design").resolve()), "设计来源不能越过本运行")
                artifacts.append(fingerprint(source))
        raw = site.load_json(run / "builders/raw.json")
        products = site.load_json(run / "products/products-manifest.json")
        has_builders = (any(person.get("tweets") for person in raw.get("x", []))
                        or bool(raw.get("podcasts")) or bool(raw.get("blogs")))
        has_products = any(source.get("state") == "fetched" and source.get("body_characters", 0) > 0
                           for source in products.get("sources", []))
        site.require(has_builders or has_products, "所有分支实际内容为空；保留旧站点，不登记输入完成。")
        if (state["run"].get("schema_version") == 2 or (state["run"].get("output_contract_version") == 1 and (run / "context/snapshot.json").is_file())):
            snapshot_path = run / "context/snapshot.json"
            snapshot, paths = gate.context_snapshot(fingerprint(snapshot_path), runs_root.resolve(),
                                                   gate.timestamp(state["run"]["started_at"], "run.started_at"), state["run"]["id"])
            artifacts += [fingerprint(path) for path in paths]
            evidence.update(context_mode=snapshot["effective_mode"], facts=len(snapshot["facts"]),
                            source_errors=snapshot["source_errors"])
        else:
            page = site.load_json(run / "todo/page.json")
            from prepare_audit import visualize_reference
            reference = visualize_reference(page)
            tasks = gate.parse_tasks((run / "todo/source.html").read_text(encoding="utf-8"))
            site.require(bool(tasks), "旧版待办任务为空；核对是否完整读取；通用模式请运行setup启用v2。")
            artifacts += [fingerprint(run / "todo/page.json"), fingerprint(run / "todo/source.html")]
            evidence.update(tasks=len(tasks), reference=reference)
    else:
        site.require(issue_path is not None, "本阶段必须提供 --issue")
        issue = site.load_json(issue_path)
        site.require(issue.get("date") == state["run"]["date"], "简报日期与运行日期不一致")
        assets = site.validate_issue(issue, assets_root)
        artifacts.append(fingerprint(issue_path))
        if phase == "editorial":
            if coverage.contract_version(state["run"]) is not None:
                checked = coverage.validate_editorial(run, issue, editorial)
                evidence["editorial"] = {k: v for k, v in checked.items() if k != "paths"}
                artifacts += [fingerprint(path) for path in checked["paths"]]
            else:
                site.require(editorial is not None and editorial.is_file() and editorial.stat().st_size > 0,
                             "必须提供非空 --editorial 统一工作稿；不能以采集状态代替完整阅读")
                artifacts.append(fingerprint(editorial))
        else:
            site.require(audit_path is not None, "本阶段必须提供 --audit")
            evidence["validation"] = gate.validate_run_audit(issue, audit_path, assets_root,
                runs_root=runs_root, require_qa=phase in ("review", "published"))
            if phases == DATA_PHASES:
                site.require(evidence["validation"]["run_id"] == state["run"]["id"], "审计不属于本次数据运行")
            artifacts.append(fingerprint(audit_path, "file" if phase in ("review", "published") else "audit-input"))
            artifacts += [fingerprint(path) for path in assets.values()]
            audit = site.load_json(audit_path)
            asset_index = assets_root / "asset-index.json"
            if phases == DATA_PHASES:
                identities = {row["identity"] for row in audit["media"]["products"] if row.get("identity")}
                identities.update("avatar:" + row["author"] for row in issue["builders"] if row.get("avatar"))
                import design_contract
                import reading_contract
                identities.update(identity for identity, _, _ in design_contract.assets(issue))
                identities.update(identity for identity, _, _ in reading_contract.images(issue))
                artifacts.append(asset_index_fingerprint(asset_index, identities))
            else:
                artifacts.append(fingerprint(asset_index))
            # Include every source/evidence record referenced by the audited input.
            def referenced(value):
                if isinstance(value, dict):
                    if "path" in value and "sha256" in value:
                        artifacts.append(fingerprint(Path(value["path"])))
                    for key, child in value.items():
                        if key != "qa":
                            referenced(child)
                elif isinstance(value, list):
                    for child in value:
                        referenced(child)
            referenced(audit)
            if phase in ("prepared", "submitted"):
                from prepare_data_update import validate_prepared
                site.require(bundle_dir is not None, "数据准备阶段必须提供--bundle-dir")
                packaged = validate_prepared(output=bundle_dir, issue_path=issue_path, audit_path=audit_path,
                                             assets_root=assets_root, runs_root=runs_root)
                artifacts += [fingerprint(bundle_dir / name) for name in ("payload.json", "packaging.json")]
                evidence["data_update"] = packaged
                if phase == "submitted":
                    prior = state["phases"].get("submitted", {})
                    if receipt_path is None and prior.get("status") == "complete":
                        saved_receipt = Path(prior["artifacts"][-1]["path"])
                        if saved_receipt.parent == bundle_dir and saved_receipt.name == "reconciled-receipt.json":
                            receipt_path = saved_receipt
                    receipt_path = receipt_path or bundle_dir / "receipt.json"
                    receipt = site.obj(site.load_json(receipt_path), "data receipt")
                    site.require(receipt.get("schema_version") == 1 and receipt.get("status") in ("submitted", "unchanged"),
                                 "缺少已提交并回读的真实数据回执")
                    site.require(receipt.get("date") == issue["date"]
                                 and receipt.get("issue_sha256") == packaged["issue_sha256"]
                                 and receipt.get("payload_sha256") == packaged["payload_sha256"],
                                 "数据回执日期或摘要与本次数据包不一致")
                    site.require(type(receipt.get("revision")) is int and receipt["revision"] >= 1,
                                 "数据回执缺少真实服务器revision")
                    time_field = "verified_at" if receipt.get("verification") == "readback-only" else "submitted_at"
                    if time_field == "verified_at":
                        site.require(receipt["status"] == "unchanged", "只读回执不能声明本次提交")
                    submitted = gate.timestamp(receipt.get(time_field), "receipt." + time_field)
                    prepared = gate.timestamp(site.load_json(bundle_dir / "packaging.json")["prepared_at"], "packaging.prepared_at")
                    site.require(submitted >= prepared, "数据回执早于本次数据准备")
                    site.source_url(receipt.get("site_url"), "receipt.site_url")
                    artifacts.append(fingerprint(receipt_path))
                    evidence["submission"] = receipt
            if phase in ("preview", "review", "published"):
                candidate = Path(audit["qa"]["preview_path"]) if phase in ("review", "published") else preview_dir
                site.require(candidate is not None, "候选阶段必须提供 --preview-dir")
                manifest = site.load_json(candidate / "manifest.json")
                record = manifest["issues"].get(issue["date"])
                site.require(record is not None and site.load_json(candidate / record["json"]) == issue,
                             "候选缺少本期或与当前内容不同")
                hashes = {name: site.sha256(path.read_bytes()) for name, path in sorted(assets.items())}
                site.require(record.get("assets") == hashes, "候选图片与本期输入不同")
                artifacts.append(fingerprint(candidate, "tree"))
                for name in ("render_issue.py", "personal_renderer.py"):
                    artifacts.append(fingerprint(site.PROJECT_ROOT / "scripts" / name))
                if phase in ("review", "published"):
                    artifacts += [fingerprint(Path(row["path"])) for row in audit["qa"]["evidence"]]
                evidence["generation"] = manifest["generation"]
            if phase == "published":
                active = site.active_release(site_root)
                site.require(active is not None, "本地网站未发布")
                current_manifest = site.load_json(active / "manifest.json")
                site.require(current_manifest["generation"] == evidence["generation"], "当前网站不是已签收候选")
                artifacts.append(fingerprint(site_root / "current", "tree"))
                evidence["entry"] = str(site_root / "current/index.html")
    # A checkpoint is append-only in history; later updates invalidate dependents.
    previous = state["phases"].get(phase)
    if phase == "submitted" and previous and previous["status"] == "complete" and previous["artifacts"] == artifacts:
        return report(run, state)
    record = {"status": "complete", "completed_at": now(), "artifacts": artifacts, "evidence": evidence}
    if previous and previous.get("artifacts") != artifacts:
        for later in phases[index + 1:]:
            if state["phases"].get(later, {}).get("status") == "complete":
                state["phases"][later].update(status="stale", reason="前置检查点重新绑定：" + phase)
                event(run, state, "invalidated", phase=later, changed_phase=phase)
    state["phases"][phase] = record
    event(run, state, "checkpoint", phase=phase, record=record)
    save(run, state)
    return report(run, state)


def checkpoint(run, state, phase, **options):
    phases = phase_order(state)
    site.require(phase in phases, "本运行不使用此阶段；先执行status查看交付模式与检查点")
    try:
        return _checkpoint(run, state, phase, **options)
    except (site.ValidationError, OSError, KeyError, TypeError) as exc:
        # Retain the actual error and checkpoint history for a later agent turn.
        # An unsuccessful validation can never leave this phase marked complete.
        state["phases"].setdefault(phase, {}).update(status="failed", failed_at=now(), error=str(exc))
        for later in phases[phases.index(phase) + 1:]:
            if state["phases"].get(later, {}).get("status") == "complete":
                state["phases"][later].update(status="stale", reason="前置阶段校验失败：" + phase)
                event(run, state, "invalidated", phase=later, changed_phase=phase)
        event(run, state, "checkpoint-failed", phase=phase, error=str(exc))
        save(run, state)
        raise


def packet(run, state):
    result = report(run, state)
    result["reading_rule"] = "本包仅供恢复定位。首次编辑仍须完整读取所有正文/栏目/结尾、全部Builders和已选择的个人参考；不能以摘要代替。"
    result["editorial_rule"] = "选材前在统一工作稿记录功能落地、用户任务或具体设计启发及依据，比较可能入重点的候选及临界取舍后再定栏目。技术参数不能单独替代产品价值；区分已有功能与推断。脚本仅查材料完整性，不裁定语义质量；详读包内references/product-selection.md。"
    if coverage.contract_version(state["run"]) is not None:
        result["editorial_contract"] = {"version": 1, "path": str(run / "editorial.json"),
            "rule": "逐来源正文非空行对账；候选/明确排除范围不重叠，保留每处原标题或真实开头，每个候选对应实际去向。通过仅证明来源账目一致，不证明编辑判断正确。"}
    result["inputs"] = []
    if state["run"].get("interest_selection_version") == 1:
        result["editorial_rule"] = "先读本轮任务卡目标、进展与下一步。今日重点最多三条，写清 AI 让哪个领域发生了什么重大变化。设计 RSS 先选交互灵感，再与三份通讯合并筛兴趣线索；同一件事只选一次，任务相关优先，按实际兴趣补充，合计最多五条。X 原帖留在人物动态。详见 references/reading-edition.md。"
    if state["run"].get("feed_content_version") == 1:
        result["editorial_rule"] += " 人物逐帖只整理作者内容。Follow Builders 返回的播客按源顺序逐集写简介和要点。灵感作品只取 HeyDesigner 当期推荐和 Awwwards 的 Site of the Day。"
    if state["run"].get("design_contract_version") in (1, 2):
        design_path = run / "design/manifest.json"
        result["design_inputs"] = site.load_json(design_path) if design_path.is_file() else {"status": "pending"}
        result["design_inputs_file"] = str(design_path)
        result["design_editorial_file"] = str(run / "design/editorial.json")
        result["design_completion_rule"] = "三路新增来源的状态、覆盖缺口及实际/未知费用并入同一次日报结果；设计台账与原始材料不上传。"

    for branch, filename in (("builders", "raw.json"), ("products", "products-manifest.json")):
        path = run / branch / filename
        if path.is_file():
            result["inputs"].append({**fingerprint(path), "branch": branch, "bytes": path.stat().st_size})
    if (state["run"].get("schema_version") == 2 or (state["run"].get("output_contract_version") == 1 and (run / "context/snapshot.json").is_file())):
        source = run / "context/snapshot.json"
        if source.is_file():
            snapshot = site.load_json(source)
            result["context_snapshot"] = fingerprint(source)
            result["personalization"] = {key: snapshot[key] for key in ("mode", "effective_mode", "captured_at", "source_errors")}
            result["personalization"]["facts"] = len(snapshot["facts"])
            if "task_followups" in snapshot:
                result["task_followups"] = snapshot["task_followups"]
                result["task_followups_file"] = str(run / "context/followups.md")
                result["completion_rule"] = "生成完成后将task_followups并入现有日报同一次结果汇报；保持08:00原调度，不另发通知。state为unavailable时明确任务状态未知，禁止用旧Space替代。"

    else:
        source = run / "todo/source.html"
        if source.is_file():
            result["saved_tasks"] = gate.parse_tasks(source.read_text(encoding="utf-8"))
            result["todo_snapshot"] = fingerprint(source)
            result["privacy_note"] = "旧版saved_tasks含个人资料，仅用于本次编辑，不对外分享。"
    result["checkpoint_artifacts"] = {phase: [row["path"] for row in value.get("artifacts", [])]
                                      for phase, value in state["phases"].items()}
    return result


def daily_run(runs_root, day):
    paths = []
    for path in sorted((runs_root / day).glob("*")):
        if path.is_symlink() or not (path / "run.json").is_file():
            continue
        run = site.load_json(path / "run.json")
        if run.get("delivery") == "data" and run.get("selection", {}).get("mode") == "latest":
            site.require((run.get("id"), run.get("date")) == (path.name, day),
                         "日更目录与运行标识不一致")
            paths.append(path)
    site.require(len(paths) <= 1, f"{day} 有多个日更运行，请指定原 RUN")
    return paths[0] if paths else None


def record_trigger(runs_root, observed_at, timezone_name):
    stamp = gate.timestamp(observed_at, "真实触发时刻")
    site.require(stamp <= gate.timestamp(now(), "本机时间"), "触发时间晚于本机时间")
    date = stamp.astimezone(ZoneInfo(timezone_name)).date().isoformat()
    key = site.sha256(stamp.isoformat().encode())[:20]
    folder = runs_root.resolve() / date
    path = folder / "triggers" / (key + ".json")
    site.require(not folder.is_symlink() and not path.parent.is_symlink(), "触发记录必须留在当前日期目录")
    if not path.is_file():
        atomic_json(path, {"date": date, "observed_at": stamp.isoformat(), "recorded_at": now()})
    return {"status": "trigger_recorded", "date": date, "observed_at": stamp.isoformat()}


def day_health(runs_root, day):
    """Summarize durable evidence without taking the pipeline's writer locks."""
    site.issue_date(day)
    folder = runs_root / day
    triggers = [site.load_json(path)["observed_at"] for path in sorted((folder / "triggers").glob("*.json"))]
    result = {"date": day, "triggers": sorted(triggers), "online_checked": False}
    # A correction has its own run. Keep the scheduled writer separate from published evidence.
    publications = []
    for path in sorted(folder.glob("*/workflow.json")):
        if path.parent.is_symlink():
            continue
        phase = site.load_json(path).get("phases", {}).get("submitted", {})
        receipt = phase.get("evidence", {}).get("submission", {})
        if phase.get("status") == "complete" and receipt.get("date") == day and type(receipt.get("revision")) is int:
            publications.append({"run_dir": str(path.parent), **{key: receipt.get(key) for key in
                                 ("site_url", "revision", "payload_sha256", "issue_sha256")}})
    result["registered_publications"] = sorted(publications, key=lambda row: (row["site_url"], -row["revision"]))
    run = daily_run(runs_root, day)
    if run is None:
        orphan = any(p.is_dir() and not (p / "run.json").exists() for p in folder.glob("run-*"))
        return {**result, "status": "initializing" if orphan or triggers else "trigger_not_observed"}
    if not (run / "workflow.json").is_file():
        return {**result, "status": "initializing", "run_dir": str(run)}
    state = load(run)
    summary = report(run, state)
    journal = sorted((run / "workflow-events").glob("*.json"))
    result.update(summary)
    if journal:
        last = site.load_json(journal[-1])
        result["last_event"] = {key: last[key] for key in ("at", "kind", "phase", "branch") if key in last}
    manifest_path = run / "design/manifest.json"
    if manifest_path.is_file():
        sources = site.load_json(manifest_path)["sources"]
        result["design_sources"] = {source: row.get("status") for source, row in sources.items()}
        result["uncovered_designers"] = [person["name"] for person in sources.get("designers", {}).get("people", [])
                                         if person.get("coverage") != "covered"]
    result["status"] = "locally_registered" if summary["status"] == "complete" else "pending"
    return result


def previous_run(runs_root, today):
    day = (datetime.fromisoformat(today) - timedelta(days=1)).date().isoformat()
    try:
        run = daily_run(runs_root, day)
        if run and load(run)["phases"].get("submitted", {}).get("status") != "complete":
            return {"status": "pending_verification", "date": day, "run_dir": str(run)}
    except (site.ValidationError, OSError, ValueError, KeyError, TypeError) as exc:
        return {"status": "verification_blocked", "date": day, "message": str(exc)}
    return None


def start_daily(runs_root, timezone_name, *, today=None):
    runs_root = runs_root.resolve()
    today = today or datetime.now(ZoneInfo(timezone_name)).date().isoformat()
    with day_lock(runs_root, today):
        run = daily_run(runs_root, today)
        if run is None:
            result = init_run(runs_root=runs_root, timezone_name=timezone_name, delivery="data", today=today)
        else:
            with lock(run):
                state = load(run)
                if state["phases"].get("submitted", {}).get("status") != "complete" and reconcile(run, state):
                    save(run, state)
                result = report(run, state)
                if result["status"] != "complete":
                    result["status"] = "resumed"
        previous = previous_run(runs_root, today)
        if previous:
            result["previous_reconciliation"] = previous
        return result


def bundle_for_run(run, state):
    prepared = state["phases"].get("prepared", {}).get("evidence", {}).get("data_update", {})
    candidates = [Path(prepared["output"])] if prepared.get("output") else [
        run / name for name in ("data-update", "prepared")]
    bundles = [path for path in candidates if (path / "packaging.json").is_file()
               and (path / "payload.json").is_file()]
    site.require(len(bundles) <= 1, "同一运行有多个数据包，请明确选择")
    if not bundles:
        return None
    bundle = bundles[0]
    site.require(not bundle.is_symlink() and bundle.resolve().parent == run, "数据包不属于本次运行")
    return bundle


def site_worker(args, credential, lock_fds):
    command = ["node", str(Path(__file__).with_name("upload_issue.mjs")), *args]
    try:
        result = subprocess.run(command, input=credential, capture_output=True, encoding="utf-8",
                                pass_fds=lock_fds, timeout=120 if "verify" in args else None)
    except subprocess.TimeoutExpired:
        raise site.ValidationError("只读核对超时，保留原包和回执") from None
    site.require(result.returncode == 0, result.stderr.strip() or "网站核对命令失败")
    return site.obj(json.loads(result.stdout), "网站核对结果")


def trusted_receipt(path):
    try:
        receipt = site.obj(site.load_json(path), "data receipt")
        if (receipt.get("schema_version") != 1 or receipt.get("status") not in ("submitted", "unchanged")
                or type(receipt.get("revision")) is not int or receipt["revision"] < 1):
            return None
        field = "verified_at" if receipt.get("verification") == "readback-only" else "submitted_at"
        gate.timestamp(receipt.get(field), field)
        return receipt
    except (OSError, site.ValidationError, ValueError):
        return None


def record_submission(run, state, bundle, pack, observed, site_url, runs_root):
    keys = ("date", "issue_sha256", "payload_sha256")
    site.require(all(observed.get(key) == pack[key] for key in keys)
                 and observed.get("site_url") == site_url
                 and type(observed.get("revision")) is int and observed["revision"] > 0,
                 "网站核对结果与本地包不一致")
    receipt_path = bundle / "receipt.json"
    original = trusted_receipt(receipt_path) if receipt_path.exists() else None
    comparable = (original and original.get("site_url") == site_url and
                  all(original.get(key) == pack[key] for key in keys))
    if comparable:
        site.require(original.get("revision") == observed["revision"],
                     "线上修订与原回执不一致，保留原回执和当前结果待核对")
        # A readback never rewrites the real original submission time.
        if observed.get("verification") == "readback-only":
            atomic_json(bundle / "latest-readback.json", observed)
    else:
        if receipt_path.exists():
            receipt_path = bundle / "reconciled-receipt.json"
            site.require(observed.get("verification") == "readback-only",
                         "已有无法绑定的回执，保留原证据")
            existing = trusted_receipt(receipt_path) if receipt_path.exists() else None
            if existing and all(existing.get(key) == observed[key] for key in (*keys, "site_url", "revision")):
                observed = existing
        atomic_json(receipt_path, observed)
    result = checkpoint(run, state, "submitted", issue_path=Path(pack["issue_path"]),
                        audit_path=Path(pack["audit_path"]), bundle_dir=bundle, receipt_path=receipt_path,
                        runs_root=runs_root, assets_root=runs_root.parents[1] / "resources")
    return {**observed, "run_dir": str(run), "local_status": result["status"],
            "receipt": str(receipt_path)}


def reconcile_submission(run, bundle, site_url, credential, *, runs_root, today, worker=site_worker):
    day = run.parent.name
    site.require(run.parent.parent == runs_root and run.resolve() == run,
                 "恢复必须使用项目 data/runs 下的真实运行目录")
    site.require(day <= today, "不能提交未来日期")
    with day_lock(runs_root, day) as day_fd, lock(run) as run_fd:
        state = load(run)
        site.require(state["run"]["delivery"] == "data" and state["run"]["date"] == day,
                     "仅恢复归属此日期的数据运行")
        if state["phases"].get("submitted", {}).get("status") == "complete":
            return {"status": "already_registered", "date": day, "run_dir": str(run)}
        intent = run.parent / ".submission-intent.json"
        bundle = bundle or bundle_for_run(run, state)
        common = ["--site-url", site_url]
        if bundle is None:
            observed = worker([*common, "--workflow-mode", "verify", "--probe-day", day],
                              credential, (day_fd, run_fd))
            return pending_if_uncertain(observed, intent.exists())
        site.require(bundle.resolve() == bundle and bundle.parent == run, "数据包不属于此运行")
        pack = site.load_json(bundle / "packaging.json")
        site.require(Path(pack["audit_path"]).is_relative_to(run) and pack["date"] == day,
                     "数据包未绑定本次运行的日期及审计")
        args = dict(issue_path=Path(pack["issue_path"]), audit_path=Path(pack["audit_path"]),
                    bundle_dir=bundle, runs_root=runs_root, assets_root=runs_root.parents[1] / "resources")
        if reconcile(run, state):
            save(run, state)
        if state["phases"].get("prepared", {}).get("status") != "complete":
            checkpoint(run, state, "prepared", **args)
        else:
            from prepare_data_update import validate_prepared
            validate_prepared(output=bundle, **{key: value for key, value in args.items() if key != "bundle_dir"})
            recorded = state["phases"]["prepared"]["evidence"]["data_update"]
            site.require(recorded["output"] == str(bundle) and recorded["payload_sha256"] == pack["payload_sha256"],
                         "请选择当前已制备检查点绑定的数据包")
        has_prior_evidence = (intent.exists() or (bundle / "receipt.json").exists() or
                              (bundle / "reconciled-receipt.json").exists())
        can_create = (day == today and state["run"].get("submission_contract_version") == 1
                      and not has_prior_evidence)
        if can_create:
            site.require(daily_run(runs_root, day) == run, "同日有多个候选或当前包不是日更运行")
        command = [*common, "--bundle-root", str(bundle), "--workflow-mode", "create" if can_create else "verify"]
        if can_create:
            command += ["--submit-intent", str(intent)]
        observed = worker(command, credential, (day_fd, run_fd))
        if observed["status"] not in ("submitted", "unchanged"):
            return pending_if_uncertain(observed, has_prior_evidence or day == today)
        site.require(can_create or observed.get("verification") == "readback-only",
                     "恢复核对返回了非只读结果")
        return record_submission(run, state, bundle, pack, observed, site_url, runs_root)


def pending_if_uncertain(observed, uncertain):
    if uncertain and observed["status"] == "not_published":
        return {**observed, "status": "pending_verification",
                "message": "线上暂未出现。缺少可证明从未提交的证据，本轮只读核对。"}
    return observed


def submit_daily(bundle, site_url, credential, *, runs_root, today=None, worker=site_worker):
    runs_root = runs_root.resolve()
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    site.require(bundle.is_dir(), "数据包目录不存在")
    bundle = bundle.absolute()
    site.require(bundle.resolve() == bundle, "数据包路径不能是符号链接")
    run = bundle.parent

    def attempt(target, package):
        try:
            return reconcile_submission(target, package, site_url, credential,
                                        runs_root=runs_root, today=today, worker=worker)
        except (site.ValidationError, OSError, ValueError, KeyError, TypeError) as exc:
            return {"status": "verification_blocked", "date": target.parent.name, "message": str(exc)}

    result = attempt(run, bundle)
    if run.parent.name == today:
        previous = previous_run(runs_root, today)
        if previous:
            result["previous_reconciliation"] = (attempt(Path(previous["run_dir"]), None)
                                                  if "run_dir" in previous else previous)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("--date")
    init.add_argument("--run-id")
    init.add_argument("--timezone", default="Asia/Shanghai")
    init.add_argument("--runs-root", type=Path, default=gate.DEFAULT_RUNS_ROOT)
    init.add_argument("--delivery", choices=("data", "snapshot"), default="data",
                      help="日常默认只提交数据；snapshot仅供旧版HTML归档维护")
    submit = sub.add_parser("submit")
    submit.add_argument("--bundle-dir", type=Path, required=True)
    submit.add_argument("--site-url", required=True)
    for name, field in (("trigger", "observed-at"), ("health", "date")):
        child = sub.add_parser(name)
        child.add_argument("--" + field, required=True)
        child.add_argument("--runs-root", type=Path, default=gate.DEFAULT_RUNS_ROOT)
    sub.choices["trigger"].add_argument("--timezone", default="Asia/Shanghai")
    for name in ("status", "collect", "checkpoint", "packet", "adopt"):
        child = sub.add_parser(name)
        child.add_argument("--run-dir", type=Path, required=True)
        if name == "collect":
            child.add_argument("--package", type=Path)
        if name == "checkpoint":
            child.add_argument("--phase", choices=tuple(dict.fromkeys(PHASES + DATA_PHASES)), required=True)
            for key in ("issue", "editorial", "audit", "preview-dir", "bundle-dir", "receipt"):
                child.add_argument("--" + key, type=Path)
            child.add_argument("--assets-root", type=Path, default=site.DEFAULT_ASSETS_ROOT)
            child.add_argument("--site-root", type=Path, default=site.DEFAULT_SITE_ROOT)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            if args.delivery == "data" and args.date is None and args.run_id is None:
                result = start_daily(args.runs_root, args.timezone)
            else:
                result = init_run(runs_root=args.runs_root, date=args.date, run_id=args.run_id, timezone_name=args.timezone,
                                  delivery=args.delivery)
        elif args.command == "trigger":
            result = record_trigger(args.runs_root, args.observed_at, args.timezone)
        elif args.command == "health":
            result = day_health(args.runs_root, args.date)
        elif args.command == "submit":
            origin = args.site_url.rstrip("/")
            site.require(bool(re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?", origin)),
                         "网站必须是 Sites 返回的 HTTPS origin")
            credential = sys.stdin.read(16385)
            site.require(0 < len(credential) <= 16384, "需要通过私有标准输入传入站点凭据")
            result = submit_daily(args.bundle_dir, origin, credential, runs_root=gate.DEFAULT_RUNS_ROOT)
        else:
            run = args.run_dir.resolve()
            site.require(run.is_relative_to(gate.DEFAULT_RUNS_ROOT.resolve()), "run-dir 必须属于项目 data/runs")
            with lock(run):
                state = None if args.command == "adopt" else load(run)
                if args.command == "adopt":
                    result = adopt(run)
                    print(json.dumps(result, ensure_ascii=False, indent=2))
                    return 0
                reconcile(run, state)
                save(run, state)
                if args.command == "collect":
                    result = collect(run, state, package=args.package)
                elif args.command == "checkpoint":
                    result = checkpoint(run, state, args.phase, issue_path=args.issue, editorial=args.editorial,
                        audit_path=args.audit, preview_dir=args.preview_dir, assets_root=args.assets_root, site_root=args.site_root,
                        bundle_dir=args.bundle_dir, receipt_path=args.receipt)
                else:
                    result = packet(run, state) if args.command == "packet" else report(run, state)
    except (site.ValidationError, OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(args.command == "submit" and result.get("status") in ("verification_blocked", "conflict", "pending_verification"))


if __name__ == "__main__":
    raise SystemExit(main())
