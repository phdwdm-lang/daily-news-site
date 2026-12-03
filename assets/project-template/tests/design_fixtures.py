"""Synthetic design attachment to the isolated core data-workflow fixture."""
from datetime import datetime,timedelta,timezone
import copy
import design_collect as design
import daily_site as site
from test_design_collect import config,post,envelope

def attach(f):
    f.state['run']['design_contract_version']=1
    f.write(f.run/'run.json',f.state['run']);f.write(f.run/'workflow.json',f.state)
    f.write(f.project/'.daily-news/design-sources.json',config())
    snapshot=design.freeze(f.project,f.run,f.day)
    start=design.stamp(snapshot['window']['start']);published=(start+timedelta(hours=10)).isoformat()
    raw=design.normalize_post(post(time=published,media={'photo':[{'media_url_https':'https://image.example/design.png'}]}),'fixture0')
    original=f.run/'design/rss/heydesigner/original.json'
    f.write(original,{'url':'https://design.example/','content_type':'text/html','checked_at':datetime.now(timezone.utc).isoformat(),'sha256':'0'*64})
    first_seen=datetime.now(timezone.utc).isoformat()
    candidate={'id':'heydesigner:fixture','source':'heydesigner','source_url':'https://source.example/fixture','url':'https://design.example/',
               'published_at':published,'award_date':None,'first_seen_at':first_seen,'original_check':'design/rss/heydesigner/original.json','image_urls':['https://image.example/inspiration.png']}
    manifest={'schema_version':1,'date':f.day,'window':snapshot['window'],'sources':{'designers':{'status':'success','people':[{'handle':'fixture0','posts':[raw]}]},'heydesigner':{'status':'success','candidates':[candidate]},'awwwards':{'status':'no_updates','candidates':[]}},'costs':{},'source_files':[]}
    f.write(f.run/'design/manifest.json',manifest)
    f.issue.update(design_contract_version=1,designers={'status':'success','window':snapshot['window'],'people':[{'author':'Fixture 0','handle':'fixture0','avatar':'assets/avatar.svg',
      'posts':[{'id':'100','url':raw['url'],'published_at':published,'attribution':'original','paragraphs':['演示一项可查证的界面交互。'],
      'images':[{'path':'assets/product.svg','width':2,'height':1,'kind':'screenshot','caption':'合成设计示例','source_url':'https://image.example/design.png'}],'media':[],'work_urls':[]}]}]},
      design_inspiration=[{'id':candidate['id'],'title':'合成作品','type':'网页','url':candidate['url'],'source':{'id':'heydesigner','url':candidate['source_url']},'image':{'path':'assets/product.svg','width':2,'height':1,'kind':'screenshot','caption':'合成作品图','source_url':'https://image.example/inspiration.png'},'technique':'分层展示信息。','intro':'合成作品采用逐层阅读。','observations':[{'label':'导航','text':'第一屏显示当前行动。'}],
      'published_at':published,'award_date':None,'first_seen_at':first_seen}])
    selected=[{'id':'post:100','url':raw['url'],'source_sha256':site.sha256(site.canonical(manifest)),'reason':'固定回包中的设计内容'},
      {'id':candidate['id'],'url':candidate['url'],'source_sha256':site.sha256(site.canonical(manifest)),'reason':'固定回包可访问作品'}]
    f.write(f.run/'design/editorial.json',{'schema_version':1,'run_id':f.state['run']['id'],'reviewed_at':datetime.now(timezone.utc).isoformat(),'reviewer':'offline-fixture','scope_note':'合成素材及回包，不证明实测效果','selected':selected})
    f.index['items']['avatar:Fixture 0']={**f.index['items']['avatar:Fixture'],'identity':'avatar:Fixture 0','source_page':'https://x.com/fixture0'}
    f.index['items']['design:100:0']={**f.index['items']['product:fixture'],'identity':'design:100:0','source_page':raw['url'],'asset_url':'https://image.example/design.png'}
    f.index['items']['inspiration:heydesigner:fixture']={**f.index['items']['product:fixture'],'identity':'inspiration:heydesigner:fixture','source_page':candidate['url'],'asset_url':'https://image.example/inspiration.png'}
    f.write(f.resources/'asset-index.json',f.index)
    return f.issue
