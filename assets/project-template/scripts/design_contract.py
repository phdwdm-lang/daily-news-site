"""Optional design schema and source/media evidence shared by local delivery gates."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from urllib.parse import urlsplit
import daily_site as site

STATES={'success','no_updates','partial','failed','not_configured'}
def active(issue):return any(key in issue for key in ('design_contract_version','designers','design_inspiration'))
def assets(issue):
    result=[]
    for person in (issue.get('designers') or {}).get('people',[]):
        if person.get('avatar'):result.append(('avatar:'+person['author'],person['avatar'],None))
        for post in person.get('posts',[]):
            result.extend(('design:'+post['id']+':'+str(i),image['path'],image) for i,image in enumerate(post.get('images',[])))
    result.extend(('inspiration:'+row['id'],row['image']['path'],row['image']) for row in issue.get('design_inspiration',[]))
    return result

def validate(issue,image,avatar):
    if not active(issue):return False
    version=issue.get('design_contract_version')
    site.require(type(version) is int and version in (1,2),'Unsupported design contract')
    designers=site.obj(issue.get('designers'),'designers')
    site.require(designers.get('status') in STATES,'Invalid designers status')
    window=site.obj(designers.get('window'),'designers.window')
    from design_collect import BEIJING, window as expected_window, stamp
    if version==1:
        site.require(window==expected_window(issue['date']),'Designers must cover the previous Beijing calendar day')
    else:
        site.require(window.get('timezone')=='Asia/Shanghai','Invalid designer window timezone')
        for key in ('start','end'):
            value=site.string(window.get(key),'designers.window.'+key)
            site.require(value==stamp(value).astimezone(BEIJING).isoformat(timespec='seconds'),'Invalid rolling window timestamp')
        previous_day=(datetime.fromisoformat(issue['date']).date()-timedelta(days=1)).isoformat()
        site.require(window['start'][:10]==previous_day and window['end'][:10]==issue['date']
                     and stamp(window['end'])<=datetime.now(timezone.utc),'Invalid rolling designer window dates')
    start,end=stamp(window['start']),stamp(window['end'])
    people=site.array(designers.get('people'),'designers.people');handles=set();posts=set();works=set()
    for person in people:
        site.string(person.get('author'),'designer.author');handle=site.string(person.get('handle'),'designer.handle')
        site.require(bool(re.fullmatch(r'[A-Za-z0-9_]{1,15}',handle)) and handle.lower() not in handles,'Invalid/duplicate designer');handles.add(handle.lower())
        person_start=start
        if 'window_start' in person:
            value=site.string(person['window_start'],'designer.window_start')
            person_start=stamp(value)
            site.require(version==2 and person_start<start and value==person_start.astimezone(BEIJING).isoformat(timespec='seconds'),
                         'Invalid designer recovery start')
        site.require('avatar' in person,'Designer avatar required or null')
        if person['avatar'] is not None:avatar(person['avatar'],'designer.avatar')
        entries=site.array(person.get('posts'),'designer.posts');site.require(bool(entries),'Only selected people with posts enter public data')
        for post in entries:
            identifier=site.string(post.get('id'),'post.id');site.require(bool(re.fullmatch(r'[0-9]+',identifier)) and identifier not in posts,'Invalid/duplicate design post');posts.add(identifier)
            site.require(post.get('url')==f'https://x.com/{handle}/status/{identifier}','Designer source identity mismatch')
            site.require(person_start<=stamp(post.get('published_at'))<end,'Design post outside frozen date window')
            site.require(post.get('attribution') in {'original','reply','quote','repost'},'Post attribution required')
            for paragraph in site.array(post.get('paragraphs'),'post.paragraphs'):site.string(paragraph,'design paragraph')
            site.require(bool(post['paragraphs']),'Design post needs source-based copy')
            for row in site.array(post.get('images'),'post.images'):
                site.obj(row,'design image');image(row,'design image');site.source_url(row.get('source_url'),'design image source')
            for row in site.array(post.get('media'),'post.media'):
                site.require(row.get('kind') in {'video','gif'},'Only verified motion links');site.source_url(row.get('url'),'motion URL')
                site.require(stamp(row.get('verified_at'))<=datetime.now(timezone.utc),'Motion link check is in the future')
            for value in site.array(post.get('work_urls'),'post.work_urls'):
                site.source_url(value,'design work URL');works.add(value.rstrip('/'))
    site.require(designers['status'] not in {'no_updates','failed','not_configured'} or not people,'Empty/failed designers cannot claim selected posts')
    inspiration=site.array(issue.get('design_inspiration'),'design_inspiration');site.require(len(inspiration)<=2,'At most two inspiration cards')
    ids=set()
    for row in inspiration:
        identifier=site.string(row.get('id'),'inspiration.id');site.require(identifier not in ids,'Duplicate inspiration');ids.add(identifier)
        for field in ('title','type'):site.string(row.get(field),'inspiration.'+field)
        url=site.source_url(row.get('url'),'original site');site.require(url.rstrip('/') not in works,'Same work recommended twice');works.add(url.rstrip('/'))
        source=site.obj(row.get('source'),'inspiration.source');site.require(source.get('id') in {'heydesigner','awwwards'},'Unknown design source');site.source_url(source.get('url'),'RSS source page')
        image(site.obj(row.get('image'),'inspiration.image'),'inspiration.image')
        site.source_url(row['image'].get('source_url'),'inspiration.image.source_url')
        site.string(row.get('technique',''),'inspiration.technique',blank=True)
        for field in ('published_at','award_date','first_seen_at'):
            if row.get(field) is not None:stamp(row[field])
    return bool(people or inspiration)

def _own_media(post):
    media=post.get('media')
    if isinstance(media,dict):
        rows=[dict(row,type='photo') for row in media.get('photo',[])]+[dict(row,type='video') for row in media.get('video',[])]+[dict(row,type='animated_gif') for row in media.get('animated_gif',[])]
    elif isinstance(media,list):rows=media
    else:rows=[]
    entities=post.get('entities')
    if not rows and isinstance(entities,dict):rows=entities.get('media',[])
    images=[];motions=[]
    for row in rows:
        if not isinstance(row,dict):continue
        url=row.get('media_url_https')
        if url and url not in images:images.append(url)
        if row.get('type') in {'video','animated_gif'} or row.get('variants'):
            variants=row.get('variants') or row.get('video_info',{}).get('variants',[])
            urls=[v.get('url') for v in variants if v.get('content_type')=='video/mp4' and v.get('url')]
            motions.append((url,set(urls)))
    return images,motions

def source_media(post, *, original_post_playback=False):
    # Quoted/reposted works retain their original embedded media as well.
    pending=[post];seen=set();images=[];motions=[]
    while pending:
        current=pending.pop(0)
        if not isinstance(current,dict) or id(current) in seen:continue
        seen.add(id(current));own_images,own_motions=_own_media(current)
        for image in own_images:
            if image not in images:images.append(image)
        for poster,motion in own_motions:
            if original_post_playback and poster:
                cover=urlsplit(poster)
                if (cover.netloc=='pbs.twimg.com' and cover.scheme=='https'
                        and re.match(r'^/(?:amplify_video|ext_tw_video|tweet_video)_thumb/[\w-]+(?:/|\.)',cover.path,re.ASCII)):
                    continue  # The audited poster opens its source post, with no separate MP4 required.
            if motion and motion not in motions:motions.append(motion)
        pending.extend(current.get(key) for key in ('quoted','retweeted_tweet'))
    return images,motions

def check_gallery_sources(work, original, original_path, manifest_paths, run_dir):
    """Accept the work, its editorial page, or a case linked from those retained pages."""
    from urllib.parse import urljoin
    from design_collect import Page, canonical_url

    wanted = {canonical_url(slide['source_url']) for slide in work.get('gallery', [])}
    known = {canonical_url(work['url']), canonical_url(work['source']['url'])}
    if wanted <= known:
        return
    pages = [original]
    source_path = original_path.with_name(original_path.name.removesuffix('-original.json') + '-source.json')
    if source_path.relative_to(run_dir).as_posix() in manifest_paths:
        site.require(source_path.resolve().is_relative_to((run_dir / "design/rss").resolve()),
                     "Gallery source evidence must stay in the run")
        pages.append(site.load_json(source_path))
    for page in pages:
        parser = Page()
        parser.feed(page.get('body', ''))
        for link in parser.links:
            try:
                known.add(canonical_url(urljoin(page['url'], link['url'])))
            except (site.ValidationError, ValueError):
                continue
    site.require(wanted <= known, 'Gallery evidence must belong to the selected work or a linked case')


def evidence(issue,run_dir,*,audit=None,root=None,assets_root=None):
    """Re-read hashes and authoritative source IDs; only selected design rows need a ledger."""
    run=site.load_json(run_dir/'run.json') if (run_dir/'run.json').is_file() else {}
    if run.get('design_contract_version') is None:
        site.require(not active(issue),'Design data requires a new frozen design run');return []
    version=run.get('design_contract_version')
    site.require(version in (1,2) and issue.get('design_contract_version')==version,'New design run must report optional source status')
    manifest_path=run_dir/'design/manifest.json';config_path=run_dir/'design/config.json';ledger_path=run_dir/'design/editorial.json'
    manifest=site.load_json(manifest_path);snapshot=site.load_json(config_path);ledger=site.load_json(ledger_path)
    if version==2:
        site.require(snapshot.get('schema_version')==manifest.get('schema_version')==2,'Rolling window requires current design evidence')
    site.require(snapshot['date']==run['date']==manifest['date']==issue['date'],'Design source run/date mismatch')
    site.require(manifest['window']==snapshot['window']==issue['designers']['window'],'Design windows differ')
    site.require(issue['designers']['status']==manifest['sources']['designers']['status'],'Design status differs from actual collection')
    site.require(ledger.get('schema_version')==1 and ledger.get('run_id')==run['id'],'Design ledger run mismatch')
    site.string(ledger.get('reviewer'),'design reviewer');site.string(ledger.get('scope_note'),'design scope note')
    from design_collect import RSS_SOURCES, stamp
    rss_windows=snapshot.get('rss_windows')
    if rss_windows is not None:
        site.require(version==2 and set(rss_windows)==set(RSS_SOURCES),'Incomplete RSS window evidence')
        for source,bounds in rss_windows.items():
            site.require(manifest['sources'][source].get('window')==bounds,'RSS window differs from frozen collection')
            site.require(bounds['end']==snapshot['window']['end'] and stamp(bounds['start'])<stamp(bounds['end']),'Invalid RSS window')
    site.require(stamp(ledger.get('reviewed_at'))>=stamp(run['started_at']),'Design review predates this run')
    selected=site.array(ledger.get('selected'),'selected design entries');expected={}
    designer_windows=snapshot.get('designer_windows',{})
    if designer_windows:
        site.require(version==2 and set(designer_windows)=={a['handle'] for a in snapshot['config']['accounts']},
                     'Incomplete designer recovery windows')
    published_ids=set(snapshot.get('previous_designer_posts',[]))
    for person in issue['designers']['people']:
        account=next((a for a in snapshot['config']['accounts'] if a['handle']==person['handle']),None)
        site.require(account is not None and person['author']==account['name'],'Public designer identity differs from frozen instance config')
        raw_person=next((p for p in manifest['sources']['designers']['people'] if p['handle']==person['handle']),None)
        site.require(raw_person is not None,'Missing author source')
        if person['handle'] in designer_windows:
            account_window=designer_windows[person['handle']]
            site.require(account_window==raw_person.get('window') and account_window['end']==snapshot['window']['end'],
                         'Designer recovery window differs from frozen collection')
        else:
            account_window=snapshot['window']
        if 'window_start' in person:
            site.require(person['handle'] in designer_windows and person['window_start']==account_window['start'],
                         'Designer recovery start differs from frozen evidence')
        for post in person['posts']:
            site.require(post['id'] not in published_ids,'Previously published Designer post')
            site.require(stamp(account_window['start'])<=stamp(post['published_at'])<stamp(account_window['end']),
                         'Post time differs from actual author collection window')
            raw=next((p for p in raw_person['posts'] if p['id']==post['id']),None);site.require(raw is not None,'Unknown selected post')
            if raw['truncated']:
                detail=run_dir/'design/details'/f"{post['id']}.json";data=site.load_json(detail)
                from design_collect import normalize_post
                raw=normalize_post(data,person['handle'],raw_person.get('profile'));site.require(not raw['truncated'],'Selected long post is still truncated')
            else:detail=None
            site.require(raw['url']==post['url'] and raw['published_at']==post['published_at'],'Post identity/date differs')
            attribution='repost' if raw.get('retweeted_tweet') else 'quote' if raw.get('quoted') else 'reply' if raw.get('reply_to') else 'original'
            site.require(post['attribution']==attribution,'Post attribution differs from actual source')
            images,motions=source_media(raw)
            site.require({x['source_url'] for x in post['images']}==set(images) and len(post['images'])==len(images),'Preserve all selected-post images/posters')
            required_motions=motions
            if run.get('people_posts_version')==1:
                _,required_motions=source_media(raw,original_post_playback=True)
            motion_urls={row['url'] for row in post['media']}
            site.require(len(motion_urls)==len(post['media'])
                         and all(any(url in group for group in motions) for url in motion_urls)
                         and all(len(motion_urls & group)==1 for group in required_motions)
                         and all(len(motion_urls & group)<=1 for group in motions),
                         'Preserve each selected video with an audited source poster or source variant')
            expected['post:'+post['id']]={'url':post['url'],'source_id':post['id'],'detail':detail,'media':post['media']}
    for row in issue['design_inspiration']:
        raw=next((r for r in manifest['sources'][row['source']['id']].get('candidates',[]) if r['id']==row['id']),None)
        site.require(raw is not None and raw['url']==row['url'] and raw['source_url']==row['source']['url'],'Inspiration does not bind an accessible source/original')
        site.require(not raw.get('duplicate_of'),'Previously indexed or duplicate work cannot be recommended again')
        from design_collect import canonical_url
        site.require(canonical_url(row['url']) not in snapshot.get('previous_works',[]),'Previously indexed work cannot be recommended again')
        site.require(row['image']['source_url'] in raw.get('image_urls',[]),'Inspiration image not found in source/original evidence')
        for field in ('published_at','award_date','first_seen_at'):site.require(row.get(field)==raw.get(field),'Do not invent work dates')
        if rss_windows is not None:
            bounds=rss_windows[row['source']['id']]
            start,end=stamp(bounds['start']),stamp(bounds['end'])
            published=stamp(raw['published_at']) if raw.get('published_at') else None
            late=False
            if row['source']['id']=='awwwards' and published is not None and published<start:
                from design_collect import AWWWARDS_PREVIOUS_FEED, awwwards_baseline, rss_identity, rss_in_window, rss_items
                previous_ids, previous_failures = awwwards_baseline(run_dir/'design', bounds['end'])
                if previous_ids is not None:
                    current_path='design/rss/awwwards/feed.json'
                    paths={record['path'] for record in manifest['source_files']}
                    site.require({current_path,str(Path('design')/AWWWARDS_PREVIOUS_FEED)}<=paths,
                                 'Late Awwwards entry requires both saved feeds in the source audit')
                    saved=site.load_json(run_dir/current_path)
                    for item in rss_items(saved):
                        identifier,link=rss_identity(item)
                        key=site.sha256(identifier.encode())
                        if raw['id']=='awwwards:'+key and raw['source_url']==link:
                            date=item.findtext('pubDate')
                            first_seen = previous_failures.get(identifier) or previous_failures.get(link) or saved['fetched_at']
                            site.require(raw.get('first_seen_at')==first_seen and raw.get('award_date')==raw['published_at'],
                                         'Late Awwwards entry date differs from saved RSS evidence')
                            seen = set(snapshot.get('rss_history', {}).get('awwwards', {}).get('seen', []))
                            late=(bool(date) and stamp(date)==published
                                  and seen.isdisjoint((key, site.sha256(link.encode())))
                                  and rss_in_window(published,identifier,link,start,end,previous_ids))
                            break
            site.require(published is not None and (start<=published<end or late),
                         'Inspiration publication outside collection window')
        check_path=(run_dir/raw['original_check']).resolve();site.require(check_path.is_relative_to(run_dir/'design/rss'),'Original check outside design evidence')
        check=site.load_json(check_path);site.require(check['url']==row['url'] and 'text/html' in check['content_type'],'Original site not verified')
        if issue.get('reading_contract_version') == 1 and row.get('gallery'):
            source_files = {record['path'] for record in manifest.get('source_files', [])}
            check_gallery_sources(row, check, check_path, source_files, run_dir)
        expected[row['id']]={'url':row['url'],'source_id':row['id'],'check':check_path}
    site.require({r.get('id') for r in selected}==set(expected) and len(selected)==len(expected),'Design ledger must match exactly the selected entries')
    motion_paths=[]
    for row in selected:
        target=expected[row['id']];site.require(row.get('url')==target['url'] and row.get('source_sha256')==site.sha256(site.canonical(manifest)),'Design ledger source binding changed')
        site.string(row.get('reason'),'design selection reason')
        checks=site.array(row.get('media_checks',[]),'selected.media_checks');needed={m['url']:m for m in target.get('media',[])}
        site.require(len(checks)==len(needed) and {c.get('url') for c in checks}==set(needed),'Selected motion links require exact saved verification coverage')
        for record in checks:
            file=(run_dir/site.string(record.get('path'),'motion evidence path')).resolve()
            site.require(file.is_relative_to((run_dir/'design/media-checks').resolve()) and file.is_file(),'Motion evidence must be saved in this run')
            site.require(site.sha256(file.read_bytes())==record.get('sha256'),'Motion verification bytes changed')
            check=site.load_json(file)
            try:sample=bytes.fromhex(check.get('sample_hex',''))
            except ValueError:sample=b''
            site.require(check.get('url')==record['url'] and check.get('content_type')=='video/mp4' and len(sample)>=12 and sample[4:8]==b'ftyp','Invalid motion verification sample')
            site.require(check.get('verified_at')==needed[record['url']]['verified_at'],'Motion verification time differs')
            site.require(stamp(check['verified_at'])>=stamp(run['started_at']),'Motion check predates this run')
            motion_paths.append(file)
    raw_paths=[]
    for record in manifest.get('source_files',[]):
        source_path=(run_dir/site.string(record.get('path'),'design source path')).resolve()
        site.require(source_path.is_relative_to((run_dir/'design').resolve()) and source_path.is_file(),'Design evidence must stay in this run')
        site.require(site.sha256(source_path.read_bytes())==record.get('sha256'),'Design source page hash changed')
        raw_paths.append(source_path)
    paths=[config_path,manifest_path,ledger_path]+raw_paths+motion_paths+[p for x in expected.values() for p in (x.get('detail'),x.get('check')) if p]
    if audit is not None:
        records=site.array(audit.get('design',{}).get('files'),'audit.design.files')
        paths=list(dict.fromkeys(paths))
        site.require(len(records)==len(paths),'Design audit source coverage differs')
        actual={str(Path(r.get('path','')).resolve()):r.get('sha256') for r in records}
        site.require(actual=={str(p.resolve()):site.sha256(p.read_bytes()) for p in paths},'Design audit bytes changed')
    if assets_root is not None:
        index=site.load_json(assets_root/'asset-index.json')['items']
        for identity,path,image in assets(issue):
            record=site.obj(index.get(identity),'design asset '+identity);_,file=site.local_asset(path,assets_root,'design asset')
            site.require(record.get('identity')==identity and record.get('path')==path and record.get('visual_verified') is True and record.get('sha256')==site.sha256(file.read_bytes()),'Design asset identity/visual/hash mismatch')
            site.require(file.stat().st_size<=16*1024*1024,'Design image exceeds 16 MiB')
            if image and image.get('source_url'):site.require(record.get('asset_url')==image['source_url'],'Design image source mismatch')
            if identity.startswith('inspiration:'):
                row=next(r for r in issue['design_inspiration'] if 'inspiration:'+r['id']==identity)
                site.require(record.get('source_page') in {row['url'],row['source']['url']},'Inspiration image provenance belongs to another work')
            if identity.startswith('avatar:'):
                person=next(p for p in issue['designers']['people'] if 'avatar:'+p['author']==identity)
                site.require(record.get('source_page')==f"https://x.com/{person['handle']}",'Designer avatar identity source mismatch')
    return list(dict.fromkeys(paths))
