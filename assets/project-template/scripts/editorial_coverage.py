#!/usr/bin/env python3
"""Check saved source-line coverage and candidate/output correspondence.

This is an accounting contract, not a judgment of editorial quality. Exclusion
reasons, product value and comparisons remain statements for an editor to review.
No source is fetched and no record is written by this module.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote_plus, urlsplit

import daily_site as site
import output_contract

DESTINATIONS = ("featured", "personal", "quick", "unselected")
EXCLUSIONS = {"advertisement", "self_promotion", "navigation", "layout_context", "duplicate", "other"}


def layout_context_has_cta(text: str) -> bool:
    """Catch explicit calls to register/subscribe, not ordinary prose or headings."""
    return bool(re.search(r"(?im)^\s*(?:RSVP\b|Register\s+(?:now|for)\b|Sign\s+up\s+for\b|Subscribe\s+(?:now|to)\b|Join\s+(?:our|the)\s+(?:next|live|webinar)\b)", text))


def contract_version(run: dict) -> int | None:
    version = run.get("editorial_contract_version")
    site.require(version is None or (type(version) is int and version == 1),
                 "不支持的 editorial_contract_version")
    return version


def _saved(path: Path, root: Path, label: str) -> Path:
    path = path.resolve()
    site.require(path.is_relative_to(root.resolve()) and path.is_file(), label + " 必须是本运行内已保存文件")
    return path


def _key(value: dict, label: str) -> tuple[str, str]:
    return (site.string(value.get("title"), label + ".title").strip(),
            site.source_url(value.get("url"), label + ".url").rstrip("/"))


def _text(value: str) -> str:
    return " ".join(value.split())


def _link_identity(value: str) -> tuple:
    """Only ignore UTM marketing parameters; keep every other URL component."""
    parts = urlsplit(value)
    query = tuple(part for part in (parts.query.split("&") if parts.query else [])
                  if not unquote_plus(part.partition("=")[0]).lower().startswith("utm_"))
    return parts.scheme, parts.netloc, parts.path, query, parts.fragment


def _saved_links(value: dict) -> set[str]:
    urls = []
    for key in ("issue_url", "original_url", "final_url", "requested_url", "url"):
        urls.append(value.get(key))
    meta = value.get("meta")
    if isinstance(meta, dict):
        urls.extend(meta.get(key) for key in ("og:url", "twitter:url"))
    for row in value.get("links", []) if isinstance(value.get("links", []), list) else []:
        if isinstance(row, dict):
            urls.extend((row.get("url"), row.get("href")))
    # Other link schemes in a newsletter footer are not article evidence.
    return {site.source_url(url, "已保存来源链接") for url in urls
            if isinstance(url, str) and url.startswith(("https://", "http://"))}


def _named_link_targets(value: dict) -> dict[str, set[tuple]]:
    """Literal anchor names only; ambiguous or prose associations stay editorial."""
    targets = {}
    for row in value.get("links", []) if isinstance(value.get("links"), list) else []:
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            continue
        label = _text(row["text"]).strip().casefold()
        url = row.get("url", row.get("href"))
        if len(label) >= 3 and isinstance(url, str) and url.startswith(("https://", "http://")):
            targets.setdefault(label, set()).add(_link_identity(site.source_url(url, "原始命名链接")))
    return targets


def _opening_name(quote: str) -> str:
    # Tool lists commonly use an icon followed by "Name: description".
    head = re.split(r"[:：]", quote, maxsplit=1)[0]
    return _text(re.sub(r"^[^\w]+", "", head)).strip().casefold()


def source_inventory(run_dir: Path) -> tuple[dict[str, Path], Path]:
    """Inventory the current products alias, including bodies from partial fetches."""
    manifest_path = _saved(run_dir / "products/products-manifest.json", run_dir, "products manifest")
    manifest = site.obj(site.load_json(manifest_path), "products manifest")
    expected = {}
    declared = set()
    for row in site.array(manifest.get("sources"), "products manifest.sources"):
        row = site.obj(row, "products manifest.source")
        source_id = site.string(row.get("source"), "products manifest.source.source")
        site.require(re.fullmatch(r"[A-Za-z0-9_-]+", source_id) is not None, "来源 id 无效")
        site.require(source_id not in declared, "products manifest 来源重复")
        declared.add(source_id)
        body = run_dir / "products" / source_id / "body.txt"
        if row.get("state") == "fetched":
            site.require(body.is_file(), "已获取来源缺少 body.txt：" + source_id)
        if body.exists():
            expected[source_id] = _saved(body, run_dir, "来源正文")
    actual = {p.parent.name for p in (run_dir / "products").glob("*/body.txt")}
    site.require(actual == set(expected), "实际 body.txt 与 products manifest 来源集合不一致")
    return expected, manifest_path


def design_rss_evidence(run_dir, issue, candidates, referenced, candidate_sources, source_links, exclusions=()):
    """Bind each selected RSS occurrence to its own saved work, never the whole feed's links."""
    manifest_path = run_dir / "design/manifest.json"
    feeds = site.load_json(_saved(manifest_path, run_dir, "设计来源清单"))["sources"] if manifest_path.is_file() else {}
    if (run_dir / "design/config.json").is_file():
        site.require({"heydesigner", "awwwards"} <= feeds.keys(), "设计清单缺少 RSS 来源状态")
    works = {r["id"]: r for feed in ("heydesigner", "awwwards") for r in feeds.get(feed, {}).get("candidates", [])}
    def work_identity(url):
        scheme, host, path, query, _ = _link_identity(url)
        return scheme, host.lower(), path.rstrip("/"), query

    reserved = {work_identity(work["url"]) for work in issue.get("design_inspiration", [])}
    for work in issue.get("design_inspiration", []):
        source = work.get("source", {})
        if source.get("id") == "awwwards":
            reserved.add(work_identity(source["url"]))
    paths = []
    owners = {}
    dispositions = {}
    for cid, candidate in candidates.items():
        if candidate["destination"] in ("personal", "featured"):
            site.require(not any(work_identity(url) in reserved for url in candidate["urls"]),
                         "交互灵感已收录的作品不能再入兴趣线索")
        for ref in site.array(candidate.get("rss_refs", []), "candidate.rss_refs"):
            work = works.get(site.string(ref, "设计 RSS 条目 ID"))
            site.require(work and work.get("duplicate_of") != "previous_issue", "设计 RSS 引用缺失或作品已重复：" + ref)
            site.require(work["url"] in candidate["urls"], "RSS 候选须保留作品原文")
            site.require(ref not in candidate_sources[cid], "RSS 候选引用重复")
            site.require(ref not in dispositions, "设计 RSS 条目有多个去向：" + ref)
            dispositions[ref] = cid
            source_links[ref] = {work["url"], work["source_url"]}
            unique_urls = source_links[ref] if work["source"] == "awwwards" else {work["url"]}
            for url in unique_urls:
                identity = work_identity(url)
                site.require(owners.setdefault(identity, cid) == cid, "同一 RSS 作品应合并为一个候选")
            candidate_sources[cid].add(ref)
            referenced.add(cid)
            original = _saved(run_dir / work["original_check"], run_dir / "design/rss" / work["source"], "RSS 作品原文")
            site.require(site.load_json(original).get("url") == work["url"], "RSS 作品原文与候选不一致")
            paths.extend([manifest_path, original])
    for exclusion in exclusions:
        exclusion = site.obj(exclusion, "rss_exclusions[]")
        ref = site.string(exclusion.get("ref"), "rss_exclusions.ref")
        site.require(ref in works and not works[ref].get("duplicate_of") and ref not in dispositions,
                     "设计 RSS 排除项未知、重复或已入选：" + ref)
        site.require(exclusion.get("kind") in {"advertisement", "navigation", "self_promotion"},
                     "独立编辑内容必须登记实际去向：" + ref)
        site.string(exclusion.get("reason"), "设计 RSS 排除依据")
        dispositions[ref] = None
    for ref, work in works.items():
        duplicate = work.get("duplicate_of")
        if duplicate == "previous_issue":
            continue
        site.require(ref in dispositions, "设计 RSS 漏记去向：" + ref + " " + work["url"])
        if duplicate:
            site.require(duplicate in dispositions and dispositions[ref] == dispositions[duplicate],
                         "本轮重复的设计 RSS 须合并到同一去向：" + ref)
    for work in issue.get("design_inspiration", []):
        if work.get("id"):
            cid = dispositions.get(work["id"])
            site.require(cid and candidates[cid]["destination"] == "design_inspiration",
                         "已选交互作品缺少对应设计 RSS 引用：" + work["id"])
    # An edition may contain many distinct stories. Only deduplicate their direct article URLs.
    editions = {work_identity(r["source_url"]) for r in works.values() if r["source"] == "heydesigner"}
    manifest = run_dir / "products/products-manifest.json"
    if manifest.is_file():
        editions.update(work_identity(r["issue_url"]) for r in site.load_json(manifest)["sources"] if r.get("issue_url"))
    chosen = {}
    for cid, candidate in candidates.items():
        if candidate["destination"] in ("personal", "featured"):
            primary = work_identity(candidate["output"]["url"])
            if primary not in editions:
                site.require(chosen.setdefault(primary, cid) == cid, "同一原文只能入选一次")
    # A newsletter may use the award page or the original site for the same work.
    for cid, candidate in candidates.items():
        site.require(all(owners.get(work_identity(url), cid) == cid for url in candidate["urls"]),
                     "通讯和设计 RSS 中的同一作品应合并")
    summary = {}
    for source in ("heydesigner", "awwwards"):
        feed = feeds.get(source, {})
        routes = {}
        for work in feed.get("candidates", []):
            ref = work["id"]
            if work.get("duplicate_of") == "previous_issue":
                routes[ref] = "previous_issue"
            else:
                cid = dispositions[ref]
                routes[ref] = candidates[cid]["destination"] if cid else "excluded"
        summary[source] = {"status": feed.get("status", "unknown"), "routes": routes,
                           "failures": len(feed.get("failures", []))}
    return paths, summary


def validate_editorial(run_dir: Path, issue: dict, ledger_path: Path | None = None,
                       *, force: bool = False, include_rss: bool = False) -> dict:
    run_dir = run_dir.resolve()
    run_path = _saved(run_dir / "run.json", run_dir, "run.json")
    run = site.obj(site.load_json(run_path), "run.json")
    if contract_version(run) is None and not force:
        return {"status": "legacy", "paths": []}
    site.require(run.get("date") == issue.get("date"), "候选账本运行日期与简报不一致")
    extra_paths = output_contract.validate(issue, run, run_dir)
    ledger_path = _saved(ledger_path or run_dir / "editorial.json", run_dir, "editorial.json")
    ledger = site.obj(site.load_json(ledger_path), "editorial.json")
    site.require(type(ledger.get("schema_version")) is int and ledger["schema_version"] == 1,
                 "editorial.json schema_version 必须为 1")
    site.require(ledger.get("run_id") == run.get("id"), "editorial.json 不属于本运行")
    bodies, manifest_path = source_inventory(run_dir)
    source_records = {row["source"]: row for row in site.load_json(manifest_path)["sources"]}
    metadata_paths = []
    commercial = {}
    candidates = {}
    outputs = {}
    related_outputs = {}
    output_candidates = {}
    five_sources = run.get("interest_selection_version") == 1
    rss_coverage = {}
    design_outputs = {_key(work, "交互灵感") for work in issue.get("design_inspiration", [])} if five_sources else set()
    for candidate in site.array(ledger.get("candidates"), "editorial.candidates"):
        candidate = site.obj(candidate, "candidate")
        cid = site.string(candidate.get("id"), "candidate.id")
        site.require(cid not in candidates, "候选 id 重复：" + cid)
        candidates[cid] = candidate
        urls = site.array(candidate.get("urls"), "candidate.urls")
        site.require(bool(urls), "候选必须保留实际来源链接")
        for url in urls:
            site.source_url(url, "candidate.urls[]")
        for field in ("fact", "content_type", "product_value", "evidence_boundary"):
            site.string(candidate.get(field), "candidate." + field)
        destination = candidate.get("destination")
        site.require(destination in DESTINATIONS or (five_sources and destination == "design_inspiration"), "候选必须有唯一栏目去向")
        if destination == "featured":
            site.string(candidate.get("comparison"), "重点 candidate.comparison")
        output_record = site.obj(candidate.get("output"), "candidate.output")
        output = _key(output_record, "candidate.output")
        if destination == "design_inspiration":
            site.require(output in design_outputs, "设计去向须对应已选灵感作品")
        site.require(output_record["url"] in urls, "candidate.output.url 必须属于 candidate.urls")
        site.require(output not in outputs, "多个候选对应重复 output")
        outputs[output] = destination
        output_candidates[output] = candidate
        if "related_output" in candidate:
            site.require(destination == "featured", "只有顶部候选可有独立个人关联引用")
            related = site.obj(candidate["related_output"], "candidate.related_output")
            key = _key(related, "candidate.related_output")
            site.require(related["url"] in urls and key not in related_outputs, "个人关联引用来源错误或重复")
            related_outputs[key] = cid

    source_ids = set()
    referenced = set()
    duplicate_refs = set()
    source_links = {}
    candidate_sources = {cid: set() for cid in candidates}
    nonempty_total = 0
    for source in site.array(ledger.get("sources"), "editorial.sources"):
        source = site.obj(source, "editorial.source")
        source_id = site.string(source.get("id"), "editorial.source.id")
        site.require(source_id not in source_ids, "账本来源 id 重复")
        source_ids.add(source_id)
        site.require(source_id in bodies, "账本引用了未保存的正文来源：" + source_id)
        site.require(source.get("body_path") == f"products/{source_id}/body.txt",
                     "body_path 必须指向本次 products/<id>/body.txt")
        source_url = site.source_url(source.get("source_url"), "source.source_url")
        known_urls = []
        named_links = {}
        source_links[source_id] = _saved_links(source_records[source_id])
        if source_records[source_id].get("issue_url") is not None:
            known_urls.append(site.source_url(source_records[source_id]["issue_url"], "manifest.issue_url"))
        extracted_path = run_dir / "products" / source_id / "extracted.json"
        if extracted_path.exists():
            extracted_path = _saved(extracted_path, run_dir, "extracted.json")
            extracted = site.obj(site.load_json(extracted_path), "extracted.json")
            if extracted.get("issue_url") is not None:
                known_urls.append(site.source_url(extracted["issue_url"], "extracted.issue_url"))
            source_links[source_id].update(_saved_links(extracted))
            named_links = _named_link_targets(extracted)
            commercial[source_id] = extracted.get("commercial_disclosures", [])
            if run.get("output_contract_version") == 1:
                site.require("commercial_disclosures" in extracted, "extracted 缺少商业披露检查结果")
                site.array(extracted["commercial_disclosures"], "commercial_disclosures")
                for disclosure in extracted["commercial_disclosures"]:
                    disclosure = site.obj(disclosure, "商业披露")
                    site.string(disclosure.get("title"), "商业披露.title")
                    site.string(disclosure.get("text_excerpt"), "商业披露.text_excerpt")
                    site.require(disclosure.get("kind") in {"sponsored", "promotion", "review_required"}, "商业披露.kind 无效")
                    site.require(site.source_url(disclosure.get("url"), "商业披露.url") in source_links[source_id], "商业披露链接不在保存来源内")
                    for signal in site.array(disclosure.get("signals"), "商业披露.signals"):
                        site.string(signal, "商业披露.signal")
                    for line in site.array(disclosure.get("body_lines"), "商业披露.body_lines"):
                        site.require(type(line) is int and line > 0, "商业披露.body_lines 必须为正整数数组")
                raw_html = _saved(run_dir / "products" / source_id / "issue.html", run_dir, "来源原始HTML")
                site.require(extracted.get("raw_html_sha256") == site.sha256(raw_html.read_bytes()), "商业披露未绑定原始HTML哈希")
                metadata_paths.append(raw_html)
            metadata_paths.append(extracted_path)
        site.require(bool(known_urls), "已保存来源缺少可核对的期次 issue_url：" + source_id)
        site.require(source_url in known_urls, "source_url 与已保存期次 URL 不一致：" + source_id)
        body = bodies[source_id].read_bytes()
        site.require(source.get("body_sha256") == site.sha256(body), "来源 body SHA-256 不一致：" + source_id)
        try:
            lines = body.decode("utf-8").splitlines()
        except UnicodeDecodeError as exc:
            raise site.ValidationError("来源 body 不是 UTF-8") from exc
        required = {n for n, line in enumerate(lines, 1) if line.strip()}
        covered = set()
        intervals = []
        for row in site.array(source.get("ranges"), "source.ranges"):
            row = site.obj(row, "source.range")
            start, end = row.get("start_line"), row.get("end_line")
            site.require(type(start) is int and type(end) is int and 1 <= start <= end <= len(lines),
                         "来源行范围必须是有效的 1 起始闭区间")
            intervals.append((start, end))
            covered.update(range(start, end + 1))
            site.require(("candidate_id" in row) != ("exclusion" in row),
                         "每个范围必须且只能指向候选或明确排除")
            if "candidate_id" in row:
                cid = site.string(row["candidate_id"], "range.candidate_id")
                site.require(cid in candidates, "范围引用了不存在的候选：" + cid)
                referenced.add(cid)
                candidate_sources[cid].add(source_id)
                site.string(row.get("section"), "range.section")
                site.require("original_title" in row, "候选 occurrence 必须记录 original_title 或 null")
                title = row["original_title"]
                if title is None:
                    quote = site.string(row.get("opening_text"), "无独立标题的 range.opening_text")
                else:
                    quote = site.string(title, "range.original_title")
                saved_text = _text("\n".join(lines[start - 1:end]))
                present = saved_text.startswith(_text(quote)) if title is None else _text(quote) in saved_text
                site.require(present, f"原标题/真实开头不在对应来源范围内：{source_id} {start}-{end} {cid}；只引用本范围内标题，续段可original_title:null并填写真实opening_text")
                if run.get("presentation_contract_version") == 2:
                    # Headings retain their full literal name, including colons.
                    # Only a title-less tool-list opening uses "Name: description".
                    named = (_text(re.sub(r"^[^\w]+", "", quote)).strip().casefold()
                             if title is not None else _opening_name(quote))
                    targets = named_links.get(named, set())
                    if len(targets) == 1:
                        kept = {_link_identity(url) for url in candidates[cid]["urls"]}
                        site.require(targets <= kept, f"同名原始直达链接未保留：{source_id} {cid} {named}；不可用期次或其他文章替代")
                for disclosure in commercial.get(source_id, []):
                    if set(disclosure.get("body_lines", [])) & set(range(start, end+1)):
                        site.require(disclosure.get("kind") not in {"sponsored", "promotion"},
                                     "商业披露条目应单列排除，不能计入编辑候选：" + str(disclosure.get("title")))
                        if disclosure.get("kind") == "review_required":
                            review = site.obj(candidates[cid].get("commercial_review"), "candidate.commercial_review")
                            site.require(review.get("decision") == "editorial", "星号等披露需明确复核分类")
                            site.string(review.get("reason"), "commercial_review.reason")
            else:
                exclusion = site.obj(row["exclusion"], "range.exclusion")
                site.require(exclusion.get("kind") in EXCLUSIONS, "排除类型无效")
                site.string(exclusion.get("reason"), "exclusion.reason")
                if exclusion["kind"] == "layout_context":
                    site.require(not layout_context_has_cta("\n".join(lines[start-1:end])),
                                 f"layout_context不能包含报名/订阅等实质CTA：{source_id} {start}-{end}；按证据分类为自推、广告或导航")
                for disclosure in commercial.get(source_id, []):
                    if disclosure.get("kind") in {"sponsored", "promotion"} and set(disclosure.get("body_lines", [])) & set(range(start, end+1)):
                        site.require(exclusion["kind"] in {"advertisement", "self_promotion", "other"}, "商业披露不能伪记为导航/布局/重复")
                if exclusion["kind"] == "duplicate":
                    cid = site.string(exclusion.get("duplicate_of"), "exclusion.duplicate_of")
                    site.require(cid in candidates, "重复位置必须指向已保留候选")
                    duplicate_refs.add(cid)
                    candidate_sources[cid].add(source_id)
        previous_end = 0
        for start, end in sorted(intervals):
            site.require(start > previous_end, "来源行范围重复/重叠覆盖：" + source_id)
            previous_end = end
        missing = required - covered
        site.require(not missing, "来源非空行未覆盖：" + source_id + " " + str(sorted(missing)))
        nonempty_total += len(required)
    site.require(source_ids == set(bodies), "账本缺少已获取正文来源")
    if five_sources:
        site.require(source_ids <= {"rundown", "tldr", "superhuman"}, "兴趣选材的通讯来源无效")
        exclusions = site.array(ledger.get("rss_exclusions", []), "editorial.rss_exclusions")
        paths, rss_coverage = design_rss_evidence(run_dir, issue, candidates, referenced, candidate_sources, source_links, exclusions)
        metadata_paths.extend(paths)
    site.require(referenced == set(candidates), "候选缺少真实来源范围，或仅被重复排除引用")
    site.require(duplicate_refs <= referenced, "重复位置未指向实际候选正文")
    for cid, candidate in candidates.items():
        known = {_link_identity(url) for sid in candidate_sources[cid] for url in source_links[sid]}
        site.require(all(_link_identity(url) in known for url in candidate["urls"]),
                     "candidate.urls 含未在其关联来源保存的链接：" + cid)

    actual = {key: dest for key, dest in outputs.items() if dest == "design_inspiration"}
    related_seen = {}
    product = site.obj(issue.get("product"), "issue.product")
    feature_count = len(site.array(product.get("featured"), "issue.product.featured"))
    interest_count = feature_count + sum(not row.get("candidate_ref") for row in product["personal"]) if five_sources else feature_count
    if interest_count < (5 if five_sources else 4):
        site.string(ledger.get("selection_note"), "不足上限的兴趣选材须有 editorial.selection_note")
    for destination in DESTINATIONS:
        for item in site.array(product.get(destination), "issue.product." + destination):
            key = _key(site.obj(item, "product item"), "product item")
            if destination == "featured":
                site.obj(item.get("lead"), "新契约重点 lead")
            if destination == "personal" and item.get("candidate_ref"):
                site.require(key in related_outputs and item["candidate_ref"] == related_outputs[key],
                             "独立个人关联必须引用已存在顶部候选的 related_output")
                site.require(key not in related_seen, "个人关联引用重复")
                site.require(item.get("candidate_id", item["candidate_ref"]) == item["candidate_ref"], "个人引用候选身份不一致")
                related_seen[key] = item["candidate_ref"]
                continue
            if run.get("output_contract_version") == 1:
                site.require(key in output_candidates and item.get("candidate_id") == output_candidates[key]["id"],
                             "成品 candidate_id 与台账不一致")
                site.require(item.get("label") == output_candidates[key]["content_type"], "内容类型与台账不一致")
                for source in item.get("sources", []):
                    site.require(source["url"] in output_candidates[key]["urls"], "成品补充来源未在候选出处保留")
            site.require(key not in actual, "成品存在重复 output")
            actual[key] = destination
    site.require(actual == outputs, "候选去向/output 与成品四栏不一一对应")
    site.require(related_seen == related_outputs, "台账个人关联引用与独立栏目不一致")
    import personal_review
    personal_fit = personal_review.validate_review(run_dir, issue, ledger)
    return {"status": "covered", "contract_version": 1, "sources": len(bodies),
            "candidates": len(candidates), "related_references": len(related_seen), "nonempty_lines": nonempty_total,
            **({"design_rss": rss_coverage} if include_rss else {}),
            "personal_review": {k: v for k, v in personal_fit.items() if k != "paths"},
            "scope": "source-accounting-only; editorial quality remains editor review",
            "paths": list(dict.fromkeys([run_path, ledger_path, manifest_path, *bodies.values(), *metadata_paths, *extra_paths, *personal_fit["paths"]]))}


def _record_path(record: dict, root: Path, label: str) -> Path:
    record = site.obj(record, label)
    path = Path(site.string(record.get("path"), label + ".path"))
    path = _saved(path if path.is_absolute() else root / path, root, label)
    site.require(record.get("sha256") == site.sha256(path.read_bytes()), label + " 摘要不一致")
    return path


def validate_audit_editorial(issue: dict, audit: dict, audit_path: Path, root: Path) -> dict:
    """Enforce the run's contract even when an audit's editorial field is removed."""
    root = root.resolve()
    run_meta = site.obj(audit.get("run"), "audit.run")
    run_id = site.string(run_meta.get("id"), "audit.run.id")
    site.require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", run_id) is not None,
                 "audit.run.id 不是安全的运行标识")
    binding = audit.get("editorial")
    site.issue_date(issue.get("date"))
    owner_paths = [root / issue["date"] / run_id / "run.json"]
    # Retain older layouts while finding the actual owner of a relocated audit.
    anchors = [audit_path.resolve()]
    raw = audit.get("builders", {}).get("raw", {}).get("path")
    if isinstance(raw, str):
        anchors.append((Path(raw) if Path(raw).is_absolute() else root / raw).resolve())
    for anchor in anchors:
        for parent in anchor.parents:
            if parent == root or not parent.is_relative_to(root):
                break
            owner_paths.append(parent / "run.json")
    if binding is not None:
        binding = site.obj(binding, "audit.editorial")
        owner_paths.insert(0, _record_path(binding.get("run"), root, "editorial.run"))
    owners = []
    for candidate in owner_paths:
        resolved = candidate.resolve()
        site.require(resolved.is_relative_to(root), "运行身份文件不能越过 data/runs")
        if resolved.is_file():
            owners.append(resolved)
    owner = owners[0] if owners else None
    marked = contract_version(run_meta)
    for path in dict.fromkeys(owners):
        metadata = site.obj(site.load_json(path), "owner run.json")
        if contract_version(metadata) is not None:
            site.require(metadata.get("id") == run_meta.get("id") and metadata.get("started_at") == run_meta.get("started_at"),
                         "审计与来源运行身份不一致")
            site.require(owner is None or owner == path, "审计混用了不同运行的编辑证据")
            owner, marked = path, 1
    if marked is None and binding is None:
        return {"status": "legacy", "paths": []}
    site.require(owner is not None and contract_version(site.load_json(owner)) == 1,
                 "编辑契约缺少已标记的真实 run.json")
    site.require(binding is not None and binding.get("contract_version") == 1,
                 "新运行审计缺少 editorial 覆盖绑定")
    site.require(_record_path(binding.get("run"), root, "editorial.run") == owner,
                 "editorial 运行绑定不一致")
    ledger = _record_path(binding.get("ledger"), root, "editorial.ledger")
    result = validate_editorial(owner.parent, issue, ledger)
    expected = set(result["paths"][2:])
    saved = [_record_path(row, root, "editorial.source")
             for row in site.array(binding.get("sources"), "editorial.sources")]
    site.require(len(saved) == len(set(saved)) and set(saved) == expected,
                 "editorial 来源绑定不完整或重复")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--issue", type=Path, required=True)
    parser.add_argument("--editorial", type=Path)
    parser.add_argument("--force", action="store_true", help="显式检查未标记旧运行；只读，不补写历史")
    args = parser.parse_args(argv)
    try:
        result = validate_editorial(args.run_dir, site.load_json(args.issue), args.editorial, force=args.force, include_rss=True)
        print(json.dumps({k: v for k, v in result.items() if k != "paths"}, ensure_ascii=False, indent=2))
        return 0
    except (site.ValidationError, OSError, KeyError, TypeError, ValueError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
