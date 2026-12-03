"""Fixed offline responses; never reads keychain, accounts, feed or billing."""
import copy
from datetime import datetime,timezone
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import daily_site as site
import design_collect as design
import public_fetch as net

ACCOUNTS=[{'name':'Fixture '+str(i),'handle':'fixture'+str(i)} for i in range(5)]
def config(enabled=True):return {'schema_version':1,'enabled':enabled,'accounts':copy.deepcopy(ACCOUNTS),'credential':None,'rss':{'heydesigner':'https://heydesigner.com/rss.xml','awwwards':'https://www.awwwards.com/feed/'},'initial_lookback_days':1}
def post(handle='fixture0',id='100',time='2026-11-24T08:00:00Z',**extra):return {'tweet_id':id,'created_at':time,'text':'A source-based interaction detail','author':{'screen_name':handle},**extra}
def envelope(handle,rows,cursor=None,**extra):return {'outputs':[{'data':{'user':{'profile':handle},'timeline':rows,'next_cursor':cursor,**extra}}]}
class DesignCollectionTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.project=Path(self.temp.name);self.run=self.project/'data/runs/2026-11-25/fixture';self.run.mkdir(parents=True)
  design.save(self.project/'.daily-news/design-sources.json',config());self.snapshot=design.freeze(self.project,self.run,'2026-11-25')
 def tearDown(self):self.temp.cleanup()
 def test_fair_pagination_exact_day_pinned_duplicate_and_no_updates(self):
  calls=[]
  def request(root,endpoint,params,key):
   h=params['screen_name'];calls.append((h,params.get('cursor')))
   if params.get('cursor'):return envelope(h,[post(h,'2','2026-11-23T15:59:59Z')])
   if h=='fixture0':return envelope(h,[post(h,'0','2026-11-24T16:00:00Z'),post(h,'1','2026-11-23T16:00:00Z'),post(h,'1','2026-11-23T16:00:00Z')],'next',pinned=post(h,'9','2025-01-01T00:00:00Z'))
   return envelope(h,[])
  result=design.designers(self.run/'design',self.snapshot,'fixture',request)
  self.assertEqual([h for h,c in calls[:5]],[a['handle'] for a in ACCOUNTS]);self.assertEqual(len(calls),6)
  self.assertEqual(result['status'],'success');person=result['people'][0]
  self.assertEqual([p['id'] for p in person['posts']],['1']);self.assertEqual(len(person['pinned']),1);self.assertEqual(person['coverage'],'covered')
  self.assertEqual(result['people'][1]['status'],'no_updates')
 def test_repeated_cursor_unordered_missing_author_and_missing_end_are_not_coverage(self):
  for failure in ('cursor','order','identity','missing_end'):
   count={}
   def request(root,endpoint,params,key):
    h=params['screen_name'];count[h]=count.get(h,0)+1
    if failure=='order':return envelope(h,[post(h,'1','2026-11-24T08:00:00Z'),post(h,'2','2026-11-24T09:00:00Z')],'c')
    if failure=='identity':return envelope(h,[post('wrong')])
    if failure=='missing_end':
     v=envelope(h,[]);del v['outputs'][0]['data']['next_cursor'];return v
    return envelope(h,[post(h,str(count[h]),'2026-11-24T08:00:00Z')],'c')
   result=design.designers(self.run/'design',self.snapshot,'fixture',request)
   self.assertIn(result['status'],('failed','partial'));self.assertTrue(all(p['coverage']=='uncovered' for p in result['people']));self.assertLessEqual(max(count.values()),2)
 def test_request_success_unknown_cost_and_timeout_are_not_replayed(self):
  calls=[]
  def transport(url,**kwargs):calls.append(url);return {'body':site.canonical(envelope('fixture0',[])),'request_id':'fixed'}
  first=design.api_request(self.run/'design','user-post-tweet',{'screen_name':'fixture0'},'never-log-this-key',transport)
  self.assertEqual(design.api_request(self.run/'design','user-post-tweet',{'screen_name':'fixture0'},'never-log-this-key',transport),first)
  self.assertEqual(len(calls),1);cost=next(iter(design.costs(self.run/'design')['days'].values()));self.assertEqual(cost['unknown_cost_calls'],1)
  def timeout(*args,**kwargs):calls.append('timeout');raise TimeoutError('secret must not enter logs')
  with self.assertRaises(site.ValidationError):design.api_request(self.run/'design','user-post-tweet',{'screen_name':'fixture1'},'never-log-this-key',timeout)
  with self.assertRaises(site.ValidationError):design.api_request(self.run/'design','user-post-tweet',{'screen_name':'fixture1'},'never-log-this-key',transport)
  self.assertEqual(len(calls),2)
  records=''.join(p.read_text() for p in (self.run/'design/requests').glob('*'));self.assertNotIn('never-log-this-key',records);self.assertNotIn('secret must',records)
 def test_known_fees_use_receipt_and_utc_day(self):
  def transport(*a,**k):return {'body':site.canonical({'outputs':[{'data':{}}],'billing':{'cost_usd':0.001}})}
  design.api_request(self.run/'design','tweet-detail',{'tweet_id':'1'},'fixture',transport)
  record=site.load_json(next((self.run/'design/requests').glob('*')));self.assertEqual(record['utc_billing_day'],record['requested_at'][:10]);self.assertEqual(record['cost_usd'],.001)
 def test_timeline_transient_failure_retries_once_and_keeps_both_receipts(self):
  calls=[]
  def transport(url,**kwargs):
   calls.append(url)
   if len(calls)==1:raise TimeoutError('do not record network details')
   return {'body':site.canonical(envelope('fixture0',[]))}
  root=self.run/'design';params={'screen_name':'fixture0'}
  with patch('time.sleep'):
   response=design.api_request(root,'user-post-tweet',params,'fixture',transport,retry_transient=True)
   self.assertEqual(design.api_request(root,'user-post-tweet',params,'fixture',transport,retry_transient=True),response)
  self.assertEqual(len(calls),2)
  states=sorted(site.load_json(p)['state'] for p in (root/'requests').glob('*.json'))
  self.assertEqual(states,['success','unknown'])
 def test_auth_error_and_uncertain_pending_request_are_not_retried(self):
  calls=[]
  def denied(*a,**k):
   calls.append(1)
   raise net.FetchError('denied',403)
  for _ in range(2):
   with self.assertRaises(site.ValidationError):
    design.api_request(self.run/'design','user-post-tweet',{'screen_name':'fixture0'},'fixture',denied,retry_transient=True)
  self.assertEqual(calls,[1])
 def test_rss_original_resolution_late_indexing_and_reuse(self):
  feed=b'<rss><channel><item><guid>late-item</guid><title>Interaction</title><link>https://www.awwwards.com/sites/fixture</link><description><![CDATA[<img src="https://cover.example/feed.png">]]></description><pubDate>Mon, 23 Nov 2026 00:00:00 GMT</pubDate></item></channel></rss>';calls=[]
  def transport(url,**kwargs):
   calls.append(url)
   if url.startswith('http:'):
    self.assertTrue(kwargs.get('allow_http'))
    url='https://fixture.example/'
   if '/sites/' in url:
    body=(b'<a class href="/unrelated">More</a><a class="visit-site">Visit Site</a>'
          b'<a class="visit-site" href="http://fixture.example/">Visit Site</a><img src="cover.png">')
    url += '/'
   else:
    body=feed if url.endswith('/feed/') else b'<html><img src="http://[invalid/"></html>'
   return {'body':body,'url':url,'content_type':'application/rss+xml' if url.endswith('/feed/') else 'text/html'}
  result=design.rss(self.run/'design','awwwards','https://www.awwwards.com/feed/',{'seen':['previous'],'since':'2026-11-24T00:00:00Z'},'2026-11-24T00:00:00Z',transport)
  self.assertEqual(result['status'],'success');self.assertEqual(result['candidates'][0]['url'],'https://fixture.example/');self.assertNotEqual(result['candidates'][0]['published_at'],result['candidates'][0]['first_seen_at']);self.assertEqual(len(calls),3)
  self.assertEqual(set(result['candidates'][0]['image_urls']),{'https://cover.example/feed.png','https://www.awwwards.com/sites/fixture/cover.png'})
  again=design.rss(self.run/'design','awwwards','https://www.awwwards.com/feed/',{'seen':['previous']},'2026-11-24T00:00:00Z',transport);self.assertEqual(len(calls),3)
  self.assertEqual(again['candidates'],result['candidates'])
 def test_heydesigner_uses_only_editorial_links_from_the_rss_edition(self):
  feed_url='https://heydesigner.com/rss.xml'
  issue_url='https://heydesigner.com/2026-11-24/'
  original='http://fixture.example/primary'
  other='https://fixture.example/secondary'
  feed=f'<rss><channel><item><guid>edition</guid><title>First link</title><link>{issue_url}</link><pubDate>Tue, 24 Nov 2026 14:35:00 GMT</pubDate></item></channel></rss>'
  issue_page='''<article><time datetime="2026-11-24T14:35:00Z"></time>
    <img src="/newsletter-logo.png">
    <a class="link-title" rel="sponsored" href="https://fixture.example/ad">Sponsor</a>
    <a class="link-title" href="https://[invalid/">Broken link</a>
    <a class="link-title" href="http://fixture.example/primary?utm_source=heydesigner.com">Original title</a>
    <a class="link-title" href="https://fixture.example/secondary">Second work</a>
    <a class="nav" href="https://fixture.example/navigation">Navigation</a></article>
    <article><time datetime="2026-11-23T13:26:00Z"></time>
    <a class="link-title" href="https://fixture.example/old">Previous edition</a></article>'''
  bodies={feed_url:feed,issue_url:issue_page,original:'<img src="/work.png">'}
  calls=[]
  def transport(url, **kwargs):
   calls.append(url)
   if url == original:
    self.assertTrue(kwargs.get('allow_http'))
   if url==other:raise net.FetchError('HTTP request failed', 503)
   return {'body':bodies[url].encode(),'url':url,'content_type':'text/html'}
  root=self.run/'design'
  bounds={'start':'2026-11-24T08:00:00+08:00','end':'2026-11-25T08:00:00+08:00'}
  result=design.rss(root,'heydesigner',feed_url,{},bounds['start'],transport,window=bounds)
  self.assertEqual(calls,[feed_url,issue_url,original,other])
  self.assertEqual(result['status'],'partial')
  self.assertEqual(result['seen'],[])
  self.assertEqual(len(result['failures']),2)
  self.assertEqual(len(result['candidates']),1)
  row=result['candidates'][0]
  self.assertEqual((row['title'],row['source_url'],row['url']),('Original title',issue_url,original))
  self.assertEqual(row['published_at'],'2026-11-24T14:35:00+00:00')
  self.assertEqual(row['image_urls'],['http://fixture.example/work.png'])
 def test_malformed_rss_item_preserves_neighbors_and_prior_ids(self):
  root = self.run/'design'
  feed_url = config()['rss']['awwwards']
  original = 'https://fixture.example/work'
  old = 'https://fixture.example/old'
  broken = '<item><title>Missing identity</title></item>'
  saved = {'url':feed_url,'fetched_at':'2026-11-24T01:00:00Z',
           'body':f'<rss><channel>{broken}<item><guid> </guid><link>{old}</link></item></channel></rss>'}
  design.save(root/design.AWWWARDS_PREVIOUS_FEED, saved)
  bounds = {'start':'2026-11-24T09:00:00+08:00','end':'2026-11-25T09:00:00+08:00'}
  body = (f'<rss><channel>{broken}<item><guid> </guid><link>{original}</link><title>Valid work</title>'
          '<pubDate>Tue, 24 Nov 2026 03:00:00 GMT</pubDate></item></channel></rss>')
  def transport(url, **kwargs):
   return {'url':url,'body':body.encode() if url == feed_url else b'<html></html>','content_type':'text/html'}
  self.assertEqual(design.awwwards_baseline(root,bounds['end']),({old},{}))
  result = design.rss(root,'awwwards',feed_url,{},bounds['start'],transport,window=bounds)
  self.assertEqual(result['status'],'partial')
  self.assertEqual([row['url'] for row in result['candidates']],[original])
  self.assertEqual(len(result['failures']),1)
 def test_missing_credentials_do_not_prevent_independent_rss(self):
  def transport(url,**kwargs):return {'body':b'<rss><channel></channel></rss>','url':url,'content_type':'application/rss+xml'}
  result=design.collect(self.run,key_loader=lambda ref:None,transport=transport)
  self.assertEqual(result['sources']['designers']['status'],'not_configured');self.assertEqual(result['sources']['awwwards']['status'],'no_updates')
 def test_configuration_is_frozen_and_secrets_and_other_sources_rejected(self):
  design.save(self.project/'.daily-news/design-sources.json',config(False));self.assertTrue(site.load_json(self.run/'design/config.json')['config']['enabled'])
  c=config();c['api_key']='do not store';design.save(self.project/'.daily-news/design-sources.json',c)
  with self.assertRaises(site.ValidationError):design.freeze(self.project,self.run,'2026-11-25')
 def test_selected_full_text_prefers_note_over_preview(self):
  row=post(text='short',note_tweet={'text':'complete full source text'})
  self.assertEqual(design.normalize_post(row,'fixture0')['text'],'complete full source text')
 def test_null_screen_name_requires_matching_verified_timeline_user_id(self):
  def request(root,endpoint,params,key):
   h=params['screen_name'];value=envelope(h,[post(h,author={'screen_name':None,'rest_id':'123'})])
   value['outputs'][0]['data']['user'].update(id='123')
   return value
  result=design.designers(self.run/'design',self.snapshot,'fixture',request)
  self.assertEqual(result['status'],'success');self.assertEqual(result['people'][0]['posts'][0]['author']['screen_name'],'fixture0')
  for user in ({'profile':'fixture0','id':'999'},{'profile':'wrong','id':'123'}):
   with self.assertRaises(site.ValidationError):design.normalize_post(post(author={'screen_name':None,'rest_id':'123'}),'fixture0',user)
 def test_malformed_or_unordered_page_keeps_verified_posts_without_claiming_coverage(self):
  for tail in ({'tweet_id':None,'created_at':None,'text':None,'author':{'screen_name':None,'rest_id':None}},post(id='101',time='2026-11-24T09:00:00Z')):
   result=design.designers(self.run/'design',self.snapshot,'fixture',lambda root,endpoint,params,key:envelope(params['screen_name'],[post(params['screen_name']),{**tail,'author':tail.get('author',{}) if tail.get('tweet_id') is None else {'screen_name':params['screen_name']}}]))
   self.assertEqual(result['status'],'partial');person=result['people'][0]
   self.assertEqual(person['posts'][0]['id'],'100');self.assertEqual(person['coverage'],'uncovered');self.assertEqual(person['status'],'partial')
 def test_unordered_page_with_bad_row_continues_to_find_later_valid_post(self):
  calls=[]
  def request(root,endpoint,params,key):
   handle,cursor=params['screen_name'],params.get('cursor')
   calls.append((handle,cursor))
   if handle!='fixture0':return envelope(handle,[])
   if cursor:return envelope(handle,[post(handle,'104','2026-11-24T07:00:00Z'),post(handle,'102','2026-11-23T15:59:00Z')])
   return envelope(handle,[post(handle,'101','2026-11-23T15:00:00Z'),post(handle),post('wrong','103')],'more')
  result=design.designers(self.run/'design',self.snapshot,'fixture',request)
  self.assertEqual(calls,[(account['handle'],None) for account in ACCOUNTS]+[('fixture0','more')])
  person=result['people'][0]
  self.assertEqual([row['id'] for row in person['posts']],['100','104'])
  self.assertEqual(person['coverage'],'uncovered')
  self.assertEqual(person['status'],'partial')
  self.assertTrue(person['pages'][0]['invalid_rows'])
 def test_consecutive_bad_pages_with_new_cursors_do_not_hide_a_valid_page(self):
  def request(root,endpoint,params,key):
   handle,cursor=params['screen_name'],params.get('cursor')
   if handle!='fixture0':return envelope(handle,[])
   if not cursor:return envelope(handle,[post('wrong','100')],'second')
   if cursor=='second':return envelope(handle,[],'third')
   return envelope(handle,[post(handle,'103')])
  person=design.designers(self.run/'design',self.snapshot,'fixture',request)['people'][0]
  self.assertEqual([page['cursor'] for page in person['pages']],[None,'second','third'])
  self.assertEqual([row['id'] for row in person['posts']],['103'])
  self.assertEqual(person['coverage'],'uncovered')
 def test_retry_keeps_previously_successful_rss_branches_in_final_manifest(self):
  design.save(self.run/'design/manifest.json',{'sources':{'designers':{'status':'partial'},'heydesigner':{'status':'no_updates','candidates':[]},'awwwards':{'status':'success','candidates':[]}}})
  result=design.collect(self.run,key_loader=lambda ref:'fixture',request=lambda root,endpoint,params,key:envelope(params['screen_name'],[]),transport=lambda *a,**k:self.fail('Successful RSS must be reused'))
  self.assertEqual(set(result['sources']),{'designers','heydesigner','awwwards'})
  self.assertEqual(result['sources']['awwwards']['status'],'success')

 def test_new_rss_windows_resume_each_feed_and_use_the_original_publication_time(self):
  self.rolling_config()
  previous='2026-11-24'; cutoff=previous+'T08:10:00+08:00'
  design.save(self.run.parent.parent/previous/'prior/design/manifest.json',{
   'schema_version':2,'date':previous,'sources':{
    'heydesigner':{'status':'no_updates','window':{'end':cutoff}},
    'awwwards':{'status':'partial','window':{'end':cutoff}}}})
  entries=[('before','2026-11-24T00:09:59Z'),('at-start','2026-11-24T00:10:00Z'),
           ('inside-both','2026-11-24T00:30:00Z'),('at-end','2026-11-25T00:30:00Z')]
  items=''.join(f'<item><guid>{name}</guid><title>{name}</title><link>https://work.example/{name}</link><pubDate>{time}</pubDate></item>' for name,time in entries)
  def transport(url,**kwargs):
   if url in config()['rss'].values():
    return {'body':f'<rss><channel>{items}</channel></rss>'.encode(),'url':url,'content_type':'application/rss+xml'}
   return {'body':b'<html></html>','url':url,'content_type':'text/html'}
  with patch.object(design,'now',return_value='2026-11-25T00:30:00+00:00'):
   result=design.collect(self.run,key_loader=lambda ref:None,transport=transport)
  hey=result['sources']['heydesigner']; awards=result['sources']['awwwards']
  self.assertEqual(hey['window'],{'start':cutoff,'end':result['window']['end'],'timezone':'Asia/Shanghai'})
  self.assertEqual(awards['window']['start'],previous+'T08:30:00+08:00')
  self.assertEqual([row['title'] for row in hey['candidates']],['at-start','inside-both'])
  self.assertEqual([row['title'] for row in awards['candidates']],['inside-both'])
  self.assertNotIn(site.sha256(b'at-end'),hey['seen'])
  with patch.object(design,'now',return_value='2026-11-25T04:00:00+00:00'):
   resumed=design.collect(self.run,key_loader=lambda ref:None,transport=lambda *a,**k:self.fail('Completed feed fetched again'))
  self.assertEqual(resumed['sources']['heydesigner'],hey)
  self.assertEqual(resumed['sources']['awwwards'],awards)

 def test_awwwards_includes_late_first_appearance_without_repeating_previous_items(self):
  feed_url=config()['rss']['awwwards']
  previous=self.run.parent.parent/'2026-11-24/prior/design'
  cutoff='2026-11-24T08:14:00+08:00'
  read_at='2026-11-24T00:26:00+00:00'
  old_date='2026-11-24T00:00:00Z'
  def feed(rows):
   items=''.join(f'<item><guid>{guid}</guid><title>{guid}</title><link>https://work.example/{page}</link><pubDate>{date}</pubDate></item>' for guid,page,date in rows)
   return '<rss><channel>'+items+'</channel></rss>'
  completed_date='2026-11-24T03:30:00Z'
  prior={'url':feed_url,'body':feed([('old-guid','same-work',old_date),('retry','retry-work',old_date),
                                   ('completed','completed-work',completed_date)]),'fetched_at':read_at}
  design.save(previous/'rss/awwwards/feed.json',prior)
  design.save(previous/'manifest.json',{'schema_version':2,'date':'2026-11-24',
    'sources':{'awwwards':{'status':'partial','checked_at':read_at,'seen':[],
                          'candidates':[{'id':'awwwards:'+site.sha256(b'completed'),'source_url':'https://work.example/completed-work',
                                         'work_id':'https://work.example/completed-work'}],
                          'failures':[{'id':'retry','error_type':'FetchError'}],
                          'window':{'end':cutoff}}},'source_files':design.source_files(previous)})
  self.rolling_config()
  current_rows=[('late','late',old_date),('changed-guid','same-work',old_date),('retry','retry-work',old_date),
                ('changed-completed-guid','completed-work',completed_date),
                ('normal','normal','2026-11-24T03:00:00Z'),
                ('future','future','2026-11-25T02:13:00Z')]
  def transport(url,**kwargs):
   self.assertNotEqual(url,'https://work.example/completed-work','Completed award fetched again')
   if url == feed_url:
    return {'body':feed(current_rows).encode(),'url':url,'content_type':'application/rss+xml'}
   if url == config()['rss']['heydesigner']:
    return {'body':feed([row for row in current_rows if row[1] != 'completed-work']).encode(),
            'url':url,'content_type':'application/rss+xml'}
   return {'body':b'<html></html>','url':url,'content_type':'text/html'}
  with patch.object(design,'now',return_value='2026-11-25T02:13:00+00:00'):
   result=design.collect(self.run,key_loader=lambda ref:None,transport=transport)
  awards=result['sources']['awwwards']
  self.assertEqual(awards['window']['start'],'2026-11-24T10:13:00+08:00')
  self.assertEqual([row['title'] for row in awards['candidates']],['late','retry','normal'])
  self.assertEqual(awards['candidates'][0]['published_at'],'2026-11-24T00:00:00+00:00')
  self.assertEqual(awards['candidates'][0]['first_seen_at'],'2026-11-25T02:13:00+00:00')
  self.assertEqual(awards['candidates'][1]['first_seen_at'],read_at)
  self.assertEqual(awards['candidates'][1]['fetched_at'],'2026-11-25T02:13:00+00:00')
  self.assertEqual(site.load_json(self.run/'design'/design.AWWWARDS_PREVIOUS_FEED),{**prior,'failed_items':{'retry':read_at}})
  self.assertTrue(any(row['path']=='design/rss/awwwards/previous-feed.json' for row in result['source_files']))
  self.assertEqual([row['title'] for row in result['sources']['heydesigner']['candidates']],['normal'])
  resumed=design.collect(self.run,key_loader=lambda ref:None,transport=lambda *a,**k:self.fail('Completed feed fetched again'))
  self.assertEqual(resumed['sources']['awwwards'],awards)

 def rolling_config(self):
  design.save(self.project/'.daily-news/design-sources.json',{**config(),'designer_window':'rolling'})
  with patch.object(design,'now',return_value='2026-11-25T00:00:00+00:00'):
   return design.freeze(self.project,self.run,'2026-11-25')

 def previous_cutoff(self,day,time,status):
  path=self.run.parent.parent/day/'previous/design/manifest.json'
  design.save(path,{'schema_version':2,'date':day,'window':{'end':time},'sources':{'designers':{
   'status':status,'people':[{**row,'coverage':'covered' if status=='success' else 'uncovered'} for row in ACCOUNTS]}}})

 def test_rolling_window_connects_successful_cutoff_and_freezes_before_provider_calls(self):
  self.assertNotIn('window',self.rolling_config())
  self.previous_cutoff('2026-11-24','2026-11-24T08:10:00+08:00','success')
  def request(root,endpoint,params,key):
   saved=site.load_json(self.run/'design/config.json')['window']
   self.assertEqual(saved['end'],'2026-11-25T08:30:00+08:00')
   h=params['screen_name']
   return envelope(h,[post(h,'8','2026-11-25T00:30:00Z'),post(h,'7','2026-11-25T00:29:59Z'),
                      post(h,'6','2026-11-24T00:10:00Z'),post(h,'5','2026-11-24T00:09:59Z')])
  def feeds(url,**kwargs):return {'body':b'<rss><channel></channel></rss>','url':url,'content_type':'application/rss+xml'}
  with patch.object(design,'now',return_value='2026-11-25T00:30:00.935+00:00'):
   result=design.collect(self.run,key_loader=lambda ref:'fixture',request=request,transport=feeds)
  self.assertEqual(result['schema_version'],2)
  self.assertEqual(result['window']['start'],'2026-11-24T08:10:00+08:00')
  self.assertEqual([row['id'] for row in result['sources']['designers']['people'][0]['posts']],['7','6'])
  with patch.object(design,'now',return_value='2026-11-25T08:00:00+00:00'):
   resumed=design.collect(self.run,request=lambda *args:self.fail('Existing pages must be reused'),transport=feeds)
  self.assertEqual(resumed['window'],result['window'])

 def test_rolling_window_falls_back_to_last_24_hours_after_gap_or_incomplete_day(self):
  snapshot=self.rolling_config()
  self.previous_cutoff('2026-11-23','2026-11-23T01:00:00+08:00','success')
  with patch.object(design,'now',return_value='2026-11-25T00:30:00+00:00'):
   self.assertEqual(design.rolling_window(self.run,snapshot)['start'],'2026-11-24T08:30:00+08:00')
   self.previous_cutoff('2026-11-24','2026-11-24T08:10:00+08:00','partial')
   self.assertEqual(design.rolling_window(self.run,snapshot)['start'],'2026-11-24T08:30:00+08:00')
 def test_per_author_recovery_keeps_older_gap_and_current_cutoff(self):
  snapshot=self.rolling_config()
  previous=self.run.parent.parent/'2026-11-24/run-previous'
  bounds={'start':'2026-11-23T08:00:00+08:00','end':'2026-11-24T08:14:00+08:00','timezone':'Asia/Shanghai'}
  people=[{**account,'coverage':'uncovered' if i==0 else 'covered'} for i,account in enumerate(ACCOUNTS)]
  design.save(previous/'design/manifest.json',{'schema_version':2,'date':'2026-11-24','window':bounds,'sources':{'designers':{'status':'partial','people':people}}})
  bounds_now={**bounds,'start':'2026-11-24T10:13:17+08:00','end':'2026-11-25T10:13:17+08:00'}
  snapshot['window']=bounds_now
  snapshot['designer_windows']=design.designer_windows(self.run,snapshot)
  self.assertEqual(snapshot['designer_windows']['fixture0']['start'],bounds['start'])
  self.assertTrue(all(w['end']==bounds_now['end'] for w in snapshot['designer_windows'].values()))
  def request(root,endpoint,params,key):
   h=params['screen_name']
   return envelope(h,[post(h,'88','2026-11-23T17:10:56Z')]) if h=='fixture0' else envelope(h,[])
  result=design.designers(self.run/'design',snapshot,'fixture',request)
  self.assertEqual([p['id'] for p in result['people'][0]['posts']],['88'])
 def test_prior_seen_posts_require_matching_verified_revision_and_origin(self):
  snapshot=self.rolling_config()
  day='2026-11-24';root=self.run.parent.parent/day/'revision-fixture'/'data-update'
  origin='https://brief.example'
  snapshot['config']['designer_recovery_origin']=origin
  snapshot['designer_windows']={a['handle']:{'start':day+'T08:00:00+08:00'} for a in ACCOUNTS}
  issue={'date':day,'designers':{'people':[{'posts':[{'id':'88'}]}]}}
  payload={'issue':issue,'assets':[]}
  binding={'date':day,'issue_sha256':site.sha256(site.canonical(issue)),'payload_sha256':site.sha256(site.canonical(payload))}
  receipt={**binding,'schema_version':1,'status':'submitted','revision':2,'site_url':origin,'submitted_at':day+'T08:00:00Z'}
  design.save(root/'packaging.json',binding);design.save(root/'payload.json',payload)
  self.assertEqual(design.previous_designer_posts(self.run,snapshot),[])
  design.save(root/'receipt.json',receipt)
  self.assertEqual(design.previous_designer_posts(self.run,snapshot),['88'])
  design.save(root/'receipt.json',{**receipt,'site_url':'https://other.example'})
  self.assertEqual(design.previous_designer_posts(self.run,snapshot),[])
  checked={**receipt,'status':'unchanged','verification':'readback-only','verified_at':day+'T08:05:00Z'}
  design.save(root/'reconciled-receipt.json',checked)
  self.assertEqual(design.previous_designer_posts(self.run,snapshot),['88'])
  design.save(root/'receipt.json',receipt)
  issue['designers']['people'][0]['posts'][0]['id']='99';design.save(root/'payload.json',payload)
  self.assertEqual(design.previous_designer_posts(self.run,snapshot),[])

class PublicFetchTests(unittest.TestCase):
 def resolve(self,host,port,**kwargs):return [(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))]
 def test_block_private_destinations_and_mixed_dns(self):
  for address in ('127.0.0.1','10.0.0.1','169.254.169.254','::1','::ffff:127.0.0.1','100.64.0.1'):
   with self.assertRaises(site.ValidationError):net.public_address('https://public.example/',lambda *a,**k:[(2,1,6,'',(address,443))])
  for url in ('http://public.example/','https://public.example:444/','https://user:password@public.example/'):
   with self.assertRaises(site.ValidationError):net.public_address(url,self.resolve)
 def test_each_redirect_is_checked_and_response_size_bounded(self):
  responses=[]
  class Response:
   def __init__(self,status,headers,body=b''):self.status=status;self.headers=headers;self.body=body
   def getheader(self,k):return self.headers.get(k)
   def read(self,n):result=self.body[:n];self.body=self.body[n:];return result
  class Connection:
   sock=None
   def __init__(self,host,address,timeout):self.host=host
   def request(self,*a,**k):pass
   def getresponse(self):return responses.pop(0)
   def close(self):pass
  def resolver(host,*a,**k):return [(2,1,6,'',('127.0.0.1' if host=='localhost' else '93.184.216.34',443))]
  responses.append(Response(302,{'Location':'https://localhost/'}))
  with self.assertRaises(site.ValidationError):net.fetch('https://public.example/',resolver=resolver,connection=Connection)
  responses.append(Response(200,{},b'12345'))
  with self.assertRaisesRegex(site.ValidationError,'size'):net.fetch('https://public.example/',limit=4,resolver=resolver,connection=Connection)
  responses.append(Response(302,{'Location':'https://public.example/two'}))
  with self.assertRaisesRegex(site.ValidationError,'Authenticated'):net.fetch('https://public.example/',body=b'{}',headers={'Authorization':'Bearer fixture'},resolver=resolver,connection=Connection)
  resolved=[]
  def resolve_port(host,port,**kwargs):
   resolved.append((host,port))
   return resolver(host,port,**kwargs)
  responses.extend([Response(301,{'Location':'https://public.example/final'}),Response(200,{},b'work')])
  with patch.object(net,'PinnedHTTP',Connection):
   result=net.fetch('http://public.example/',allow_http=True,resolver=resolve_port,connection=Connection)
  self.assertEqual((result['url'],result['body']),('https://public.example/final',b'work'))
  self.assertEqual(resolved,[('public.example',80),('public.example',443)])
  for options in ({'body':b'{}'},{'headers':{'Cookie':'fixture'}}):
   with self.assertRaises(site.ValidationError):
    net.fetch('http://public.example/',allow_http=True,resolver=resolve_port,**options)
  responses.append(Response(302,{'Location':'http://localhost/'}))
  with self.assertRaisesRegex(site.ValidationError,'Non-public destination'):
   net.fetch('https://public.example/',allow_http=True,resolver=resolve_port,connection=Connection)

class ReviewRegressionTests(unittest.TestCase):
 setUp=DesignCollectionTests.setUp
 tearDown=DesignCollectionTests.tearDown
 def test_new_cursors_cannot_disguise_same_page_and_account_counters(self):
  counts={}
  def request(root,endpoint,params,key):
   handle=params['screen_name'];counts[handle]=counts.get(handle,0)+1
   self.assertLessEqual(counts[handle],2,'Unbounded repeated pages')
   row=post(handle);row['author']['followers_count']=counts[handle]
   return envelope(handle,[row],str(counts[handle]))
  result=design.designers(self.run/'design',self.snapshot,'fixture',request)
  self.assertEqual(result['status'],'partial');self.assertTrue(all(p['coverage']=='uncovered' for p in result['people']))
  self.assertEqual(list(counts.values()),[2]*5)
 def test_rss_incomplete_http_response_isolated_from_other_sources(self):
  import http.client
  def transport(url,**kwargs):
   if 'heydesigner' in url:raise http.client.IncompleteRead(b'partial')
   return {'body':b'<rss><channel></channel></rss>','url':url,'content_type':'application/rss+xml'}
  result=design.collect(self.run,key_loader=lambda ref:None,transport=transport)
  self.assertEqual(result['sources']['heydesigner']['status'],'failed');self.assertEqual(result['sources']['awwwards']['status'],'no_updates')
 def test_detail_costs_and_unknown_request_appear_in_manifest_without_replay(self):
  self.snapshot['config']['credential']={'kind':'macos-keychain','service':'fixture','account':'fixture'};design.save(self.run/'design/config.json',self.snapshot)
  design.save(self.run/'design/manifest.json',{'schema_version':1,'date':'2026-11-25','sources':{},'costs':{},'source_files':[]})
  calls=[]
  def transport(url,**kwargs):calls.append(url);return {'body':site.canonical({'outputs':[{'data':post(id='123')}],'billing':{'cost_usd':.001}})}
  def request(root,endpoint,parameters,key):return design.api_request(root,endpoint,parameters,key,transport)
  design.detail(self.run,'123',key_loader=lambda ref:'fixture',request=request)
  manifest=site.load_json(self.run/'design/manifest.json');day=next(iter(manifest['costs']['days'].values()))
  self.assertEqual(day['known_usd'],.001);self.assertEqual(day['calls'],1);self.assertEqual(len(manifest['source_files']),1)
  design.detail(self.run,'123',key_loader=lambda ref:'fixture',request=request);self.assertEqual(len(calls),1)
  def uncertain(root,endpoint,parameters,key):
   def timeout(*a,**k):raise TimeoutError()
   return design.api_request(root,endpoint,parameters,key,timeout)
  with self.assertRaises(site.ValidationError):design.detail(self.run,'124',key_loader=lambda ref:'fixture',request=uncertain)
  day=next(iter(site.load_json(self.run/'design/manifest.json')['costs']['days'].values()));self.assertEqual(day['calls'],2);self.assertEqual(day['pending_or_unknown'],1)
 def test_same_work_is_marked_duplicate_across_feeds_and_changed_guid_next_day(self):
  def transport(url,**kwargs):
   feed=b'<rss><channel><item><guid>one</guid><title>Site</title><link>https://work.example/</link><pubDate>Tue, 24 Nov 2026 08:00:00 GMT</pubDate></item></channel></rss>'
   return {'body':feed if url.endswith(('/feed/','rss.xml')) else b'<html><img src="https://image.example/work.png"></html>','url':url,'content_type':'application/rss+xml' if url.endswith(('/feed/','rss.xml')) else 'text/html'}
  result=design.collect(self.run,key_loader=lambda ref:None,transport=transport)
  self.assertIsNone(result['sources']['heydesigner']['candidates'][0]['duplicate_of']);self.assertTrue(result['sources']['awwwards']['candidates'][0]['duplicate_of'])
  next_run=self.project/'data/runs/2026-11-26/fixture';next_run.mkdir(parents=True);design.freeze(self.project,next_run,'2026-11-26')
  def changed(url,**kwargs):
   response=transport(url,**kwargs);response['body']=response['body'].replace(b'<guid>one</guid>',b'<guid>two</guid>');return response
  result=design.collect(next_run,key_loader=lambda ref:None,transport=changed)
  self.assertTrue(all(c['duplicate_of']=='previous_issue' for s in ('heydesigner','awwwards') for c in result['sources'][s]['candidates']))

class MotionProbeTests(unittest.TestCase):
 def test_only_source_motion_is_probed_with_bounded_range_and_cached(self):
  with tempfile.TemporaryDirectory() as folder:
   run=Path(folder);url='https://video.example/demo.mp4'
   design.save(run/'design/manifest.json',{'sources':{'designers':{'people':[{'posts':[{'media':{'video':[{'media_url_https':'https://image.example/poster.png','variants':[{'url':url,'content_type':'video/mp4'}]}]}}]}]}}})
   calls=[]
   def transport(actual,**options):
    calls.append(actual);self.assertEqual(options['limit'],4096);self.assertEqual(options['headers']['Range'],'bytes=0-4095')
    return {'body':b'\x00\x00\x00\x18ftypisomfixture','url':actual,'content_type':'video/mp4'}
   first=design.verify_motion(run,url,transport);self.assertEqual(first['status'],'verified');design.verify_motion(run,url,transport);self.assertEqual(calls,[url])
   with self.assertRaises(site.ValidationError):design.verify_motion(run,'https://unrelated.example/video.mp4',transport)
