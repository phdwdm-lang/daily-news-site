import copy
from datetime import datetime,timedelta
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import daily_site as site
import design_contract as contract
import design_fixtures
import test_data_workflow as core_fixtures
class DesignContractTests(unittest.TestCase):
 def setUp(self):
  self.f=core_fixtures.DataWorkflowTests();self.f.setUp();design_fixtures.attach(self.f)
 def tearDown(self):self.f.tearDown()
 def freeze_validation_time(self, end):
  clock=patch.object(contract,'datetime',wraps=datetime)
  fake_datetime=clock.start()
  self.addCleanup(clock.stop)
  fake_datetime.now.return_value=datetime.fromisoformat(end)+timedelta(minutes=1)
 def test_selected_design_images_audited_packaged_and_private_sources_not_uploaded(self):
  self.f.create_audit();result=self.f.prepare();self.assertEqual(result['status'],'prepared')
  payload=json.loads((self.f.bundle/'payload.json').read_text());self.assertEqual(payload['issue']['designers']['people'][0]['handle'],'fixture0')
  self.assertEqual({r['path'] for r in payload['assets']},{'assets/product.svg','assets/avatar.svg'})
  self.assertEqual(set(payload),{'issue','assets'});self.assertNotIn('source_files',json.dumps(payload));self.assertNotIn('credential',json.dumps(payload));self.f.check()
 def test_rolling_version_binds_evidence_and_packages_same_morning_post(self):
  f=self.f;root=f.run/'design';snapshot=site.load_json(root/'config.json');manifest=site.load_json(root/'manifest.json')
  ledger=site.load_json(root/'editorial.json');previous=(datetime.fromisoformat(f.day).date()-timedelta(days=1)).isoformat()
  window={'start':previous+'T08:10:00+08:00','end':f.day+'T08:30:00+08:00','timezone':'Asia/Shanghai'}
  self.freeze_validation_time(window['end'])
  published=f.day+'T00:29:59+00:00'
  f.issue.update(design_contract_version=2);f.issue['designers']['window']=window
  f.issue['designers']['people'][0]['posts'][0]['published_at']=published
  f.issue['design_inspiration'][0]['published_at']=published
  snapshot.update(schema_version=2,window=window,rss_windows={'heydesigner':window,'awwwards':window});manifest.update(schema_version=2,window=window)
  manifest['sources']['heydesigner']['window']=window
  manifest['sources']['heydesigner']['candidates'][0]['published_at']=published
  manifest['sources']['awwwards']['window']=window
  manifest['sources']['designers']['people'][0]['posts'][0]['published_at']=published
  for row in ledger['selected']:row['source_sha256']=site.sha256(site.canonical(manifest))
  f.state['run']['design_contract_version']=2
  for file,value in ((f.run/'run.json',f.state['run']),(f.run/'workflow.json',f.state),(root/'config.json',snapshot),(root/'manifest.json',manifest),(root/'editorial.json',ledger)):
   f.write(file,value)
  f.create_audit();self.assertEqual(f.prepare()['status'],'prepared');f.check()
  payload=site.load_json(f.bundle/'payload.json')['issue'];self.assertEqual(payload['designers']['window'],window)
  changed=copy.deepcopy(f.issue);changed['designers']['window']['end']=published
  with self.assertRaises(site.ValidationError):site.validate_issue(changed,f.resources)
  changed=copy.deepcopy(f.issue);changed['design_inspiration'][0]['published_at']=window['end']
  manifest['sources']['heydesigner']['candidates'][0]['published_at']=window['end'];f.write(root/'manifest.json',manifest)
  with self.assertRaisesRegex(site.ValidationError,'outside collection window'):contract.evidence(changed,f.run)
 def test_recovered_posts_must_match_author_evidence_and_prior_publications(self):
  f=self.f;root=f.run/'design';snapshot=site.load_json(root/'config.json');manifest=site.load_json(root/'manifest.json')
  ledger=site.load_json(root/'editorial.json');previous=(datetime.fromisoformat(f.day).date()-timedelta(days=1)).isoformat()
  window={'start':previous+'T10:13:00+08:00','end':f.day+'T10:13:00+08:00','timezone':'Asia/Shanghai'}
  self.freeze_validation_time(window['end'])
  recovery={**window,'start':previous+'T08:14:00+08:00'}
  f.issue.update(design_contract_version=2);f.issue['designers']['window']=window
  person=f.issue['designers']['people'][0];person['window_start']=recovery['start']
  published=previous+'T09:50:00+08:00'
  person['posts'][0]['published_at']=published
  raw=manifest['sources']['designers']['people'][0];raw['window']=recovery;raw['posts'][0]['published_at']=published
  snapshot.update(schema_version=2,window=window,designer_windows={a['handle']:recovery for a in snapshot['config']['accounts']})
  manifest.update(schema_version=2,window=window)
  f.state['run']['design_contract_version']=2
  for row in ledger['selected']:row['source_sha256']=site.sha256(site.canonical(manifest))
  for file,value in ((f.run/'run.json',f.state['run']),(root/'config.json',snapshot),(root/'manifest.json',manifest),(root/'editorial.json',ledger)):
   f.write(file,value)
  site.validate_issue(f.issue,f.resources)
  contract.evidence(f.issue,f.run)
  person['window_start']=previous+'T07:00:00+08:00'
  with self.assertRaisesRegex(site.ValidationError,'differs from frozen evidence'):contract.evidence(f.issue,f.run)
  person['window_start']=recovery['start']
  snapshot['previous_designer_posts']=[person['posts'][0]['id']];f.write(root/'config.json',snapshot)
  with self.assertRaisesRegex(site.ValidationError,'Previously published'):contract.evidence(f.issue,f.run)
 def test_tampered_source_ledger_identity_date_and_asset_binding_rejected(self):
  self.f.create_audit()
  for change in ('source','ledger','identity','date','image'):
   with self.subTest(change=change):
    if change=='source':
     path=self.f.run/'design/manifest.json';old=path.read_bytes();value=site.load_json(path);value['sources']['designers']['status']='partial';self.f.write(path,value)
     with self.assertRaises(site.ValidationError):self.f.check()
     path.write_bytes(old)
    elif change=='ledger':
     path=self.f.run/'design/editorial.json';old=path.read_bytes();value=site.load_json(path);value['selected']=[];self.f.write(path,value)
     with self.assertRaises(site.ValidationError):self.f.check()
     path.write_bytes(old)
    else:
     issue=copy.deepcopy(self.f.issue);person=issue['designers']['people'][0]
     if change=='identity':person['handle']='wrong'
     if change=='date':person['posts'][0]['published_at']=issue['designers']['window']['end']
     if change=='image':person['posts'][0]['images'][0]['path']='assets/../outside.svg'
     with self.assertRaises(site.ValidationError):site.validate_issue(issue,self.f.resources)
 def test_late_awwwards_requires_evidence_of_first_appearance_and_keeps_award_time(self):
  import design_collect as design
  f=self.f;root=f.run/'design'
  frozen=site.load_json(root/'config.json');manifest=site.load_json(root/'manifest.json')
  ledger=site.load_json(root/'editorial.json')
  previous=(datetime.fromisoformat(f.day).date()-timedelta(days=1)).isoformat()
  bounds={'start':previous+'T08:14:00+08:00','end':f.day+'T10:13:00+08:00','timezone':'Asia/Shanghai'}
  award=previous+'T00:00:00+00:00';seen=f.day+'T02:13:44+00:00'
  award_link='https://www.awwwards.com/sites/fixture'
  item=f'<item><guid>fixture</guid><link>{award_link}</link><pubDate>{award}</pubDate></item>'
  current_feed=root/'rss/awwwards/feed.json'
  previous_feed=root/design.AWWWARDS_PREVIOUS_FEED
  f.write(current_feed,{'fetched_at':seen,'body':f'<rss><channel>{item}</channel></rss>'})
  past={'fetched_at':previous+'T00:26:00+00:00','body':'<rss><channel></channel></rss>'}
  f.write(previous_feed,past)
  f.issue.update(design_contract_version=2)
  f.issue['designers'].update(status='no_updates',people=[],window=bounds)
  f.state['run']['design_contract_version']=2;f.write(f.run/'run.json',f.state['run'])
  frozen.update(schema_version=2,window=bounds,rss_windows={s:bounds for s in design.RSS_SOURCES})
  f.write(root/'config.json',frozen)
  manifest.update(schema_version=2,window=bounds)
  manifest['sources']['designers'].update(status='no_updates',people=[])
  raw,=manifest['sources']['heydesigner']['candidates']
  identifier='awwwards:'+site.sha256(b'fixture')
  raw.update(id=identifier,source='awwwards',source_url=award_link,published_at=award,award_date=award,first_seen_at=seen)
  manifest['sources']['heydesigner'].update(candidates=[],window=bounds)
  manifest['sources']['awwwards'].update(candidates=[raw],window=bounds)
  added=manifest['source_files']=design.source_files(root)
  f.write(root/'manifest.json',manifest)
  row,=f.issue['design_inspiration']
  row.update(id=identifier,source={'id':'awwwards','url':award_link},published_at=award,award_date=award,first_seen_at=seen)
  ledger['selected']=[{'id':identifier,'url':raw['url'],'reason':'checked', 'source_sha256':site.sha256(site.canonical(manifest))}]
  f.write(root/'editorial.json',ledger)
  self.assertIn(previous_feed,contract.evidence(f.issue,f.run))

  # A previously seen award cannot use the late exception.
  past['body']=f'<rss><channel>{item}</channel></rss>'
  f.write(previous_feed,past)
  manifest['source_files']=design.source_files(root);f.write(root/'manifest.json',manifest)
  with self.assertRaisesRegex(site.ValidationError,'outside collection window'):
   contract.evidence(f.issue,f.run)

  # A prior failed lookup remains eligible, carrying the original first-seen time.
  past['failed_items']={award_link:past['fetched_at']}
  f.write(previous_feed,past)
  raw['first_seen_at']=row['first_seen_at']=past['fetched_at']
  manifest['source_files']=design.source_files(root)
  f.write(root/'manifest.json',manifest)
  ledger['selected'][0]['source_sha256']=site.sha256(site.canonical(manifest))
  f.write(root/'editorial.json',ledger)
  self.assertIn(previous_feed,contract.evidence(f.issue,f.run))

  raw['first_seen_at']=row['first_seen_at']=seen
  f.write(root/'manifest.json',manifest)
  with self.assertRaisesRegex(site.ValidationError,'differs from saved RSS evidence'):
   contract.evidence(f.issue,f.run)
  previous_feed.unlink()
  manifest['source_files']=added;f.write(root/'manifest.json',manifest)
  with self.assertRaisesRegex(site.ValidationError,'outside collection window'):
   contract.evidence(f.issue,f.run)

 def test_design_failures_can_prepare_core_and_empty_columns_have_no_selected_ledger(self):
  self.f.issue['designers'].update(status='failed',people=[]);self.f.issue['design_inspiration']=[]
  path=self.f.run/'design/manifest.json';m=site.load_json(path);m['sources']['designers']['status']='failed';self.f.write(path,m)
  path=self.f.run/'design/editorial.json';m=site.load_json(path);m['selected']=[];self.f.write(path,m)
  self.f.create_audit();self.f.prepare();self.f.check()
 def test_design_data_cannot_be_injected_into_legacy_run(self):
  self.f.state['run'].pop('design_contract_version');self.f.write(self.f.run/'run.json',self.f.state['run'])
  with self.assertRaisesRegex(site.ValidationError,'frozen'):contract.evidence(self.f.issue,self.f.run)
 def test_same_work_cannot_be_recommended_twice(self):
  self.f.issue['designers']['people'][0]['posts'][0]['work_urls']=[self.f.issue['design_inspiration'][0]['url']]
  with self.assertRaisesRegex(site.ValidationError,'twice'):site.validate_issue(self.f.issue,self.f.resources)

class DesignImageBindingRegressionTests(unittest.TestCase):
 setUp=DesignContractTests.setUp
 tearDown=DesignContractTests.tearDown
 def test_inspiration_cannot_use_unrelated_image_or_source_page(self):
  key='inspiration:heydesigner:fixture';self.f.index['items'][key]['asset_url']='https://unrelated.example/image.png';self.f.write(self.f.resources/'asset-index.json',self.f.index)
  with self.assertRaisesRegex(site.ValidationError,'source mismatch'):self.f.create_audit()
  self.f.index['items'][key]['asset_url']='https://image.example/inspiration.png';self.f.index['items'][key]['source_page']='https://unrelated.example/';self.f.write(self.f.resources/'asset-index.json',self.f.index)
  with self.assertRaisesRegex(site.ValidationError,'another work'):self.f.create_audit()

class MotionEvidenceRegressionTests(unittest.TestCase):
 setUp=DesignContractTests.setUp
 tearDown=DesignContractTests.tearDown
 def test_motion_needs_saved_source_link_and_byte_checked_verification(self):
  import design_collect as design
  url='https://video.example/source.mp4';path=self.f.run/'design/manifest.json';manifest=site.load_json(path)
  raw=manifest['sources']['designers']['people'][0]['posts'][0]
  raw['media']={'video':[{'media_url_https':'https://image.example/design.png','variants':[{'url':url,'content_type':'video/mp4'}]}]}
  self.f.write(path,manifest)
  proof=design.verify_motion(self.f.run,url,lambda actual,**options:{'body':b'\x00\x00\x00\x18ftypisomfixture','url':actual,'content_type':'video/mp4'})
  manifest=site.load_json(path)  # Media operations refresh the authoritative source inventory.
  self.f.issue['designers']['people'][0]['posts'][0]['media']=[{'kind':'video','url':url,'verified_at':proof['verified_at']}]
  ledger_path=self.f.run/'design/editorial.json';ledger=site.load_json(ledger_path)
  for row in ledger['selected']:row['source_sha256']=site.sha256(site.canonical(manifest))
  self.f.write(ledger_path,ledger)
  with self.assertRaisesRegex(site.ValidationError,'verification coverage'):self.f.create_audit()
  ledger['selected'][0]['media_checks']=[{'url':url,**proof['evidence']}];self.f.write(ledger_path,ledger)
  self.f.create_audit();self.f.prepare();self.f.check()
  (self.f.run/proof['evidence']['path']).write_text('{}')
  with self.assertRaisesRegex(site.ValidationError,'bytes changed'):self.f.check()

 def test_verified_x_video_poster_uses_original_post_without_a_direct_mp4(self):
  poster='https://pbs.twimg.com/amplify_video_thumb/100/img/cover.jpg'
  manifest_path=self.f.run/'design/manifest.json';manifest=site.load_json(manifest_path)
  raw=manifest['sources']['designers']['people'][0]['posts'][0]
  raw['media']={'video':[{'media_url_https':poster,'variants':[{'url':'https://video.twimg.com/amplify_video/100/clip.mp4','content_type':'video/mp4'}]}]}
  self.f.write(manifest_path,manifest)
  self.f.issue['designers']['people'][0]['posts'][0]['images'][0]['source_url']=poster
  self.f.index['items']['design:100:0']['asset_url']=poster
  self.f.write(self.f.resources/'asset-index.json',self.f.index)
  ledger_path=self.f.run/'design/editorial.json';ledger=site.load_json(ledger_path)
  for row in ledger['selected']:row['source_sha256']=site.sha256(site.canonical(manifest))
  self.f.write(ledger_path,ledger)
  self.f.state['run'].pop('people_posts_version',None)
  self.f.write(self.f.run/'run.json',self.f.state['run']);self.f.write(self.f.run/'workflow.json',self.f.state)
  with self.assertRaisesRegex(site.ValidationError,'source poster or source variant'):self.f.create_audit()
  self.f.state['run']['people_posts_version']=1
  for builder in self.f.issue['builders']:
   self.assertEqual(len(builder['publication']['posts']),1)
   builder['publication']['posts'][0]['paragraphs']=builder['paragraphs'].copy()
  self.f.write(self.f.run/'run.json',self.f.state['run']);self.f.write(self.f.run/'workflow.json',self.f.state)
  self.f.create_audit();self.f.prepare();self.f.check()

class EmbeddedMediaTests(unittest.TestCase):
 def test_quoted_and_reposted_media_retain_original_photos_and_motion(self):
  source={'media':{'photo':[{'media_url_https':'https://image.example/own.png'}]},
    'quoted':{'media':{'video':[{'media_url_https':'https://image.example/quote.png','variants':[{'content_type':'video/mp4','url':'https://video.example/quote.mp4'}]}]}},
    'retweeted_tweet':{'media':{'photo':[{'media_url_https':'https://image.example/repost.png'}]}}}
  images,motions=contract.source_media(source)
  self.assertEqual(set(images),{'https://image.example/own.png','https://image.example/quote.png','https://image.example/repost.png'})
  self.assertEqual(motions,[{'https://video.example/quote.mp4'}])
