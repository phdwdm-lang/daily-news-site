#!/usr/bin/env python3
"""Validate audited issue data and package referenced images for the fixed site.

No HTML is generated and no browser evidence is created or required. The local
packaging record binds the exact issue, audit, and resources bytes; payload.json
contains only the public API data, never private source evidence or file paths.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import uuid

import daily_site as site
import run_audit as gate


def content_type(path: Path) -> str:
    """Identify supported images from their validated bytes, not a MIME guess."""
    site.image_size(path)
    data = path.read_bytes()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    # image_size already parsed and validated the SVG document and its root.
    site.require(path.suffix.lower() == ".svg", "素材不是支持的图片：" + path.name)
    return "image/svg+xml"


def input_audit_hash(audit: dict) -> str:
    value = dict(audit)
    value.pop("qa", None)
    return site.sha256(site.canonical(value))


def describe_assets(issue: dict, assets_root: Path) -> tuple[list[dict], list[dict]]:
    assets_root = assets_root.resolve()
    public, local = [], []
    for name, path in sorted(site.validate_issue(issue, assets_root).items()):
        site.require(path.resolve().is_relative_to(assets_root / "assets"), "素材必须来自resources/assets")
        row = {"path": name, "sha256": site.sha256(path.read_bytes()), "size": path.stat().st_size,
               "content_type": content_type(path)}
        public.append(row)
        local.append({**row, "source_path": str(path.resolve())})
    return public, local


def validate_prepared(*, output: Path, issue_path: Path, audit_path: Path,
                      assets_root: Path = site.DEFAULT_ASSETS_ROOT,
                      runs_root: Path = gate.DEFAULT_RUNS_ROOT) -> dict:
    """Recheck a saved bundle before a checkpoint or actual upload."""
    issue_path, audit_path = issue_path.resolve(), audit_path.resolve()
    site.require(assets_root.resolve() == runs_root.resolve().parent.parent / "resources",
                 "数据素材根必须是当前项目resources")
    issue = site.obj(site.load_json(issue_path), "issue")
    validation = gate.validate_input_audit(issue, audit_path, assets_root, runs_root=runs_root)
    public, local = describe_assets(issue, assets_root)
    output = output.resolve()
    site.require(output.is_relative_to(runs_root.resolve()), "数据包必须保存在本项目data/runs内")
    packaging = site.obj(site.load_json(output / "packaging.json"), "packaging")
    payload_path = output / "payload.json"
    payload = site.obj(site.load_json(payload_path), "payload")
    site.require(payload == {"issue": issue, "assets": public}, "数据包内容与当前已审计数据或素材不一致")
    site.require(packaging.get("schema_version") == 1 and packaging.get("kind") == "daily-news-data-update",
                 "数据包类型无效")
    gate.timestamp(packaging.get("prepared_at"), "packaging.prepared_at")
    expected = {
        "project_root": str(runs_root.resolve().parent.parent),
        "issue_path": str(issue_path), "issue_file_sha256": site.sha256(issue_path.read_bytes()),
        "audit_path": str(audit_path), "audit_file_sha256": site.sha256(audit_path.read_bytes()),
        "assets_root": str(assets_root.resolve()),
        "date": issue["date"], "issue_sha256": site.sha256(site.canonical(issue)),
        "audit_input_sha256": input_audit_hash(site.load_json(audit_path)),
        "payload_sha256": site.sha256(payload_path.read_bytes()), "assets": local,
        "validation": validation,
    }
    for key, value in expected.items():
        site.require(packaging.get(key) == value, "数据包绑定已变化：" + key)
    return {"status": "prepared", "output": str(output), "payload": str(payload_path),
            "packaging": str(output / "packaging.json"), "date": issue["date"],
            "assets": len(public), "payload_sha256": expected["payload_sha256"],
            "issue_sha256": expected["issue_sha256"], "validation": validation}


def prepare_update(*, issue_path: Path, audit_path: Path, output: Path,
                   assets_root: Path = site.DEFAULT_ASSETS_ROOT,
                   runs_root: Path = gate.DEFAULT_RUNS_ROOT) -> dict:
    issue_path, audit_path = issue_path.resolve(), audit_path.resolve()
    site.require(assets_root.resolve() == runs_root.resolve().parent.parent / "resources",
                 "数据素材根必须是当前项目resources")
    issue = site.obj(site.load_json(issue_path), "issue")
    validation = gate.validate_input_audit(issue, audit_path, assets_root, runs_root=runs_root)
    public, local = describe_assets(issue, assets_root)
    output = output.resolve()
    site.require(output.is_relative_to(runs_root.resolve()), "数据包必须保存在本项目data/runs内")
    site.require(not any(source.is_relative_to(output) for source in (issue_path, audit_path, assets_root.resolve())),
                 "数据包输出不能包含或覆盖原始输入")
    payload = site.canonical({"issue": issue, "assets": public})
    packaging = {
        "schema_version": 1, "kind": "daily-news-data-update",
        "prepared_at": datetime.now(timezone.utc).isoformat(),
        "project_root": str(runs_root.resolve().parent.parent),
        "issue_path": str(issue_path), "issue_file_sha256": site.sha256(issue_path.read_bytes()),
        "audit_path": str(audit_path), "audit_file_sha256": site.sha256(audit_path.read_bytes()),
        "assets_root": str(assets_root.resolve()),
        "date": issue["date"], "issue_sha256": site.sha256(site.canonical(issue)),
        "audit_input_sha256": input_audit_hash(site.load_json(audit_path)),
        "payload_sha256": site.sha256(payload), "assets": local, "validation": validation,
    }
    validate = dict(issue_path=issue_path, audit_path=audit_path, assets_root=assets_root, runs_root=runs_root)
    with site.site_lock(output.parent):
        if output.exists():
            site.require(output.is_dir(), "数据包输出必须是目录")
            names = {path.name for path in output.iterdir()}
            if names >= {"payload.json", "packaging.json"}:
                return validate_prepared(output=output, **validate)
            # Only the incomplete output of the old, two-file writer can be
            # rebuilt automatically. Preserve it, and never move a receipt.
            site.require(names <= {"payload.json", "packaging.json"}, "数据包不完整且含其他证据，请先核对")
            output.rename(output.with_name(f".{output.name}.incomplete-{uuid.uuid4().hex}"))
        staging = Path(tempfile.mkdtemp(prefix=f".{output.name}.partial-", dir=output.parent))
        site.write_file(staging / "payload.json", payload)
        site.write_file(staging / "packaging.json", site.canonical(packaging))
        validate_prepared(output=staging, **validate)
        site.fsync_directory(staging)
        staging.rename(output)
        site.fsync_directory(output.parent)
        return validate_prepared(output=output, **validate)


def main(argv=None, *, runs_root: Path = gate.DEFAULT_RUNS_ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, help="重新验证已有数据包，不写入或重建文件")
    parser.add_argument("--issue", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--assets-root", type=Path, default=site.DEFAULT_ASSETS_ROOT)
    args = parser.parse_args(argv)
    try:
        if args.check is not None:
            site.require(all(value is None for value in (args.issue, args.audit, args.output)),
                         "--check不能与--issue/--audit/--output同时使用")
            packaging = site.obj(site.load_json(args.check / "packaging.json"), "packaging")
            result = validate_prepared(output=args.check, issue_path=Path(packaging["issue_path"]),
                                       audit_path=Path(packaging["audit_path"]),
                                       assets_root=Path(packaging["assets_root"]), runs_root=runs_root)
        else:
            site.require(all(value is not None for value in (args.issue, args.audit, args.output)),
                         "必须提供--issue、--audit和--output，或使用--check")
            result = prepare_update(issue_path=args.issue, audit_path=args.audit, output=args.output,
                                    assets_root=args.assets_root, runs_root=runs_root)
    except (site.ValidationError, OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
