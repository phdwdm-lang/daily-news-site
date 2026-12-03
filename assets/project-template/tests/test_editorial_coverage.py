"""Editorial provenance checks use only isolated, saved fixture bytes."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import daily_site as site
import editorial_coverage as coverage


class EditorialCoverageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.run = self.root / "data/runs/2026-10-23/coverage-fixture"
        self.run.mkdir(parents=True)
        self.metadata = {
            "schema_version": 1, "id": "coverage-fixture", "date": "2026-10-23",
            "started_at": "2026-10-23T01:00:00Z", "editorial_contract_version": 1,
        }
        self.write_json(self.run / "run.json", self.metadata)
        self.body = self.run / "products/rundown/body.txt"
        self.body.parent.mkdir(parents=True)
        self.body.write_text(
            "NEWS\nAlpha launched\nIt creates editable project files.\n\n"
            "Beta launch\nIt runs tasks in Slack.\n\nSPONSORED\nBuy Example.\n\nUnsubscribe\n",
            encoding="utf-8",
        )
        self.source_url = "https://newsletter.example/rundown/2026-10-22"
        self.manifest = {"state": "fetched_all_sources", "sources": [
            {"source": "rundown", "state": "fetched", "issue_url": self.source_url,
             "body_characters": len(self.body.read_text())},
        ]}
        self.manifest_path = self.run / "products/products-manifest.json"
        self.write_json(self.manifest_path, self.manifest)
        self.extracted_path = self.body.parent / "extracted.json"
        self.extracted = {"issue_url": self.source_url, "links": [
            {"url": "https://example.org/alpha"}, {"url": "https://example.org/beta"},
        ]}
        self.write_json(self.extracted_path, self.extracted)
        self.issue = {
            "schema_version": 1, "date": "2026-10-23",
            "product": {"featured": [], "personal": [],
                "quick": [self.output("Alpha", "https://example.org/alpha")],
                "unselected": [self.output("Beta", "https://example.org/beta")]},
            "builders": [], "podcast": None,
        }
        self.ledger = {
            "schema_version": 1, "run_id": "coverage-fixture",
            "selection_note": "本期保留两条简讯；现有证据不足以支持展开为重点，不为数量凑选。",
            "sources": [{"id": "rundown", "body_path": "products/rundown/body.txt", "source_url": self.source_url,
                "body_sha256": site.sha256(self.body.read_bytes()), "ranges": [
                    self.exclusion(1, 1, "layout_context", "栏目名称，不是独立资讯。"),
                    self.occurrence(2, 3, "alpha", "Alpha launched"),
                    self.occurrence(5, 6, "beta", "Beta launch"),
                    self.exclusion(8, 9, "advertisement", "原文标注 SPONSORED。"),
                    self.exclusion(11, 11, "navigation", "退订入口。"),
                ]}],
            "candidates": [
                self.candidate("alpha", "Alpha", "https://example.org/alpha", "quick"),
                self.candidate("beta", "Beta", "https://example.org/beta", "unselected"),
            ],
        }
        self.ledger_path = self.run / "editorial.json"

    def test_two_design_feeds_share_candidates_and_reserve_selected_works(self):
        self.metadata["interest_selection_version"] = 1
        self.write_json(self.run / "run.json", self.metadata)
        url = "https://design.example/work/"
        refs = []
        feeds = {}
        for source in ("awwwards", "heydesigner"):
            ref = source + ":work"
            refs.append(ref)
            original = f"design/rss/{source}/work-original.json"
            self.write_json(self.run / original, {"url": url})
            feeds[source] = {"candidates": [{"source": source, "id": ref, "url": url,
                "source_url": f"https://{source}.example/issue", "original_check": original}]}
        self.write_json(self.run / "design/manifest.json", {"sources": feeds})
        candidate = self.candidate("work", "作品", url, "featured")
        candidate.update(rss_refs=refs, comparison="有独立的阅读价值")
        self.ledger["candidates"].append(candidate)
        self.issue["product"]["featured"] = [dict(candidate["output"], lead={})]
        self.assertEqual(self.validate()["candidates"], 3)
        self.issue["design_inspiration"] = [dict(candidate["output"], url=url.rstrip("/") + "?utm_source=news#project")]
        with self.assertRaisesRegex(site.ValidationError, "不能再入兴趣"):
            self.validate()
        candidate["destination"] = "design_inspiration"
        self.issue["product"]["featured"] = []
        self.issue["design_inspiration"][0]["url"] = url
        self.assertEqual(self.validate()["candidates"], 3)
        # A successful selection from one feed must not hide a missing occurrence from the other.
        candidate["rss_refs"] = refs[:1]
        with self.assertRaisesRegex(site.ValidationError, "漏记去向.*heydesigner"):
            self.validate()
        candidate["rss_refs"] = refs
        self.ledger["rss_exclusions"] = [{"ref": refs[0], "kind": "navigation", "reason": "重复的页首导航"}]
        with self.assertRaisesRegex(site.ValidationError, "排除项未知、重复或已入选"):
            self.validate()
        self.ledger["rss_exclusions"] = []
        feeds["heydesigner"].update(status="partial", failures=[{"id": "unreadable"}])
        self.write_json(self.run / "design/manifest.json", {"sources": feeds})
        result = self.validate(include_rss=True)["design_rss"]["heydesigner"]
        self.assertEqual(result, {"status": "partial", "failures": 1, "routes": {refs[1]: "design_inspiration"}})
        candidate["rss_refs"] = ["awwwards:missing"]
        with self.assertRaisesRegex(site.ValidationError, "RSS 引用缺失"):
            self.validate()

    def tearDown(self):
        self.temp.cleanup()

    def test_literal_tool_name_cannot_point_to_a_different_saved_link(self):
        self.metadata['presentation_contract_version']=2
        self.write_json(self.run/'run.json',self.metadata)
        self.body.write_text(self.body.read_text().replace('Alpha launched','🛠 Alpha: creates project files'))
        source=self.ledger['sources'][0]
        source['body_sha256']=site.sha256(self.body.read_bytes())
        source['ranges'][1]=self.occurrence(2,3,'alpha',None,opening='🛠 Alpha: creates project files')
        self.extracted['links'][0]['text']='Alpha'
        self.write_json(self.extracted_path,self.extracted)
        row=self.ledger['candidates'][0]
        row['urls']=[self.source_url]
        row['output']['url']=self.source_url
        self.issue['product']['quick'][0]['url']=self.source_url
        self.write_json(self.ledger_path,self.ledger)
        with self.assertRaisesRegex(site.ValidationError,'同名原始直达链接未保留'):
            coverage.validate_editorial(self.run,self.issue)
        row['urls']=['https://example.org/alpha']
        row['output']['url']='https://example.org/alpha'
        self.issue['product']['quick'][0]['url']='https://example.org/alpha'
        self.write_json(self.ledger_path,self.ledger)
        coverage.validate_editorial(self.run,self.issue)

    def test_colon_title_keeps_literal_anchor_and_ignores_unrelated_prefix(self):
        self.metadata['presentation_contract_version'] = 2
        self.write_json(self.run / 'run.json', self.metadata)
        title = 'Report: Alpha launched'
        self.body.write_text(self.body.read_text().replace('Alpha launched', title))
        source = self.ledger['sources'][0]
        source['body_sha256'] = site.sha256(self.body.read_bytes())
        source['ranges'][1]['original_title'] = title
        self.extracted['links'][0]['text'] = title
        self.extracted['links'][1]['text'] = 'Report'
        self.write_json(self.extracted_path, self.extracted)
        self.validate()
        # The exact full-title destination is still required; a saved but
        # unrelated prefix link cannot stand in for it.
        candidate = self.ledger['candidates'][0]
        candidate['urls'] = ['https://example.org/beta']
        candidate['output']['url'] = 'https://example.org/beta'
        self.issue['product']['quick'][0]['url'] = 'https://example.org/beta'
        with self.assertRaisesRegex(site.ValidationError, '同名原始直达链接未保留'):
            self.validate()

    def test_ambiguous_anchor_names_are_not_inferred_as_unique_destinations(self):
        links={'links':[{'text':'Tool','url':'https://example.org/one'},{'text':'Tool','url':'https://example.org/two'}]}
        self.assertEqual(len(coverage._named_link_targets(links)['tool']),2)

    def test_split_article_continuation_uses_its_own_opening_not_a_remote_heading(self):
        source=self.ledger['sources'][0]
        source['ranges'][1:2]=[self.occurrence(2,2,'alpha','Alpha launched'),self.occurrence(3,3,'alpha','Alpha launched')]
        self.write_json(self.ledger_path,self.ledger)
        with self.assertRaisesRegex(site.ValidationError,'rundown 3-3 alpha'):
            coverage.validate_editorial(self.run,self.issue)
        source['ranges'][2]=self.occurrence(3,3,'alpha',None,opening='It creates editable project files.')
        self.write_json(self.ledger_path,self.ledger)
        coverage.validate_editorial(self.run,self.issue)

    def test_registration_cta_is_not_layout_even_when_grouped_with_a_signoff(self):
        self.body.write_text(self.body.read_text()+'RSVP to next workshop on Friday\n')
        source=self.ledger['sources'][0];source['body_sha256']=site.sha256(self.body.read_bytes())
        source['ranges'].append(self.exclusion(12,12,'layout_context','署名和结束语。'))
        self.write_json(self.ledger_path,self.ledger)
        with self.assertRaisesRegex(site.ValidationError,'layout_context不能包含'):
            coverage.validate_editorial(self.run,self.issue)
        source['ranges'][-1]['exclusion']={'kind':'self_promotion','reason':'本刊自办活动报名CTA。'}
        self.write_json(self.ledger_path,self.ledger)
        coverage.validate_editorial(self.run,self.issue)

    def test_split_article_continuation_uses_its_own_opening_not_a_remote_heading(self):
        source=self.ledger['sources'][0]
        source['ranges'][1:2]=[self.occurrence(2,2,'alpha','Alpha launched'),self.occurrence(3,3,'alpha','Alpha launched')]
        self.write_json(self.ledger_path,self.ledger)
        with self.assertRaisesRegex(site.ValidationError,'rundown 3-3 alpha'):
            coverage.validate_editorial(self.run,self.issue)
        source['ranges'][2]=self.occurrence(3,3,'alpha',None,opening='It creates editable project files.')
        self.write_json(self.ledger_path,self.ledger)
        coverage.validate_editorial(self.run,self.issue)

    def test_registration_cta_is_not_layout_even_when_grouped_with_a_signoff(self):
        self.body.write_text(self.body.read_text()+'RSVP to next workshop on Friday\n')
        source=self.ledger['sources'][0];source['body_sha256']=site.sha256(self.body.read_bytes())
        source['ranges'].append(self.exclusion(12,12,'layout_context','署名和结束语。'))
        self.write_json(self.ledger_path,self.ledger)
        with self.assertRaisesRegex(site.ValidationError,'layout_context不能包含'):
            coverage.validate_editorial(self.run,self.issue)
        source['ranges'][-1]['exclusion']={'kind':'self_promotion','reason':'本刊自办活动报名CTA。'}
        self.write_json(self.ledger_path,self.ledger)
        coverage.validate_editorial(self.run,self.issue)

    @staticmethod
    def write_json(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(site.canonical(value))

    @staticmethod
    def output(title, url):
        return {"title": title, "url": url, "label": "产品动态", "core": "已保存的来源事实。"}

    @staticmethod
    def candidate(candidate_id, title, url, destination):
        return {"id": candidate_id, "urls": [url], "fact": "已保存的功能发布。",
            "content_type": "product_update", "product_value": "可能缩短相关用户任务的操作步骤。",
            "evidence_boundary": "来源自述，未独立实测。", "destination": destination,
            "output": {"title": title, "url": url}}

    @staticmethod
    def occurrence(start, end, candidate_id, title, *, opening=None):
        value = {"start_line": start, "end_line": end, "candidate_id": candidate_id,
                 "section": "NEWS", "original_title": title}
        if opening is not None:
            value["opening_text"] = opening
        return value

    @staticmethod
    def exclusion(start, end, kind, reason):
        return {"start_line": start, "end_line": end, "exclusion": {"kind": kind, "reason": reason}}

    def validate(self, *, force=False, include_rss=False):
        self.write_json(self.ledger_path, self.ledger)
        return coverage.validate_editorial(self.run, self.issue, force=force, include_rss=include_rss)

    def feature_alpha(self):
        self.issue["product"]["featured"] = self.issue["product"]["quick"]
        self.issue["product"]["quick"] = []
        featured = self.issue["product"]["featured"][0]
        featured.update(
            display={"points": [["", "保存的产品事实。"]], "judgment": "有明确可用功能。"},
            image=None,
            lead={"what": "创建可编辑项目文件的工具。", "interest": "可了解生成结果怎样继续编辑。",
                  "estimated_minutes": {"min": 3, "max": 8, "scope": "初步了解，不含安装、实测或深研"},
                  "status": "not_deeply_researched", "limitations": []},
        )
        self.ledger["candidates"][0]["destination"] = "featured"
        return featured

    def test_complete_saved_provenance_passes_without_mutating_inputs(self):
        self.write_json(self.ledger_path, self.ledger)
        before = {path: path.read_bytes() for path in self.run.rglob("*") if path.is_file()}
        result = coverage.validate_editorial(self.run, self.issue)
        self.assertNotEqual(result["status"], "legacy")
        self.assertIn(self.body.resolve(), [Path(path).resolve() for path in result["paths"]])
        self.assertIn(self.ledger_path.resolve(), [Path(path).resolve() for path in result["paths"]])
        self.assertEqual(before, {path: path.read_bytes() for path in self.run.rglob("*") if path.is_file()})

    def test_missing_nonblank_line_is_rejected(self):
        self.ledger["sources"][0]["ranges"].pop()
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_overlapping_ranges_are_rejected_even_for_same_candidate(self):
        self.ledger["sources"][0]["ranges"].insert(2, self.occurrence(2, 3, "alpha", "Alpha launched"))
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_removed_candidate_still_referenced_by_source_is_rejected(self):
        self.ledger["candidates"].pop(0)
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_two_candidates_cannot_claim_the_same_output(self):
        self.ledger["candidates"][1]["output"] = copy.deepcopy(self.ledger["candidates"][0]["output"])
        self.ledger["candidates"][1]["urls"].append(self.ledger["candidates"][0]["output"]["url"])
        self.ledger["candidates"][1]["destination"] = "quick"
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_output_and_issue_cannot_share_url_absent_from_candidate_sources(self):
        false_url = "https://example.org/invented-product"
        self.ledger["candidates"][0]["output"]["url"] = false_url
        self.issue["product"]["quick"][0]["url"] = false_url
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_candidate_output_url_membership_is_exact(self):
        self.ledger["candidates"][0]["output"]["url"] += "/"
        self.issue["product"]["quick"][0]["url"] += "/"
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_invented_url_is_rejected_even_when_candidate_and_issue_all_agree(self):
        false_url = "https://example.org/entirely-invented"
        candidate = self.ledger["candidates"][0]
        candidate["urls"] = [false_url]
        candidate["output"]["url"] = false_url
        self.issue["product"]["quick"][0]["url"] = false_url
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_duplicate_output_across_issue_columns_is_rejected(self):
        self.issue["product"]["unselected"].append(copy.deepcopy(self.issue["product"]["quick"][0]))
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_wrong_source_hash_is_rejected(self):
        self.ledger["sources"][0]["body_sha256"] = "0" * 64
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_source_url_is_required_and_must_match_saved_issue_url(self):
        source = self.ledger["sources"][0]
        for url in (None, "https://newsletter.example/invented-issue"):
            with self.subTest(url=url):
                if url is None:
                    source.pop("source_url", None)
                else:
                    source["source_url"] = url
                with self.assertRaises(site.ValidationError):
                    self.validate()

    def test_saved_extracted_issue_url_can_supply_missing_manifest_url(self):
        self.manifest["sources"][0].pop("issue_url")
        self.write_json(self.manifest_path, self.manifest)
        result = self.validate()
        self.assertNotEqual(result["status"], "legacy")
        self.assertIn(self.extracted_path.resolve(), [Path(path).resolve() for path in result["paths"]])

    def test_saved_href_links_are_valid_candidate_sources(self):
        self.extracted["links"][0] = {"href": "https://example.org/alpha"}
        self.write_json(self.extracted_path, self.extracted)
        self.assertNotEqual(self.validate()["status"], "legacy")

    def test_saved_link_marketing_parameters_may_be_removed(self):
        self.extracted["links"][0]["url"] = "https://example.org/alpha?utm_source=newsletter&utm_medium=email"
        self.write_json(self.extracted_path, self.extracted)
        self.assertNotEqual(self.validate()["status"], "legacy")

    def test_saved_link_nonmarketing_query_cannot_change(self):
        self.extracted["links"][0]["url"] = "https://example.org/alpha?item=1&utm_source=newsletter"
        self.write_json(self.extracted_path, self.extracted)
        changed_url = "https://example.org/alpha?item=2"
        candidate = self.ledger["candidates"][0]
        candidate["urls"] = [changed_url]
        candidate["output"]["url"] = changed_url
        self.issue["product"]["quick"][0]["url"] = changed_url
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_source_url_without_any_saved_issue_url_is_rejected(self):
        self.manifest["sources"][0].pop("issue_url")
        self.write_json(self.manifest_path, self.manifest)
        self.extracted.pop("issue_url")
        self.write_json(self.extracted_path, self.extracted)
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_nonempty_markdown_alone_cannot_satisfy_new_contract(self):
        (self.run / "editorial.md").write_text("我已读完全部来源。", encoding="utf-8")
        with self.assertRaises(site.ValidationError):
            coverage.validate_editorial(self.run, self.issue)

    def test_no_independent_title_accepts_real_opening(self):
        self.ledger["sources"][0]["ranges"][1].update(original_title=None, opening_text="Alpha launched")
        self.assertNotEqual(self.validate()["status"], "legacy")

    def test_no_independent_title_rejects_invented_or_missing_opening(self):
        occurrence = self.ledger["sources"][0]["ranges"][1]
        occurrence["original_title"] = None
        for opening in (None, "", "A headline that is absent from the source"):
            with self.subTest(opening=opening):
                if opening is None:
                    occurrence.pop("opening_text", None)
                else:
                    occurrence["opening_text"] = opening
                with self.assertRaises(site.ValidationError):
                    self.validate()

    def test_original_title_must_be_present_in_its_own_occurrence(self):
        self.ledger["sources"][0]["ranges"][1]["original_title"] = "Beta launch"
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_legacy_run_is_unchanged_without_force_but_can_be_explicitly_checked(self):
        self.metadata.pop("editorial_contract_version")
        self.write_json(self.run / "run.json", self.metadata)
        before = (self.run / "run.json").read_bytes()
        self.assertEqual(coverage.validate_editorial(self.run, self.issue)["status"], "legacy")
        self.assertEqual((self.run / "run.json").read_bytes(), before)
        self.assertNotEqual(self.validate(force=True)["status"], "legacy")
        self.ledger["sources"][0]["ranges"].pop()
        with self.assertRaises(site.ValidationError):
            self.validate(force=True)
        self.assertEqual((self.run / "run.json").read_bytes(), before)

    def add_second_source(self, *, include_ledger):
        path = self.run / "products/tldr/body.txt"
        path.parent.mkdir(parents=True)
        path.write_text("HEADLINES\nAlpha now available\nEditable files can be created.\n", encoding="utf-8")
        source_url = "https://newsletter.example/tldr/2026-10-22"
        self.manifest["sources"].append({"source": "tldr", "state": "fetched", "issue_url": source_url,
                                         "body_characters": len(path.read_text())})
        self.write_json(self.manifest_path, self.manifest)
        self.write_json(path.parent / "extracted.json", {"issue_url": source_url,
                                                       "links": [{"url": "https://example.org/alpha"}]})
        if include_ledger:
            self.ledger["sources"].append({"id": "tldr", "body_path": "products/tldr/body.txt", "source_url": source_url,
                "body_sha256": site.sha256(path.read_bytes()), "ranges": [
                    self.exclusion(1, 1, "layout_context", "原文栏目名。"),
                    {**self.occurrence(2, 3, "alpha", "Alpha now available"), "section": "HEADLINES"},
                ]})

    def test_new_source_body_cannot_be_omitted_from_ledger(self):
        self.add_second_source(include_ledger=False)
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_cross_source_dedup_preserves_different_original_titles(self):
        self.add_second_source(include_ledger=True)
        self.assertNotEqual(self.validate()["status"], "legacy")
        self.assertEqual(len(self.ledger["candidates"]), 2)
        self.assertNotEqual(self.ledger["sources"][0]["ranges"][1]["original_title"],
                            self.ledger["sources"][1]["ranges"][1]["original_title"])

    def test_url_saved_only_in_an_unrelated_source_is_rejected(self):
        self.add_second_source(include_ledger=True)
        source_only_url = "https://example.org/tldr-only-beta"
        extracted_path = self.run / "products/tldr/extracted.json"
        extracted = site.load_json(extracted_path)
        extracted["links"].append({"url": source_only_url})
        self.write_json(extracted_path, extracted)
        # Beta has a rundown occurrence only; the tldr occurrence belongs to Alpha.
        candidate = self.ledger["candidates"][1]
        candidate["urls"] = [source_only_url]
        candidate["output"]["url"] = source_only_url
        self.issue["product"]["unselected"][0]["url"] = source_only_url
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_exclusion_requires_a_reason(self):
        self.ledger["sources"][0]["ranges"][3]["exclusion"]["reason"] = "  "
        with self.assertRaises(site.ValidationError):
            self.validate()

    def test_duplicate_exclusion_requires_existing_candidate(self):
        excluded = self.ledger["sources"][0]["ranges"][3]["exclusion"]
        excluded.update(kind="duplicate", reason="重复摘要位置。")
        with self.assertRaises(site.ValidationError):
            self.validate()
        excluded["duplicate_of"] = "missing-candidate"
        with self.assertRaises(site.ValidationError):
            self.validate()
        excluded["duplicate_of"] = "alpha"
        self.assertNotEqual(self.validate()["status"], "legacy")

    def test_featured_requires_short_comparison_or_explicit_insufficiency(self):
        self.feature_alpha()
        with self.assertRaises(site.ValidationError):
            self.validate()
        self.ledger["candidates"][0]["comparison"] = "与另一候选相比，来源展示了可编辑文件；仍未实测。"
        self.assertNotEqual(self.validate()["status"], "legacy")

    def test_new_contract_featured_requires_lead(self):
        featured = self.feature_alpha()
        self.ledger["candidates"][0]["comparison"] = "有明确文件编辑功能，另一候选的证据较少。"
        featured.pop("lead")
        with self.assertRaisesRegex(site.ValidationError, "lead"):
            self.validate()

    def test_fewer_than_four_featured_requires_selection_note(self):
        self.feature_alpha()
        self.ledger["candidates"][0]["comparison"] = "只展开有具体功能证据的这一条，不强求四条。"
        for note in (None, "", "  "):
            with self.subTest(note=note):
                if note is None:
                    self.ledger.pop("selection_note", None)
                else:
                    self.ledger["selection_note"] = note
                with self.assertRaisesRegex(site.ValidationError, "selection_note"):
                    self.validate()

    def test_zero_featured_is_allowed_with_selection_note(self):
        self.assertEqual(self.issue["product"]["featured"], [])
        self.assertNotEqual(self.validate()["status"], "legacy")


if __name__ == "__main__":
    unittest.main()
