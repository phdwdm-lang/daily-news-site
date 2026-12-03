#!/usr/bin/env python3
"""Fixed editorial output contract. Pure validation; scaffold writes only explicit drafts."""
from __future__ import annotations
import argparse
import json
import re
import unicodedata
from pathlib import Path
import sys
import daily_site as site

VERSION = 1
STATES = {"available", "none", "unavailable", "forbidden", "historical_reuse"}

TITLE_LIMITS = {"featured": 21, "personal": 25, "quick": 28, "unselected": 28, "podcast": 25}

def title_units(value: str) -> float:
    units = 0
    for char in value:
        cp = ord(char)
        if unicodedata.category(char).startswith("M") or cp == 0x200D or 0xFE00 <= cp <= 0xFE0F:
            continue
        if (0x2E80 <= cp <= 0xA4CF or 0xAC00 <= cp <= 0xD7AF or 0xF900 <= cp <= 0xFAFF
            or 0xFE10 <= cp <= 0xFE6F or 0xFF01 <= cp <= 0xFF60 or 0xFFE0 <= cp <= 0xFFE6
            or 0x1F000 <= cp <= 0x1FAFF or cp >= 0x20000):
            units += 100
        elif re.fullmatch(r"[A-Za-z0-9]", char):
            units += 55
        else:
            units += 30 if cp <= 0x7F else 65
    return units / 100

def validate_titles(issue: dict, run: dict) -> None:
    version = run.get("title_contract_version")
    site.require(version is None or (type(version) is int and version == 1), "不支持的 title_contract_version")
    if version is None:
        return  # Historical evidence retains its original contract.
    site.require(type(issue.get("title_contract_version", 1)) is int and issue.get("title_contract_version", 1) == 1,
                 "issue.title_contract_version 无效")
    rows = [(category, row) for category in ("featured", "personal", "quick", "unselected")
            for row in site.array(site.obj(issue.get("product"), "product").get(category), category)]
    rows.extend(("podcast", episode) for episode in site.podcast_entries(issue))
    for category, row in rows:
        row = site.obj(row, category)
        full = row.get("title_zh") or row.get("title")
        display = site.string(row.get("display_title", full), category + ".display_title")
        site.require(not any(char in display for char in "\r\n") and "…" not in display and "..." not in display,
                     "展示标题必须单行完整表意，不得以省略号通过校验")
        limit = TITLE_LIMITS[category]
        site.require(title_units(display) <= limit,
                     f"{category} 展示标题为{title_units(display):g}中文等效字，超过{limit}；保留完整title并另写简洁display_title")


def validate(issue: dict, run: dict, run_dir: Path) -> list[Path]:
    if run.get("output_contract_version") is None:
        return []  # Preserve genuine historical runs.
    import reading_contract
    site.require(reading_contract.enabled(run) == reading_contract.enabled(issue), "运行与 issue 的 reading_contract_version 须一致")
    site.require(run.get("interest_selection_version") == issue.get("interest_selection_version"), "运行与 issue 的兴趣筛选版本须一致")
    site.require(run.get("feed_content_version") == issue.get("feed_content_version"), "运行与成稿的 Feed 供稿版本须一致")
    reading_contract.validate(issue)
    site.require(type(run["output_contract_version"]) is int and run["output_contract_version"] == VERSION,
                 "不支持的 output_contract_version")
    site.require(type(issue.get("output_contract_version")) is int and issue.get("output_contract_version") == VERSION, "issue 缺少 output_contract_version: 1")
    validate_titles(issue, run)
    estimate_version = run.get("estimate_contract_version")
    site.require(estimate_version is None or (type(estimate_version) is int and estimate_version == 1), "不支持的 estimate_contract_version")
    status = site.obj(issue.get("context_status"), "context_status")
    site.require(status.get("state") in STATES, "context_status.state 无效")
    site.string(status.get("note"), "context_status.note")
    product = site.obj(issue.get("product"), "product")
    presentation = run.get("presentation_contract_version")
    site.require(presentation is None or (type(presentation) is int and presentation in {1, 2}), "不支持的 presentation_contract_version")
    if presentation in {1, 2}:
        site.require(type(issue.get("presentation_contract_version")) is int and issue.get("presentation_contract_version") == presentation, f"issue 缺少 presentation_contract_version:{presentation}")
        overview = site.obj(issue.get("overview"), "overview")
        summary = site.string(overview.get("summary"), "overview.summary")
        site.require(len(summary) <= 280, "总览应简短，summary不得超过280字符")
        references = site.array(overview.get("sources"), "overview.sources")
        site.require(bool(references), "总览必须绑定本期已收集事实的来源")
        allowed_urls = {row.get("url") for key in ("featured", "personal", "quick", "unselected") for row in product.get(key, [])}
        allowed_urls.update(source.get("url") for key in ("featured", "personal", "quick", "unselected") for row in product.get(key, []) for source in row.get("sources", []))
        allowed_urls.update(source.get("url") for row in issue.get("builders", []) for source in row.get("links", []))
        allowed_urls.update(source.get("url") for episode in site.podcast_entries(issue) for source in episode.get("links", []))
        for reference in references:
            reference = site.obj(reference, "overview.sources[]")
            site.string(reference.get("text"), "overview.sources.text")
            site.source_url(reference.get("url"), "overview.sources.url")
            site.require(reference["url"] in allowed_urls, "总览来源必须存在于本期真实条目，不能编造引用")
    personal = site.array(product.get("personal"), "personal")
    if status["state"] in {"none", "unavailable", "forbidden"}:
        site.require(not personal, "个人来源未选/不可读/FORBIDDEN 时不得伪造关联")
    import design_contract
    paths = design_contract.evidence(issue, run_dir)
    if status["state"] == "historical_reuse":
        site.require(bool(run.get("revision_of")), "历史关联复用仅适用于明确修订")
        origin = site.obj(run.get("reuse", {}).get("personal_issue"), "reuse.personal_issue")
        path = Path(site.string(origin.get("path"), "personal_issue.path")).resolve()
        project_runs = run_dir.resolve().parents[1]
        site.require(path.is_relative_to(project_runs) and path.is_file(), "关联原稿必须在本项目 data/runs 内")
        site.require(site.sha256(path.read_bytes()) == origin.get("sha256"), "关联原稿哈希改变")
        old = site.load_json(path)
        site.require(old.get("date") == issue.get("date"), "关联复用必须为同日修订")
        original = {row["url"]: row for row in old["product"]["personal"]}
        for row in personal:
            site.require(row.get("url") in original, "不能借历史复用增加新关联")
            for field in ("title", "label", "url", "core", "relation", "question", "image"):
                site.require(row.get(field) == original[row["url"]].get(field), "历史个人关联不得改写：" + field)
        for key in ("audit_path", "receipt_path"):
            proof = Path(site.string(origin.get(key), "personal_issue." + key)).resolve()
            site.require(proof.is_relative_to(project_runs) and proof.is_file(), "历史关联缺少原审计/提交回执")
            record = site.load_json(proof)
            site.require(record.get("issue_sha256") == site.sha256(site.canonical(old)), "原审计/提交回执与关联原稿不一致")
            if key == "receipt_path": site.require(record.get("status") == "submitted", "关联原稿未经提交回读")
            paths.append(proof)
        paths.append(path)
    for category in ("featured", "personal", "quick", "unselected"):
        for row in site.array(product.get(category), "product." + category):
            row = site.obj(row, category + "[]")
            for field in ("candidate_id", "title", "label", "url", "core"):
                site.string(row.get(field), category + "." + field)
            if category == "featured":
                site.validate_lead(row.get("lead"), "featured.lead")
                if presentation == 2:
                    display = site.obj(row.get("display"), "featured.display")
                    compact = site.string(display.get("compact_title"), "featured.display.compact_title")
                    site.require(title_units(compact) <= 9 and not any(char in compact for char in "\r\n…") and "..." not in compact,
                                 "手机展示短标题须完整表意且不超过9中文等效字，完整title不改")
                if estimate_version == 1:
                    site.string(row["lead"]["estimated_minutes"].get("basis"), "estimated_minutes.basis：简述本条了解范围与复杂度，不要求时长来源")
                sources = site.array(row.get("sources"), "featured.sources")
                site.require(bool(sources), "灵感必须有 sources 真实来源数组")
                for source in sources:
                    site.string(source.get("text"), "sources.text")
                    site.source_url(source.get("url"), "sources.url")
                site.require(row["url"] in {source["url"] for source in sources}, "灵感主链接必须包含在 sources")
            if category == "personal":
                site.string(row.get("relation"), "personal.relation")
                site.string(row.get("question"), "personal.question", blank=True)
            if category in {"quick", "unselected"}:
                site.require(row.get("image") is None, category + " 不配图")
    for row in site.array(issue.get("builders"), "builders"):
        for field in ("author", "one_sentence"):
            site.string(row.get(field), "builders." + field)
        site.require(bool(site.array(row.get("paragraphs"), "builders.paragraphs")), "Builders 正文不能为空")
        site.require(bool(site.array(row.get("links"), "builders.links")), "Builders 原帖不能为空")
        if run.get("people_posts_version") == 1:
            publication = site.obj(row.get("publication"), "builders.publication")
            posts = site.array(publication.get("posts"), "builders.publication.posts")
            site.require(bool(posts) and all(isinstance(post, dict) and "paragraphs" in post for post in posts),
                         "新运行的 Builder 正文须逐条绑定原帖")
            site.validate_builder_post_copy(row, "Builder " + row["author"])
        if presentation == 2 or "highlights" in row:
            phrases = site.array(row.get("highlights"), "builders.highlights")
            site.require(len(phrases) <= 6, "每位Builder最多6个关键词，不凑数")
            checked = []
            for phrase in phrases:
                phrase = site.string(phrase, "builders.highlights[]")
                site.require(2 <= len(phrase) <= 48 and title_units(phrase) <= 16 and not any(char in phrase for char in "\r\n<>"), "关键词须为不超过16中文等效字的简短纯文本")
                site.require(any(phrase in paragraph for paragraph in row["paragraphs"] if isinstance(paragraph, str)), "高亮词必须原样出现在本卡作者正文中")
                checked.append(phrase)
            site.require(len(set(checked)) == len(checked), "高亮词不可重复")
        if run.get("feed_content_version") != 1 and (presentation in {1, 2} or "analysis" in row):
            analysis = site.array(row.get("analysis"), "builders.analysis")
            source_urls = {source.get("url") for source in row["links"]}
            for entry in analysis:
                entry = site.obj(entry, "builders.analysis[]")
                site.string(entry.get("text"), "builders.analysis.text")
                refs = site.array(entry.get("source_urls"), "builders.analysis.source_urls")
                site.require(bool(refs), "分析须绑定本卡原帖，不能为布局编造分析")
                for url in refs:
                    site.source_url(url, "analysis.source_urls[]")
                    site.require(url in source_urls, "分析依据必须是本卡真实来源")
    site.string(issue.get("source_note"), "source_note")
    return paths

def scaffold(run_dir: Path, output: Path) -> dict:
    run = site.load_json(run_dir / "run.json")
    site.require(run.get("output_contract_version") == VERSION, "运行入口未启用固定输出契约")
    site.require(not output.exists(), "草稿目录已存在；不覆盖已有稿")
    output.mkdir(parents=True)
    issue = {"schema_version": 1, "output_contract_version": VERSION, "date": run["date"],
        "context_status": {"state": "none", "note": "填写实际资料状态；FORBIDDEN不可绕过。"},
        "product": {k: [] for k in ("featured", "personal", "quick", "unselected")},
        "builders": [], "podcast": None, "source_note": ""}
    if run.get("title_contract_version") == 1:
        issue["title_contract_version"] = 1
    if run.get("estimate_contract_version") == 1:
        issue["estimate_contract_version"] = 1
    if run.get("presentation_contract_version") in {1, 2}:
        issue["presentation_contract_version"] = run["presentation_contract_version"]
        issue["overview"] = {"summary": "", "sources": []}
    if run.get("reading_contract_version") == 1:
        issue["reading_contract_version"] = 1
        if run.get("interest_selection_version") == 1:
            issue["interest_selection_version"] = 1
        issue.setdefault("overview", {})["highlights"] = []
    if run.get("feed_content_version") == 1:
        from reading_contract import feed_episode_drafts
        issue["feed_content_version"] = 1
        raw_path = run_dir / "builders/raw.json"
        drafts = [draft for _, draft in feed_episode_drafts(site.load_json(raw_path))] if raw_path.is_file() else []
        issue["podcast"] = drafts[0] if drafts else None
        issue["additional_podcasts"] = drafts[1:]
    if run.get("design_contract_version") in (1, 2):
        import design_collect
        snapshot = site.load_json(run_dir / "design/config.json")
        manifest_path = run_dir / "design/manifest.json"
        manifest = site.load_json(manifest_path) if manifest_path.is_file() else {}
        issue.update(design_contract_version=run["design_contract_version"], designers={"status": manifest.get("sources", {}).get("designers", {}).get("status", "not_configured"), "window": snapshot["window"], "people": []}, design_inspiration=[])
        site.write_file(output / "design-editorial.template.json", site.canonical({"schema_version":1,"run_id":run["id"],"reviewed_at":"","reviewer":"","scope_note":"","selected":[]}))
    ledger = {"schema_version": 1, "run_id": run["id"], "selection_note": "", "sources": [], "candidates": []}
    site.write_file(output / "issue.template.json", site.canonical(issue))
    site.write_file(output / "editorial.template.json", site.canonical(ledger))
    if run.get("personal_review_contract_version") == 1:
        site.write_file(output / "personal-review.template.json", site.canonical({
            "schema_version": 1, "run_id": run["id"], "reviewed_at": "", "reviewer": "",
            "scope_note": "", "context_state": "", "inputs": {
                "issue_sha256": "", "editorial_sha256": "", "builders_sha256": "", "context": []},
            "items": [], "empty_personal_reason": ""}))
    return {"status": "drafts-created-not-validated", "output": str(output),
            "instructions": "按references/output-contract.md填写全部必填字段；空草稿不能发布。"}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("scaffold", "check"):
        child = sub.add_parser(command)
        child.add_argument("--run-dir", type=Path, required=True)
        if command == "scaffold": child.add_argument("--output", type=Path, required=True)
        else:
            child.add_argument("--issue", type=Path, required=True)
            child.add_argument("--editorial", type=Path)
            child.add_argument("--assets-root", type=Path, default=site.DEFAULT_ASSETS_ROOT)
    args = parser.parse_args()
    try:
        if args.command == "scaffold": result = scaffold(args.run_dir.resolve(), args.output.resolve())
        else:
            import editorial_coverage
            issue = site.load_json(args.issue)
            site.validate_issue(issue, args.assets_root)
            import run_audit
            builders = run_audit.validate_builders(issue, site.load_json(args.run_dir / "builders/raw.json"))
            result = editorial_coverage.validate_editorial(args.run_dir, issue, args.editorial)
            result = {k: v for k, v in result.items() if k != "paths"}
            result["builders"] = builders
            result["scope"] = "fixed-fields-and-source-accounting; not media audit, semantic acceptance or publication"
    except (site.ValidationError, OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"status": "error", "message": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__": raise SystemExit(main())
