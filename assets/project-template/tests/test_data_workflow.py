"""Data delivery gates use isolated saved evidence; no browser or HTML build."""
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import context_profile as context
import daily_site as site
import prepare_audit as audit_helper
import prepare_data_update as data
import run_audit as gate
import workflow as flow


class DataWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name).resolve()
        self.runs = self.project / "data/runs"
        self.resources = self.project / "resources"
        self.write(self.project / ".daily-news/config.json", context.default_config())
        day = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        self.day, self.next_day = day.isoformat(), (day + timedelta(days=1)).isoformat()
        result = flow.init_run(runs_root=self.runs, date=self.day, run_id="data-fixture", delivery="data")
        self.run = Path(result["run_dir"])
        self.state = flow.load(self.run)
        # These fixtures exercise the pre-personal-review data/audit protocol.
        # New explicit-review behavior is covered in test_personal_review.py.
        self.state['run'].pop('personal_review_contract_version', None)
        self.state['run'].pop('interest_selection_version', None)
        self.state['run'].pop('feed_content_version', None)
        self.write(self.run/'run.json', self.state['run'])
        self.write(self.run/'workflow.json', self.state)
        self.image = self.resources / "assets/product.svg"
        self.image.parent.mkdir(parents=True)
        self.image.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="2" height="1"/>')
        self.avatar = self.resources / "assets/avatar.svg"
        self.avatar.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>')
        self.url = "https://example.org/product"
        self.post = "https://x.com/fixture/status/1"
        self.issue = {"schema_version": 1, "date": self.day, "product": {
            "featured": [{"title": "隔离素材示例", "label": "发布", "url": self.url, "core": "有保存来源的事实。",
                "display": {"compact_title": "隔离素材", "points": [["", "具体内容"]], "judgment": "用于真实数据门禁的隔离测试。"},
                "lead": {"what": "隔离来源中的产品", "interest": "用于检查已保存内容的对应关系",
                    "estimated_minutes": {"min": 3, "max": 8, "scope": "初步了解，不含安装、实测或深研", "basis": "阅读隔离示例的两句功能说明，不涉及配置或实测。"},
                    "status": "not_deeply_researched", "limitations": []},
                "image": {"path": "assets/product.svg", "width": 2, "height": 1, "kind": "screenshot", "caption": "测试图"}}],
            "personal": [], "quick": [], "unselected": []},
            "builders": [{"author": "Fixture", "role": "", "one_sentence": "保留全部来源", "paragraphs": ["实际保存的帖子。"],
                "avatar": "assets/avatar.svg", "links": [{"url": self.post, "text": "原帖"}],
                "publication": {"posts": [{"url": self.post, "published_at": "2026-10-19T12:00:00Z"}]}}], "podcast": None}
        self.issue.update(presentation_contract_version=2, title_contract_version=1, output_contract_version=1, context_status={"state": "none", "note": "隔离测试的明确已保存来源"}, source_note="隔离来源，不是正式资讯。")
        self.issue["product"]["featured"][0].update(candidate_id="one", sources=[{"text":"原始来源", "url":self.url}])
        self.issue["reading_contract_version"] = 1
        self.issue["builders"][0]["publication"]["posts"][0]["paragraphs"] = self.issue["builders"][0]["paragraphs"].copy()
        self.issue["product"]["featured"][0]["topic"] = "产品"
        self.issue["overview"]={"highlights": [{"candidate_id":"one","title":"隔离素材示例","summary":"单期供稿集成检查","url":self.url,"source":"Fixture"}], "summary":"保存来源呈现一项隔离素材示例。","sources":[{"text":"原始来源","url":self.url}]}
        self.issue["builders"][0]["analysis"]=[]
        self.issue["builders"][0]["highlights"]=[]
        self.raw = {"status": "ok", "x": [{"name": "Fixture", "tweets": [
            {"url": self.post, "createdAt": "2026-10-19T12:00:00Z", "text": "保存的完整原帖"}]}],
            "stats": {"xBuilders": 1, "totalTweets": 1}}
        self.write(self.run / "builders/raw.json", self.raw)
        self.write(self.run / "products/products-manifest.json", {"state": "fetched_all_sources",
            "sources": [{"source": "fixture", "state": "fetched", "body_characters": 20,
                "issue_url": "https://example.org/newsletter/2026-10-20"}]})
        body = self.run / "products/fixture/body.txt"
        body.parent.mkdir()
        body.write_text("隔离素材示例\n有保存来源的事实。\n")
        self.write(body.parent / "extracted.json", {"issue_url": "https://example.org/newsletter/2026-10-20",
            "links": [{"url": self.url}]})
        (body.parent / "issue.html").write_text("<p>隔离素材示例：有保存来源的事实。</p>")
        extracted = site.load_json(body.parent / "extracted.json")
        extracted.update(commercial_disclosures=[], raw_html_sha256=site.sha256((body.parent / "issue.html").read_bytes()))
        self.write(body.parent / "extracted.json", extracted)
        self.ledger = {"schema_version": 1, "run_id": "data-fixture", "selection_note": "隔离来源只有一个候选，不凑数。",
            "sources": [{"id": "fixture", "body_path": "products/fixture/body.txt", "body_sha256": site.sha256(body.read_bytes()),
                "source_url": "https://example.org/newsletter/2026-10-20",
                "ranges": [{"start_line": 1, "end_line": 2, "candidate_id": "one", "section": "产品",
                    "original_title": "隔离素材示例"}]}],
            "candidates": [{"id": "one", "urls": [self.url], "fact": "保存来源事实", "content_type": "发布",
                "product_value": "演示对应关系", "evidence_boundary": "仅测试资料", "destination": "featured",
                "output": {"title": "隔离素材示例", "url": self.url}, "comparison": "仅有此候选，不虚构对手。"}]}
        self.write(self.run / "editorial.json", self.ledger)
        source = self.run / "media/original.html"
        source.parent.mkdir()
        source.write_text('<html><body>Fixture product <img src="https://example.org/product.svg"></body></html>')
        candidate = self.run / "media/candidate.json"
        self.write(candidate, {"url": "https://example.org/product.svg", "response": "saved"})
        self.bindings = {"personal_bindings": [], "missing_avatars": [], "products": [{"url": self.url,
            "identity": "product:fixture", "review": {"decision": "selected", "sources": [
                {"url": self.url, "status": "checked", "evidence_path": str(source)}], "candidates": [
                {"url": "https://example.org/product.svg", "decision": "selected", "reason": "隔离图已由测试资料明确绑定产品身份",
                 "evidence_path": str(candidate)}]}}]}
        self.index = {"items": {
            "product:fixture": {"identity": "product:fixture", "path": "assets/product.svg", "sha256": site.sha256(self.image.read_bytes()),
                "visual_verified": True, "source_page": self.url, "asset_url": "https://example.org/product.svg"},
            "avatar:Fixture": {"identity": "avatar:Fixture", "path": "assets/avatar.svg", "sha256": site.sha256(self.avatar.read_bytes()),
                "visual_verified": True, "source_page": "https://example.org/fixture"}}}
        self.write(self.resources / "asset-index.json", self.index)
        self.issue_path = self.run / "issue.json"
        self.audit_path = self.run / "audit.json"
        self.bundle = self.run / "prepared"
        self.create_audit()

    def tearDown(self):
        self.temp.cleanup()

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(site.canonical(value))

    def create_audit(self, *, legacy=False):
        if self.issue["product"]["personal"]: self.issue["context_status"]["state"] = "available"
        self.write(self.issue_path, self.issue)
        self.write(self.run / "bindings.json", self.bindings)
        options = {}
        if legacy:
            self.write(self.run / "todo/page.json", {"id": "page_fixture", "body": "visualize:fixture"})
            source = self.run / "todo/source.html"
            source.write_text('const tasks=[{"id":"task-1","title":"实际保存任务"}];')
            options = {"todo_page": self.run / "todo/page.json", "todo_source": source}
        audit_helper.create_audit(issue_path=self.issue_path, run_dir=self.run,
            builders_raw=self.run / "builders/raw.json", bindings_path=self.run / "bindings.json",
            output=self.audit_path, assets_root=self.resources, runs_root=self.runs, **options)

    def prepare(self):
        return data.prepare_update(issue_path=self.issue_path, audit_path=self.audit_path,
            output=self.bundle, assets_root=self.resources, runs_root=self.runs)

    def check(self):
        return data.validate_prepared(output=self.bundle, issue_path=self.issue_path,
            audit_path=self.audit_path, assets_root=self.resources, runs_root=self.runs)

    def checkpoint(self, phase, **kwargs):
        return flow.checkpoint(self.run, self.state, phase, issue_path=self.issue_path,
            audit_path=self.audit_path, assets_root=self.resources, runs_root=self.runs, **kwargs)

    def prepare_resume(self):
        self.state["run"]["selection"] = {"mode": "latest", "date": None}
        self.state["run"]["submission_contract_version"] = 1
        self.write(self.run / "run.json", self.state["run"])
        self.write(self.run / "workflow.json", self.state)
        self.create_audit()
        for phase in ("inputs", "editorial", "media", "audit"):
            self.checkpoint(phase, editorial=self.run / "editorial.json")
        self.prepare()
        self.checkpoint("prepared", bundle_dir=self.bundle)
        return site.load_json(self.bundle / "packaging.json")

    def remote_receipt(self, pack, *, read_only):
        return {
            "schema_version": 1, "status": "unchanged" if read_only else "submitted",
            "date": self.issue["date"], "revision": 1, "site_url": "https://example.org",
            **{key: pack[key] for key in ("payload_sha256", "issue_sha256")},
            **({"verification": "readback-only", "verified_at": flow.now()} if read_only
               else {"server_status": "created", "submitted_at": flow.now()}),
        }

    def test_resume_with_published_receipt_keeps_original_and_registers_once(self):
        pack = self.prepare_resume()
        path = self.bundle / "receipt.json"
        self.write(path, self.remote_receipt(pack, read_only=False))
        original = path.read_bytes()
        calls = []

        def worker(args, credential, locks):
            calls.append(args)
            self.assertEqual(args[-2:], ["--workflow-mode", "verify"])
            self.assertEqual(len(locks), 2)
            return self.remote_receipt(pack, read_only=True)

        result = flow.submit_daily(self.bundle, "https://example.org", "fixture",
                                   runs_root=self.runs, today=self.issue["date"], worker=worker)
        self.assertEqual((result["status"], result["local_status"]), ("unchanged", "complete"))
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(flow.load(self.run)["phases"]["submitted"]["status"], "complete")
        self.assertEqual(flow.submit_daily(self.bundle, "https://example.org", "fixture",
                                          runs_root=self.runs, today=self.issue["date"], worker=worker)["status"],
                         "already_registered")
        self.assertEqual(len(calls), 1)

    def test_interrupted_write_is_only_verified_on_same_day_retry(self):
        self.prepare_resume()

        def interrupted(args, credential, locks):
            self.assertEqual(args[-4], "--workflow-mode")
            self.assertEqual(args[-3], "create")
            self.write(Path(args[-1]), {"started_at": flow.now()})
            raise OSError("connection lost")

        def absent(args, credential, locks):
            self.assertEqual(args[-2:], ["--workflow-mode", "verify"])
            return {"status": "not_published", "date": self.issue["date"]}

        gateway = dict(runs_root=self.runs, today=self.issue["date"])
        observed = flow.submit_daily(self.bundle, "https://example.org", "fixture", worker=interrupted, **gateway)
        self.assertEqual(observed["status"], "verification_blocked")
        observed = flow.submit_daily(self.bundle, "https://example.org", "fixture", worker=absent, **gateway)
        self.assertEqual(observed["status"], "pending_verification")
        self.assertFalse((self.bundle / "receipt.json").exists())

    def test_past_prepared_run_only_probes_and_same_day_init_reuses_run(self):
        pack = self.prepare_resume()
        resumed = flow.start_daily(self.runs, "Asia/Shanghai", today=self.issue["date"])
        self.assertEqual((resumed["run_dir"], resumed["next_phase"]), (str(self.run), "submitted"))
        yesterday = flow.previous_run(self.runs, self.next_day)
        self.assertEqual(yesterday["run_dir"], str(self.run))

        def absent(args, credential, locks):
            self.assertEqual(args[-2:], ["--workflow-mode", "verify"])
            return {"status": "not_published", "date": self.issue["date"]}

        result = flow.submit_daily(self.bundle, "https://example.org", "fixture",
                                   runs_root=self.runs, today=self.next_day, worker=absent)
        self.assertEqual(result["status"], "not_published")

        def present(args, credential, locks):
            return self.remote_receipt(pack, read_only=True)
        result = flow.submit_daily(self.bundle, "https://example.org", "fixture",
                                   runs_root=self.runs, today=self.next_day, worker=present)
        receipt = site.load_json(self.bundle / "receipt.json")
        self.assertEqual(result["local_status"], "complete")
        self.assertEqual(receipt["verification"], "readback-only")
        self.assertNotIn("submitted_at", receipt)

    def test_date_lock_protects_prepared_run(self):
        self.prepare_resume()
        with flow.day_lock(self.runs, self.issue["date"]):
            result = flow.submit_daily(self.bundle, "https://example.org", "fixture",
                                       runs_root=self.runs, today=self.issue["date"],
                                       worker=lambda *_: self.fail("worker called while date is locked"))
        self.assertEqual(result["status"], "verification_blocked")

    def test_asset_index_growth_does_not_invalidate_this_issue(self):
        self.prepare_resume()
        index_path = self.resources / "asset-index.json"
        self.index["items"]["unrelated"] = {"sha256": "other"}
        self.write(index_path, self.index)
        self.assertIsNone(flow.reconcile(self.run, self.state))
        self.index["items"]["avatar:Fixture"]["visual_verified"] = False
        self.write(index_path, self.index)
        self.assertEqual(flow.reconcile(self.run, self.state), "media")

    def test_old_interrupted_package_is_preserved_and_rebuilt_after_validation(self):
        self.bundle.mkdir()
        (self.bundle / "payload.json").write_bytes(b"interrupted old bytes")
        fresh = self.prepare()
        self.assertEqual(self.check(), fresh)
        archived, = self.bundle.parent.glob(".prepared.incomplete-*")
        self.assertEqual((archived / "payload.json").read_bytes(), b"interrupted old bytes")

    def test_previous_unpublished_result_does_not_replace_today_result(self):
        self.prepare_resume()
        today = self.next_day
        next_bundle = self.runs / today / "next-run" / "data-update"
        next_bundle.mkdir(parents=True)
        with patch.object(flow, "reconcile_submission", side_effect=[
                {"status": "submitted", "date": today},
                {"status": "not_published", "date": self.issue["date"]}]) as submit:
            result = flow.submit_daily(next_bundle, "https://example.org", "fixture",
                                       runs_root=self.runs, today=today)
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["previous_reconciliation"]["status"], "not_published")
        self.assertEqual([call.args[0] for call in submit.call_args_list], [next_bundle.parent, self.run])

    @unittest.skipUnless(shutil.which("node"), "Node is required by the data upload command")
    def test_original_upload_command_recovers_lost_reply_in_isolated_workspace(self):
        self.prepare_resume()
        scripts = self.project / "scripts"
        shutil.copytree(Path(flow.__file__).parent, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        mock = self.project / "fake-site.mjs"
        mock.write_text(r"""
import {readFileSync,appendFileSync,existsSync,writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
const {issue}=JSON.parse(readFileSync(process.env.FIXTURE_BUNDLE+'/payload.json'));
const pack=JSON.parse(readFileSync(process.env.FIXTURE_BUNDLE+'/packaging.json'));
const day=issue.date;
const issuePath='/api/issues/'+day;
globalThis.fetch=async (url,options)=>{
  if(url.origin!=='https://example.org'||options.headers['OAI-Sites-Authorization']!=='Bearer fixture')
    throw new Error('unexpected site or credential');
  appendFileSync(process.env.FIXTURE_TRACE, options.method+' '+url.pathname+'\n');
  if(url.pathname===issuePath&&options.method==='PUT'){
    const intent=JSON.parse(readFileSync(resolve(process.env.FIXTURE_BUNDLE,'../../.submission-intent.json')));
    if(intent.payload_sha256!==pack.payload_sha256||JSON.parse(options.body).expected_revision!==null)
      throw new Error('no valid intent or revision guard');
    writeFileSync(process.env.FIXTURE_REMOTE,'published');
    throw new Error('response lost after the issue committed');
  }
  if(options.method==='HEAD'){
    const asset=pack.assets.find(a=>'/api/assets/'+a.sha256===url.pathname);
    if(!asset)throw new Error('unexpected asset HEAD');
    return new Response(null,{headers:{'content-length':String(asset.size)}});
  }
  if(options.method!=='GET')throw new Error('unexpected request');
  if(url.pathname==='/api/status')return Response.json({mode:'data'});
  if(url.pathname==='/api/issues')return Response.json({latest:day,dates:[day],issues:[
    {date:day,revision:1,sha256:pack.payload_sha256}]});
  if(url.pathname===issuePath)return existsSync(process.env.FIXTURE_REMOTE)
    ?Response.json(issue,{headers:{'x-issue-revision':'1','x-issue-sha256':pack.payload_sha256}})
    :Response.json({error:'Unknown issue'},{status:404});
  const asset=pack.assets.find(a=>issuePath+'/'+a.path===url.pathname);
  if(!asset)throw new Error('unexpected asset');
  return new Response(readFileSync(asset.source_path),{headers:{
    'x-asset-sha256':asset.sha256,'content-type':asset.content_type}});
};
""")
        trace = self.project / "trace.txt"
        env = dict(os.environ, NODE_OPTIONS="--import=" + mock.as_uri(), FIXTURE_BUNDLE=str(self.bundle),
                   FIXTURE_TRACE=str(trace), FIXTURE_REMOTE=str(self.project / "remote.txt"),
                   PYTHONDONTWRITEBYTECODE="1")
        command = ["node", str(scripts / "upload_issue.mjs"), "--site-url", "https://example.org",
                   "--bundle-root", str(self.bundle)]

        def upload():
            return subprocess.run(command, env=env, input='{"siwc_bypass_bearer_token":"fixture"}\n',
                                  text=True, capture_output=True)

        first = upload()
        self.assertEqual(first.returncode, 1, first.stdout + first.stderr)
        self.assertEqual(json.loads(first.stdout)["status"], "verification_blocked")
        self.assertTrue((self.project / "remote.txt").is_file())
        self.assertFalse((self.bundle / "receipt.json").exists())
        first_trace = trace.read_text()
        self.assertEqual(first_trace.count("PUT "), 1)
        result = upload()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["local_status"], "complete")
        self.assertEqual(site.load_json(self.bundle / "receipt.json")["verification"], "readback-only")
        self.assertTrue(all(line.startswith("GET ") for line in trace.read_text()[len(first_trace):].splitlines()))
        self.assertEqual(flow.load(self.run)["phases"]["submitted"]["status"], "complete")

    def test_prepares_only_data_and_images_without_renderer_or_browser(self):
        with patch.object(site, "load_renderer", side_effect=AssertionError("HTML renderer called")), \
             patch.object(gate, "_qa", side_effect=AssertionError("browser gate called")):
            result = self.prepare()
            self.assertEqual(self.check()["payload_sha256"], result["payload_sha256"])
            self.assertEqual(self.prepare(), result)  # Retry preserves real preparation time.
        payload = site.load_json(self.bundle / "payload.json")
        packaging = site.load_json(self.bundle / "packaging.json")
        self.assertEqual(set(payload), {"issue", "assets"})
        self.assertEqual(len(payload["assets"]), 2)
        self.assertEqual(payload["assets"][0]["content_type"], "image/svg+xml")
        self.assertEqual(packaging["project_root"], str(self.project.resolve()))
        self.assertNotIn("source_path", json.dumps(payload))
        self.assertNotIn("editorial", payload)
        self.assertFalse((self.project / "site").exists())
        self.assertCountEqual([p.name for p in self.bundle.iterdir()], ["payload.json", "packaging.json"])
        self.assertNotIn("qa", site.load_json(self.audit_path))

    def test_new_run_requires_coverage_even_when_preparing_directly(self):
        self.assertEqual(self.state["run"]["editorial_contract_version"], 1)
        self.assertEqual(self.prepare()["validation"]["editorial"]["status"], "covered")
        audit = site.load_json(self.audit_path)
        audit.pop("editorial")
        audit["run"].pop("editorial_contract_version")
        self.write(self.audit_path, audit)
        with self.assertRaisesRegex(site.ValidationError, "缺少 editorial"):
            self.prepare()

    def test_editorial_checkpoint_rejects_only_nonempty_markdown(self):
        self.checkpoint("inputs")
        path = self.run / "editorial.md"
        path.write_text("一份非空工作稿，未证明候选覆盖。")
        with self.assertRaises(site.ValidationError):
            self.checkpoint("editorial", editorial=path)
        self.assertEqual(self.state["phases"]["editorial"]["status"], "failed")

    def test_relocated_audit_cannot_hide_the_owner_contract(self):
        audit = site.load_json(self.audit_path)
        audit.pop("editorial")
        audit["run"].pop("editorial_contract_version")
        moved = self.runs / "relocated-audit.json"
        self.write(moved, audit)
        with self.assertRaisesRegex(site.ValidationError, "缺少 editorial"):
            gate.validate_input_audit(self.issue, moved, self.resources, runs_root=self.runs)

    def test_saved_body_change_is_detected_before_direct_preparation(self):
        (self.run / "products/fixture/body.txt").write_text("来源正文在审计后发生变化。")
        with self.assertRaisesRegex(site.ValidationError, "SHA-256|摘要不一致"):
            self.prepare()

    def test_audit_owner_lookup_rejects_path_traversal_id(self):
        audit = site.load_json(self.audit_path)
        audit["run"]["id"] = "../../outside"
        audit.pop("editorial")
        self.write(self.audit_path, audit)
        with self.assertRaisesRegex(site.ValidationError, "安全的运行标识"):
            self.prepare()

    def test_changed_ledger_cannot_reuse_prepared_audit(self):
        self.ledger["candidates"].clear()
        self.write(self.run / "editorial.json", self.ledger)
        with self.assertRaisesRegex(site.ValidationError, "editorial.ledger 摘要不一致"):
            self.prepare()

    def test_payload_or_packaging_tampering_is_rejected(self):
        self.prepare()
        payload = site.load_json(self.bundle / "payload.json")
        payload["issue"]["source_note"] = "changed after audit"
        self.write(self.bundle / "payload.json", payload)
        with self.assertRaisesRegex(site.ValidationError, "数据包内容"):
            self.check()
        self.write(self.bundle / "payload.json", {"issue": self.issue, "assets": data.describe_assets(self.issue, self.resources)[0]})
        packaging = site.load_json(self.bundle / "packaging.json")
        packaging["assets"][0]["source_path"] = "/tmp/unrelated.svg"
        self.write(self.bundle / "packaging.json", packaging)
        with self.assertRaisesRegex(site.ValidationError, "绑定已变化：assets"):
            self.check()

    def test_check_cli_revalidates_without_modifying_bundle_or_audit(self):
        import contextlib
        import io
        self.prepare()
        before = {path: path.read_bytes() for path in (self.audit_path, self.bundle / "payload.json", self.bundle / "packaging.json")}
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(data.main(["--check", str(self.bundle)], runs_root=self.runs), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "prepared")
        self.assertTrue(all(path.read_bytes() == raw for path, raw in before.items()))
        self.raw["x"][0]["tweets"][0]["text"] = "source changed since preparation"
        self.write(self.run / "builders/raw.json", self.raw)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(data.main(["--check", str(self.bundle)], runs_root=self.runs), 1)

    def test_same_count_changed_builder_post_and_modified_source_are_rejected(self):
        self.issue["builders"][0]["links"][0]["url"] = "https://x.com/fixture/status/2"
        self.issue["builders"][0]["publication"]["posts"][0]["url"] = "https://x.com/fixture/status/2"
        with self.assertRaisesRegex(site.ValidationError, "原帖集合"):
            self.create_audit()
        self.issue["builders"][0]["links"][0]["url"] = self.post
        self.issue["builders"][0]["publication"]["posts"][0]["url"] = self.post
        self.create_audit()
        self.prepare()
        self.raw["x"][0]["tweets"][0]["text"] = "edited provenance bytes"
        self.write(self.run / "builders/raw.json", self.raw)
        with self.assertRaisesRegex(site.ValidationError, "摘要不一致"):
            self.check()

    def test_changed_asset_or_unverified_identity_is_rejected(self):
        self.prepare()
        self.image.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="2" height="1"><rect width="2" height="1"/></svg>')
        with self.assertRaisesRegex(site.ValidationError, "缓存摘要不一致"):
            self.check()
        self.index["items"]["product:fixture"]["sha256"] = site.sha256(self.image.read_bytes())
        self.index["items"]["product:fixture"]["visual_verified"] = False
        self.write(self.resources / "asset-index.json", self.index)
        with self.assertRaisesRegex(site.ValidationError, "尚未视觉核对"):
            self.check()

    def test_image_search_evidence_and_resource_escape_still_fail(self):
        (self.run / "media/original.html").write_text("changed evidence")
        with self.assertRaisesRegex(site.ValidationError, "摘要不一致"):
            self.prepare()
        self.issue["builders"][0]["avatar"] = "assets/../../outside.svg"
        with self.assertRaisesRegex(site.ValidationError, "不能越过目录"):
            self.create_audit()

    def test_legacy_personal_task_bindings_work_and_wrong_task_fails_without_qa(self):
        item = copy.deepcopy(self.issue["product"]["featured"].pop())
        item.pop("display")
        item.update(relation="对应保存任务的具体关系。", question="是否解决这项任务？")
        self.issue["product"]["personal"] = [item]
        self.ledger["candidates"][0]["destination"] = "personal"
        self.write(self.run / "editorial.json", self.ledger)
        self.bindings["personal_bindings"] = [{"url": self.url, "task_ids": ["task-1"]}]
        self.create_audit(legacy=True)
        self.assertEqual(self.prepare()["validation"]["todo"]["personal_items"], 1)
        self.bindings["personal_bindings"][0]["task_ids"] = ["unknown"]
        with self.assertRaisesRegex(site.ValidationError, "不在当前待办"):
            self.create_audit(legacy=True)

    def test_v2_personal_source_bindings_still_require_this_runs_selected_facts(self):
        selected = self.project / "selected.json"
        self.write(selected, {"tasks": [{"id": "selected-task", "title": "明确选定的项目任务", "status": "doing"}]})
        config = context.default_config()
        config["context"].update(mode="context", sources=[{"id": "selected", "kind": "local", "path": str(selected)}])
        self.write(self.project / ".daily-news/config.json", config)
        context.snapshot(self.project, self.run, refresh=True)
        snapshot = site.load_json(self.run / "context/snapshot.json")
        item = copy.deepcopy(self.issue["product"]["featured"].pop())
        item.pop("display")
        item.update(relation="对应选定任务的具体关系。", question="能否用于当前任务？")
        self.issue["product"]["personal"] = [item]
        self.ledger["candidates"][0]["destination"] = "personal"
        self.write(self.run / "editorial.json", self.ledger)
        self.bindings["personal_bindings"] = [{"url": self.url, "context_ids": [snapshot["facts"][0]["id"]]}]
        self.create_audit()
        self.assertEqual(self.prepare()["validation"]["context"]["personal_items"], 1)
        self.bindings["personal_bindings"][0]["context_ids"] = ["unselected-fact"]
        with self.assertRaisesRegex(site.ValidationError, "当前快照以外"):
            self.create_audit()

    def test_personal_reference_keeps_one_media_identity_and_independent_binding(self):
        item = copy.deepcopy(self.issue["product"]["featured"][0])
        item.update(candidate_ref="one", relation="依据已保存任务的独立关联。", question="")
        self.issue["product"]["personal"] = [item]
        self.ledger["candidates"][0]["related_output"] = {"title": item["title"], "url": self.url}
        self.write(self.run / "editorial.json", self.ledger)
        self.bindings["personal_bindings"] = [{"url": self.url, "task_ids": ["task-1"]}]
        self.create_audit(legacy=True)
        result = self.prepare()
        self.assertEqual(result["validation"]["editorial"]["related_references"], 1)
        self.assertEqual(result["validation"]["todo"]["personal_items"], 1)

    def test_data_checkpoints_require_real_bundle_and_matching_submission_receipt(self):
        self.checkpoint("inputs")
        editorial = self.run / "editorial.json"
        self.checkpoint("editorial", editorial=editorial)
        self.checkpoint("media")
        self.checkpoint("audit")
        packaged = self.prepare()
        result = self.checkpoint("prepared", bundle_dir=self.bundle)
        self.assertEqual(result["next_phase"], "submitted")
        self.assertEqual(tuple(result["phases"]), flow.DATA_PHASES)
        with self.assertRaisesRegex(site.ValidationError, "无法读取有效 JSON"):
            self.checkpoint("submitted", bundle_dir=self.bundle)
        receipt = {"schema_version": 1, "status": "submitted", "date": self.issue["date"], "revision": 1,
            "issue_sha256": packaged["issue_sha256"], "payload_sha256": "0" * 64,
            "submitted_at": datetime.now(timezone.utc).isoformat(), "site_url": "https://example.org"}
        self.write(self.bundle / "receipt.json", receipt)
        with self.assertRaisesRegex(site.ValidationError, "日期或摘要"):
            self.checkpoint("submitted", bundle_dir=self.bundle)
        receipt["payload_sha256"] = packaged["payload_sha256"]
        self.write(self.bundle / "receipt.json", receipt)
        self.assertEqual(self.checkpoint("submitted", bundle_dir=self.bundle)["status"], "complete")
        (self.run / "media/original.html").write_text("source changed after submission")
        self.assertEqual(flow.reconcile(self.run, self.state), "media")
        self.assertEqual(self.state["phases"]["submitted"]["status"], "stale")

    def test_cli_defaults_to_data_and_historical_runs_keep_snapshot_phases(self):
        import contextlib
        import io
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = flow.main(["init", "--runs-root", str(self.runs), "--run-id", "cli-default"])
        self.assertEqual(code, 0)
        created = Path(json.loads(output.getvalue())["run_dir"])
        self.assertEqual(flow.load(created)["run"]["delivery"], "data")
        historical = {"run": {"date": "2026-10-20", "selection": {}}, "branches": {}, "phases": {}}
        self.assertEqual(tuple(flow.report(self.run, historical)["phases"]), flow.PHASES)


if __name__ == "__main__":
    unittest.main()
