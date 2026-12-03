import copy
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import daily_site as site
import personal_review


class PersonalReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.save('run.json',{'id':'fixture','personal_review_contract_version':1,'started_at':(datetime.now(timezone.utc)-timedelta(minutes=5)).isoformat()})
        self.issue={'product':{'personal':[]},'podcast':{'links':[{'url':'https://example.org/episode'}]}}
        self.ledger={'candidates':[{'id':'one','urls':['https://example.org/feature']}]}
        self.raw={'x':[{'name':'A','tweets':[{'url':'https://x.com/a/status/1'}]}]}
        self.save('builders/raw.json',self.raw)
        self.save('todo/page.json',{'metadata':{'current_sequence':4}})
        (self.root/'todo/source.html').write_text('const tasks=[{"id":"voice","title":"每天语音过简报"}];')
        self.save('todo/fetch.json',{'remote_fetched_at':datetime.now(timezone.utc).isoformat(),
            'page_sha256':site.sha256((self.root/'todo/page.json').read_bytes()),
            'source_sha256':site.sha256((self.root/'todo/source.html').read_bytes())})
        contexts=[{'role':r,'path':p,'sha256':site.sha256((self.root/p).read_bytes())}
                  for r,p in [('todo_page','todo/page.json'),('todo_source','todo/source.html'),('todo_fetch','todo/fetch.json')]]
        self.review={'schema_version':1,'run_id':'fixture','reviewed_at':datetime.now(timezone.utc).isoformat(),
                     'reviewer':'isolated-fixture-editor','scope_note':'逐条来源和任务对照；不证明实际效果',
                     'context_state':'available','inputs':{'context':contexts},'empty_personal_reason':'本例所有条目没有对应任务，逐项理由保留。',
                     'items':[{'unit_id':key,'source_urls':list(urls),'decision':'no_match','basis':'no_task_match',
                               'reason':'该条具体事实与保存的语音任务不对应。','context_ids':[],'resolution':'excluded'}
                              for key,urls in personal_review.inventory(self.ledger,self.raw,self.issue).items()]}

    def tearDown(self):self.temp.cleanup()
    def save(self,name,value):
        p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(site.canonical(value))
    def check(self):
        self.review['inputs'].update(issue_sha256=site.sha256(site.canonical(self.issue)),editorial_sha256=site.sha256(site.canonical(self.ledger)),builders_sha256=site.sha256((self.root/'builders/raw.json').read_bytes()))
        self.save('personal-review.json',self.review)
        return personal_review.validate_review(self.root,self.issue,self.ledger)
    def candidate(self):
        row=self.review['items'][0]
        row.update(decision='discussion_candidate',basis='direct_workflow',context_ids=['voice'],
                   reason='持续语音讨论与每日过稿有具体交点，无需先决定采用。',relationship='比较同线程语音与当前过稿流程。',
                   evidence_boundary='未安装、未测试接入；不能承诺可替代。',resolution='needs_editorial_decision')
        return row

    def test_empty_schema_alone_missing_review_and_missing_rows_fail(self):
        with self.assertRaisesRegex(site.ValidationError,'缺少'):personal_review.validate_review(self.root,self.issue,self.ledger)
        self.review['items'].pop()
        with self.assertRaisesRegex(site.ValidationError,'未完整覆盖'):self.check()

    def test_explicit_zero_and_unknown_are_distinct(self):
        self.assertEqual(self.check()['items'],3)
        row=self.review['items'][1];row.update(decision='insufficient_evidence',basis='source_context_missing',resolution='unknown',reason='父帖正文没有取得，无法判断具体用途。')
        self.assertEqual(self.check()['unknown'],1)
        row['resolution']='excluded'
        with self.assertRaisesRegex(site.ValidationError,'标未知'):self.check()

    def test_review_records_real_source_path_for_workflow_alias(self):
        builders = self.root / 'builders'
        saved = self.root / 'attempts' / '0001' / 'builders'
        saved.parent.mkdir(parents=True)
        builders.rename(saved)
        builders.symlink_to(saved.relative_to(self.root), target_is_directory=True)
        paths = self.check()['paths']
        self.assertIn((saved / 'raw.json').resolve(), paths)
        self.assertNotIn(builders / 'raw.json', paths)

    def test_discussion_value_without_adoption_is_valid_but_not_silently_dropped(self):
        row=self.candidate()
        with self.assertRaisesRegex(site.ValidationError,'相关候选未决'):self.check()
        self.issue['product']['personal']=[{'url':'https://example.org/feature'}]
        row.update(resolution='personal',personal_output_url='https://example.org/feature')
        self.assertEqual(self.check()['personal'],1)
        row.update(decision='no_match',basis='not_adopted',resolution='excluded')
        with self.assertRaisesRegex(site.ValidationError,'未采用'):self.check()

    def test_stale_evidence_wrong_task_and_wrong_source_fail(self):
        self.candidate()['context_ids']=['invented']
        with self.assertRaisesRegex(site.ValidationError,'不存在'):self.check()
        self.review['items'][0]['context_ids']=['voice'];self.review['items'][0]['source_urls']=['https://wrong.org']
        with self.assertRaisesRegex(site.ValidationError,'来源'):self.check()
        self.review['items'][0]['source_urls']=['https://example.org/feature']
        (self.root/'todo/source.html').write_text('const tasks=[];')
        with self.assertRaisesRegex(site.ValidationError,'摘要不一致'):self.check()

    def test_unavailable_context_cannot_be_called_no_match(self):
        self.review['context_state']='unavailable';self.save('error.json',{'status':'unavailable','error':'permission denied'})
        self.review['inputs']['context']=[{'role':'read_error','path':'error.json','sha256':site.sha256((self.root/'error.json').read_bytes())}]
        with self.assertRaisesRegex(site.ValidationError,'不能断言'):self.check()
        for row in self.review['items']:row.update(decision='insufficient_evidence',basis='context_unavailable',resolution='unknown')
        self.assertEqual(self.check()['unknown'],3)

    def test_local_reread_does_not_refresh_remote_fetch_time(self):
        path=self.root/'todo/fetch.json';record=json.loads(path.read_text())
        record['remote_fetched_at']=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        self.save('todo/fetch.json',record)
        next(row for row in self.review['inputs']['context'] if row['role']=='todo_fetch')['sha256']=site.sha256(path.read_bytes())
        with self.assertRaisesRegex(site.ValidationError,'早于本运行'):self.check()

    def test_editorial_gate_requires_review_and_binds_its_evidence(self):
        import test_editorial_coverage as fixtures
        import editorial_coverage
        f=fixtures.EditorialCoverageTests();f.setUp()
        try:
            f.metadata['personal_review_contract_version']=1
            f.write_json(f.run/'run.json',f.metadata);f.write_json(f.ledger_path,f.ledger)
            with self.assertRaisesRegex(site.ValidationError,'personal-review'):
                editorial_coverage.validate_editorial(f.run,f.issue)
            f.write_json(f.run/'builders/raw.json',{'x':[]})
            f.write_json(f.run/'context/snapshot.json',{'mode':'none','facts':[]})
            record=copy.deepcopy(self.review);record.update(run_id=f.metadata['id'],context_state='none')
            record['inputs']={'issue_sha256':site.sha256(site.canonical(f.issue)),
                'editorial_sha256':site.sha256(site.canonical(f.ledger)),
                'builders_sha256':site.sha256((f.run/'builders/raw.json').read_bytes()),
                'context':[{'role':'context_snapshot','path':'context/snapshot.json',
                    'sha256':site.sha256((f.run/'context/snapshot.json').read_bytes())}]}
            record['items']=[{'unit_id':key,'source_urls':list(urls),'decision':'insufficient_evidence',
                'basis':'context_unavailable','context_ids':[],'reason':'本例明确不使用个人资料，不能判断项目关系。','resolution':'unknown'}
                for key,urls in personal_review.inventory(f.ledger,{'x':[]},f.issue).items()]
            f.write_json(f.run/'personal-review.json',record)
            result=editorial_coverage.validate_editorial(f.run,f.issue)
            self.assertEqual(result['personal_review']['items'],2)
            self.assertIn((f.run/'personal-review.json').resolve(),result['paths'])
            (f.run/'context/snapshot.json').write_text('{"mode":"none","facts":[],"changed":true}')
            with self.assertRaisesRegex(site.ValidationError,'摘要不一致'):
                editorial_coverage.validate_editorial(f.run,f.issue)
        finally:f.tearDown()

    def test_legacy_runs_are_not_rewritten_or_retroactively_required(self):
        self.save('run.json',{'id':'fixture'})
        self.assertEqual(personal_review.validate_review(self.root,self.issue,self.ledger)['status'],'legacy')

    def test_podcast_discussion_must_point_to_exact_existing_editorial_text(self):
        relation='给你的讨论线索：比较同线程语音和当前过稿流程，不承诺已接入。'
        self.issue['podcast']['paragraphs']=['受访者介绍其内部实践。',relation]
        row=self.review['items'][2]
        row.update(decision='discussion_candidate',basis='goal_comparison',context_ids=['voice'],
                   reason='访谈方法与已选语音任务存在明确讨论交点。',relationship=relation,
                   evidence_boundary='未验证本机整合，编辑分析不冒充受访者原话。',resolution='keep_in_source',
                   resolution_reason='在实际播客段中区分事实和个人讨论，不虚造newsletter候选。',
                   relationship_location={'kind':'podcast_paragraph','index':1})
        self.assertEqual(self.check()['items'],3)
        row['relationship_location']['index']=0
        with self.assertRaisesRegex(site.ValidationError,'没有对应'):self.check()
        row['relationship_location']['index']=99
        with self.assertRaisesRegex(site.ValidationError,'真实播客'):self.check()

    def test_already_featured_or_fake_location_cannot_drop_positive_relation(self):
        row=self.candidate();row.update(resolution='keep_in_source',resolution_reason='同一关系不重复',
            relationship_location={'kind':'builder_analysis','author':'A','index':0})
        with self.assertRaisesRegex(site.ValidationError,'顶部已有'):self.check()
        row['unit_id']='post:https://x.com/a/status/1';row['source_urls']=['https://x.com/a/status/1']
        self.review['items'][1].update(unit_id='candidate:one',source_urls=['https://example.org/feature'])
        with self.assertRaisesRegex(site.ValidationError,'不在真实Builder'):self.check()

if __name__=='__main__':unittest.main()
