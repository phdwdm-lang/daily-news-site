import copy
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import daily_site as site
import editorial_coverage as coverage
import output_contract
import workflow
import test_editorial_coverage as fixtures

class FixedOutputTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.EditorialCoverageTests(); self.f.setUp()
        self.f.metadata['output_contract_version'] = 1
        self.f.write_json(self.f.run/'run.json', self.f.metadata)
        raw = self.f.body.parent/'issue.html'; raw.write_text('<p>Alpha launched</p>')
        self.f.extracted.update(commercial_disclosures=[],raw_html_sha256=site.sha256(raw.read_bytes()))
        self.f.write_json(self.f.extracted_path,self.f.extracted)
        self.issue = self.f.issue
        self.issue.update(output_contract_version=1, context_status={'state':'none','note':'未选择个人来源'}, source_note='隔离原文')
        for candidate in self.f.ledger['candidates']:
            row = next(item for item in self.issue['product'][candidate['destination']] if item['url']==candidate['output']['url'])
            row.update(candidate_id=candidate['id'], label=candidate['content_type'])
    def tearDown(self): self.f.tearDown()
    def check(self):
        self.f.write_json(self.f.ledger_path,self.f.ledger)
        return coverage.validate_editorial(self.f.run,self.issue)
    def feature(self):
        item=self.issue['product']['quick'].pop()
        item.update(image=None, display={'points':[['',item['core']]],'judgment':'值得先了解'}, sources=[{'text':'原来源','url':item['url']}],
            lead={'what':'具体功能','interest':'值得了解的交互','estimated_minutes':{'min':3,'max':7,'scope':'初步了解，不含安装、实测或深研'},'status':'not_deeply_researched','limitations':[]})
        self.issue['product']['featured']=[item]
        self.f.ledger['candidates'][0].update(destination='featured',comparison='先看具体交互')
        return item
    def test_missing_fields_and_wrong_types_cannot_complete(self):
        item=self.feature(); valid=copy.deepcopy(item)
        for field in ['what','interest','estimated_minutes','status','limitations']:
            item['lead']=copy.deepcopy(valid['lead']);item['lead'].pop(field)
            with self.assertRaises(site.ValidationError):self.check()
        item['lead']=copy.deepcopy(valid['lead']);item['lead']['estimated_minutes']['min']=True
        with self.assertRaises(site.ValidationError):self.check()
        item['lead']=copy.deepcopy(valid['lead']);item['sources']=[]
        with self.assertRaises(site.ValidationError):self.check()
    def test_forbidden_does_not_allow_invented_personal_relation(self):
        self.issue['context_status']={'state':'forbidden','note':'Page明确禁止访问'}
        self.issue['product']['personal']=[{'relation':'猜测的关系'}]
        with self.assertRaisesRegex(site.ValidationError,'FORBIDDEN'):self.check()
    def test_new_estimate_contract_requires_per_item_reasoning_without_duration_citation(self):
        item=self.feature()
        self.f.metadata['estimate_contract_version']=1
        self.f.write_json(self.f.run/'run.json',self.f.metadata)
        with self.assertRaisesRegex(site.ValidationError,'estimated_minutes.basis'): self.check()
        item['lead']['estimated_minutes']['basis']='初步看功能介绍，理解两个操作环节；不安装或实测。'
        self.check()
        item['lead']['estimated_minutes']['basis']=''
        with self.assertRaisesRegex(site.ValidationError,'estimated_minutes.basis'): self.check()
    def test_presentation_contract_requires_grounded_overview_and_separate_analysis(self):
        item=self.feature()
        self.f.metadata['presentation_contract_version']=1
        self.issue['presentation_contract_version']=1
        self.issue['overview']={'summary':'来源说明了一项具体产品变化。','sources':[{'text':'原文','url':item['url']}]}
        self.issue['builders']=[{'author':'Fixture','one_sentence':'作者重点','paragraphs':['作者内容。'],'links':[{'url':item['url'],'text':'原帖'}],'analysis':[]}]
        output_contract.validate(self.issue,self.f.metadata,self.f.run)
        self.issue['builders'][0]['analysis']=[{'text':'这可能带来一个交互取舍，尚待验证。','source_urls':[item['url']]}]
        output_contract.validate(self.issue,self.f.metadata,self.f.run)
        self.issue['builders'][0]['analysis'][0]['source_urls']=['https://example.com/invented']
        with self.assertRaisesRegex(site.ValidationError,'本卡真实来源'):output_contract.validate(self.issue,self.f.metadata,self.f.run)
        self.issue['builders'][0]['analysis']=[]
        self.issue['overview']['sources']=[]
        with self.assertRaisesRegex(site.ValidationError,'总览必须绑定'):output_contract.validate(self.issue,self.f.metadata,self.f.run)
    def test_relation_reference_retains_independent_column_without_second_candidate(self):
        item=self.feature(); row=copy.deepcopy(item)
        row.update(relation='与已确认任务具体相关',question='',candidate_ref='alpha')
        self.issue['context_status']={'state':'available','note':'隔离已选来源'}
        self.issue['product']['personal']=[row]
        self.f.ledger['candidates'][0]['related_output']=copy.deepcopy(self.f.ledger['candidates'][0]['output'])
        result=self.check()
        self.assertEqual(result['candidates'],2);self.assertEqual(result['related_references'],1)
        row['candidate_ref']='invented'
        with self.assertRaises(site.ValidationError):self.check()
    def test_presentation_v2_requires_literal_highlights_and_complete_mobile_labels(self):
        item=self.feature()
        item['display']['compact_title']='工具交互'
        self.f.metadata['presentation_contract_version']=2
        self.issue.update(presentation_contract_version=2,overview={'summary':'来源介绍了一项工具交互。','sources':[{'text':'原文','url':item['url']}]})
        row={'author':'Fixture','one_sentence':'摘要兼容字段','paragraphs':['他介绍 Agent Skills 支持团队流程。'],'links':[{'text':'原帖','url':item['url']}],'analysis':[],'highlights':['Agent Skills']}
        self.issue['builders']=[row]
        output_contract.validate(self.issue,self.f.metadata,self.f.run)
        for invalid in [['不存在的功能'],['Agent Skills','Agent Skills'],['<script>'],[True]]:
            row['highlights']=invalid
            with self.assertRaises(site.ValidationError):output_contract.validate(self.issue,self.f.metadata,self.f.run)
        row['highlights']=[]
        output_contract.validate(self.issue,self.f.metadata,self.f.run)
        del row['highlights']
        with self.assertRaisesRegex(site.ValidationError,'highlights'):output_contract.validate(self.issue,self.f.metadata,self.f.run)
        row['highlights']=[]
        for invalid in ['中'*10,'标题…','标题\n换行']:
            item['display']['compact_title']=invalid
            with self.assertRaisesRegex(site.ValidationError,'手机展示短标题'):output_contract.validate(self.issue,self.f.metadata,self.f.run)
    def test_confirmed_sponsor_cannot_be_counted_as_editorial(self):
        extracted=self.f.extracted
        extracted['commercial_disclosures']=[{'title':'Alpha','url':'https://example.org/alpha','kind':'sponsored','signals':['explicit_sponsor_label'],'text_excerpt':'Alpha Sponsored','body_lines':[2]}]
        self.f.write_json(self.f.extracted_path,extracted)
        with self.assertRaisesRegex(site.ValidationError,'商业披露'):self.check()
    def test_direct_run_adoption_does_not_recollect_or_relabel_time(self):
        self.f.metadata.update(delivery='data', id=self.f.run.name, selection={'mode':'latest','date':None}, timezone='Asia/Shanghai')
        self.f.write_json(self.f.run/'run.json',self.f.metadata)
        self.f.write_json(self.f.run/'builders/raw.json',{'status':'ok','x':[]})
        import context_profile
        self.f.write_json(self.f.root/'.daily-news/config.json',context_profile.default_config())
        before=(self.f.run/'run.json').read_bytes()
        result=workflow.adopt(self.f.run)
        self.assertEqual(result['collection'],'adopted-without-fetch')
        self.assertEqual(before,(self.f.run/'run.json').read_bytes())
        self.assertTrue((self.f.run/'context/snapshot.json').exists())
        with self.assertRaises(site.ValidationError):workflow.adopt(self.f.run)
    def test_unknown_context_state_and_boolean_version_rejected(self):
        self.issue['output_contract_version']=True
        with self.assertRaises(site.ValidationError):self.check()

if __name__=='__main__':unittest.main()


class DisplayTitleContractTests(unittest.TestCase):
    def test_reproducible_mixed_unicode_count(self):
        for value, expected in [("AI工具2026",5.3),("中文，测试",5),("e\u0301",0.55),("A B-2",2.25),("模型🚀",3)]:
            self.assertEqual(output_contract.title_units(value), expected)
    def test_new_contract_requires_short_complete_titles_without_changing_original(self):
        original='完整原题'+('原始事实'*8)
        row={'title':original,'display_title':'主体：核心事实'}
        data={'title_contract_version':1,'product':{'featured':[row],'personal':[],'quick':[],'unselected':[]},'podcast':None}
        output_contract.validate_titles(data,{'title_contract_version':1})
        self.assertEqual(row['title'],original)
        for invalid in ['中'*22,'标题\n换行','标题…',None]:
            row['display_title']=invalid
            with self.assertRaises(site.ValidationError):output_contract.validate_titles(data,{'title_contract_version':1})
        row.pop('display_title')
        with self.assertRaises(site.ValidationError):output_contract.validate_titles(data,{'title_contract_version':1})
        output_contract.validate_titles(data,{})
        with self.assertRaises(site.ValidationError):output_contract.validate_titles(data,{'title_contract_version':True})
