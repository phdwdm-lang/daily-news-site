"""Instance design inputs; immutable request journal, date coverage and optional failures."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import http.client
import json
from pathlib import Path
import re
import ssl
import subprocess
import time
from urllib.parse import urljoin, urlsplit, urlunsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
import daily_site as site
import public_fetch

API='https://api.sandbase.ai/v1/api/twitter/web/'
STATUSES={'success','no_updates','partial','failed','not_configured'}
BEIJING=ZoneInfo('Asia/Shanghai')
RSS_SOURCES=('heydesigner','awwwards')
AWWWARDS_PREVIOUS_FEED=Path('rss/awwwards/previous-feed.json')
SOURCE_BUDGET_SECONDS=90
RETRY_DELAY_SECONDS=10

def now(): return datetime.now(timezone.utc).isoformat()
def stamp(value):
    try: result=datetime.fromisoformat(value.replace('Z','+00:00'))
    except (ValueError,AttributeError): result=parsedate_to_datetime(value)
    site.require(result.tzinfo is not None,'Timestamp requires timezone')
    return result.astimezone(timezone.utc)
def canonical_url(value):
    site.source_url(value,'work URL');p=urlsplit(value)
    return urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path.rstrip('/') or '/',p.query,''))
def save(path,value):
    import workflow
    workflow.atomic_json(path,value)
def window(day):
    end=datetime.fromisoformat(day).replace(tzinfo=BEIJING)
    return {'start':(end-timedelta(days=1)).isoformat(),'end':end.isoformat(),'timezone':'Asia/Shanghai'}

def rolling_bounds(start,end):
    return {'start':start.isoformat(timespec='seconds'),'end':end.isoformat(timespec='seconds'),'timezone':'Asia/Shanghai'}

def rolling_window(run,snapshot):
    """Freeze at the first collection attempt, even if the attempt later stops."""
    end=stamp(now()).astimezone(BEIJING).replace(microsecond=0)
    site.require(end.date().isoformat()==snapshot['date'],'Rolling designer collection must start on the issue date')
    previous_day=(end.date()-timedelta(days=1)).isoformat()
    handles={row['handle'].lower() for row in snapshot['config']['accounts']}
    previous_end=None
    for path in (run.parent.parent/previous_day).glob('*/design/manifest.json'):
        try:
            manifest=site.load_json(path)
            if manifest.get('schema_version')!=2 or manifest.get('date')!=previous_day:
                continue
            source=manifest['sources']['designers']
            people=source['people']
            if source['status'] not in {'success','no_updates'} or not people:
                continue
            if {row['handle'].lower() for row in people}!=handles or any(row.get('coverage')!='covered' for row in people):
                continue
            candidate=stamp(manifest['window']['end']).astimezone(BEIJING)
            if candidate.date().isoformat()==previous_day and candidate<end:
                previous_end=max(candidate,previous_end) if previous_end else candidate
        except (OSError,KeyError,TypeError,AttributeError,ValueError,site.ValidationError):
            continue
    start=previous_end or end-timedelta(hours=24)
    return rolling_bounds(start,end)

def published_design_issue(run, day, origin):
    if not origin:return None
    from workflow import trusted_receipt
    for bundle in (run/'data-update',run/'prepared'):
        try:
            payload=(bundle/'payload.json').read_bytes()
            issue=json.loads(payload)['issue']
            pack=site.load_json(bundle/'packaging.json')
            if issue['date']!=day or pack['date']!=day or site.sha256(payload)!=pack['payload_sha256'] or site.sha256(site.canonical(issue))!=pack['issue_sha256']:
                continue
            for filename in ('receipt.json','reconciled-receipt.json'):
                receipt=trusted_receipt(bundle/filename)
                if (receipt and receipt.get('date')==day and receipt.get('site_url')==origin
                    and all(receipt.get(key)==pack[key] for key in ('payload_sha256','issue_sha256'))):
                    return issue
        except (OSError,KeyError,TypeError,ValueError):continue
    return None

def designer_windows(run,snapshot):
    bounds=snapshot['window']
    end=stamp(bounds['end']).astimezone(BEIJING)
    origin=snapshot['config'].get('designer_recovery_origin')
    starts={}
    handles={a['handle'].lower() for a in snapshot['config']['accounts']}
    for day_folder in sorted(run.parent.parent.iterdir(),reverse=True):
        day=day_folder.name
        if day>=snapshot['date'] or not day_folder.is_dir() or day_folder.is_symlink() or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',day):continue
        # Advance from the original collection only when its own packaged
        # designers section is proven delivered. Revisions still deduplicate.
        previous=[]
        for path in day_folder.glob('run-*/design/manifest.json'):
            try:
                entry=site.load_json(path)
                cutoff=stamp(entry['window']['end'])
                if entry['schema_version']==2 and entry['date']==day and cutoff<end:
                    previous.append((cutoff,entry,path.parent.parent))
            except (OSError,KeyError,TypeError,ValueError,site.ValidationError):continue
        if len(previous)!=1:continue
        cutoff,entry,previous_run=previous[0]
        source=entry['sources'].get('designers',{})
        public=(published_design_issue(previous_run,day,origin) or {}).get('designers',{})
        delivered=public.get('window')==entry['window'] and public.get('status')==source.get('status')
        for person in source.get('people',[]):
            try:
                handle=person['handle'].lower()
                if handle not in handles or handle in starts or person.get('status')=='not_configured':continue
                prior=person.get('window',entry['window'])
                lower=stamp(prior['start'])
                if stamp(prior['end'])!=cutoff or lower>=cutoff:continue
                starts[handle]=cutoff if delivered and person.get('coverage')=='covered' else lower
            except (KeyError,AttributeError,TypeError,ValueError):continue
        if handles<=starts.keys():break
    return {a['handle']:rolling_bounds(starts.get(a['handle'].lower(),stamp(bounds['start'])).astimezone(BEIJING),end)
            for a in snapshot['config']['accounts']}

def previous_designer_posts(run,snapshot):
    origin=snapshot['config'].get('designer_recovery_origin')
    lower=min(stamp(bounds['start']) for bounds in snapshot['designer_windows'].values()).astimezone(BEIJING).date().isoformat()
    seen=set()
    for folder in run.parent.parent.glob('*/*'):
        day=folder.parent.name
        if not lower<=day<snapshot['date'] or not folder.is_dir() or folder.is_symlink():continue
        issue=published_design_issue(folder,day,origin)
        if issue is not None:
            seen.update(post['id'] for person in issue.get('designers',{}).get('people',[]) for post in person['posts'])
    return sorted(seen)

def rss_windows(run,capture_end):
    end=stamp(capture_end).astimezone(BEIJING)
    previous_day=(end.date()-timedelta(days=1)).isoformat()
    cutoffs={}
    for path in (run.parent.parent/previous_day).glob('*/design/manifest.json'):
        try: manifest=site.load_json(path)
        except (OSError,ValueError): continue
        if manifest.get('schema_version')!=2 or manifest.get('date')!=previous_day:
            continue
        for source in RSS_SOURCES:
            try:
                record=manifest['sources'][source]
                if record['status'] not in {'success','no_updates'}:
                    continue
                cutoff=stamp(record['window']['end']).astimezone(BEIJING)
                if cutoff.date().isoformat()==previous_day and cutoff<end:
                    cutoffs[source]=max(cutoff,cutoffs.get(source,cutoff))
            except (KeyError,TypeError,AttributeError,ValueError):
                continue
    return {source:rolling_bounds(cutoffs.get(source,end-timedelta(hours=24)),end) for source in RSS_SOURCES}

def freeze_awwwards_previous_feed(run, end):
    """Keep yesterday's actual response so an award date cannot hide a late listing."""
    target = run / 'design' / AWWWARDS_PREVIOUS_FEED
    if target.exists():
        return
    previous_day = (stamp(end).astimezone(BEIJING).date() - timedelta(days=1)).isoformat()
    relative = 'design/rss/awwwards/feed.json'
    latest = None
    for path in sorted((run.parent.parent / previous_day).glob('*/design/manifest.json')):
        try:
            manifest = site.load_json(path)
            source = manifest['sources']['awwwards']
            if manifest['date'] != previous_day or source['status'] not in {'success', 'no_updates', 'partial'}:
                continue
            feed = path.parents[1] / relative
            record = next((row for row in manifest['source_files'] if row['path'] == relative), None)
            if record is None:
                continue
            content = feed.read_bytes()
            if site.sha256(content) != record['sha256']:
                continue
            saved = json.loads(content)
            fetched = stamp(saved['fetched_at'])
            if (fetched.astimezone(BEIJING).date().isoformat() != previous_day
                    or fetched != stamp(source['checked_at'])):
                continue
            rss_items(saved)
            if latest is None or fetched > latest[0]:
                failed_items = {row['id']: row.get('first_seen_at') or saved['fetched_at']
                                for row in source.get('failures', []) if isinstance(row.get('id'), str)}
                latest = (fetched, {**saved, 'failed_items': failed_items} if failed_items else saved)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ET.ParseError):
            continue
    if latest is not None:
        save(target, latest[1])

def freeze(project,run,day):
    path=project/'.daily-news/design-sources.json'
    if not path.is_file():return None
    config=site.load_json(path)
    site.require(config.get('schema_version')==1,'Unsupported design config')
    # Configuration accepts references, never a key or arbitrary API endpoint.
    site.require(set(config)<= {'schema_version','enabled','accounts','credential','rss','initial_lookback_days','network','designer_window','designer_recovery_origin'},'Unknown design config field')
    site.require(config.get('designer_window') in (None,'rolling'),'Unknown designer window policy')
    recovery_origin=config.get('designer_recovery_origin')
    if recovery_origin is not None:
        parsed=urlsplit(site.source_url(recovery_origin,'Designer recovery site origin'))
        site.require(config.get('designer_window')=='rolling' and parsed.scheme=='https' and recovery_origin==f'https://{parsed.hostname}',
                     'Use the exact HTTPS site origin for rolling Designer recovery')
    import design_network
    design_network.validate(config.get('network'))
    site.require(type(config.get('enabled')) is bool,'enabled must be boolean')
    accounts=site.array(config.get('accounts'),'accounts');seen=set()
    for account in accounts:
        site.require(set(account)=={'name','handle'} and re.fullmatch(r'[A-Za-z0-9_]{1,15}',account['handle']),'Invalid account')
        site.string(account['name'],'account.name');site.require(account['handle'].lower() not in seen,'Duplicate account');seen.add(account['handle'].lower())
    site.require(len(accounts)==5,'This instance requires five accounts')
    credential=config.get('credential')
    if credential is not None:
        site.require(set(credential)=={'kind','service','account'} and credential['kind']=='macos-keychain','Use a system credential reference')
        for k in ('service','account'):site.require(bool(re.fullmatch(r'[A-Za-z0-9_.-]{1,120}',credential[k])),'Invalid keychain reference')
    site.require(config.get('rss')=={'heydesigner':'https://heydesigner.com/rss.xml','awwwards':'https://www.awwwards.com/feed/'},'Unexpected RSS sources')
    days=config.get('initial_lookback_days',1);site.require(type(days) is int and 1<=days<=7,'Review a short first RSS window')
    since=(stamp(window(day)['end'])-timedelta(days=days)).isoformat()
    history={};previous_works=set()
    for path in sorted((project/'data/runs').glob('*/*/design/manifest.json')):
        if path.parent.parent==run:continue
        try:prior=site.load_json(path)
        except (OSError,ValueError):continue
        if prior.get('date','')>=day:continue
        for source in RSS_SOURCES:
            previous_works.update(row['work_id'] for row in prior.get('sources',{}).get(source,{}).get('candidates',[]) if row.get('work_id'))
            row=prior.get('sources',{}).get(source,{})
            if row.get('status') in {'success','no_updates'}:
                record=history.setdefault(source,{'seen':[],'since':since})
                record['seen']=sorted(set(record['seen'])|set(row.get('seen',[])))
                record['since']=max(record['since'],row['checked_at'])
            elif source == 'awwwards' and row.get('status') == 'partial':
                completed = set()
                for candidate in row.get('candidates', []):
                    identity = candidate.get('id', '')
                    if isinstance(identity, str) and re.fullmatch(r'awwwards:[0-9a-f]{64}', identity):
                        completed.add(identity.removeprefix('awwwards:'))
                        if candidate.get('source_url'):
                            completed.add(site.sha256(candidate['source_url'].encode()))
                if completed:
                    record = history.setdefault(source, {'seen': [], 'since': since})
                    record['seen'] = sorted(set(record['seen']) | completed)

    captured=now()
    rolling=config.get('designer_window')=='rolling' and stamp(captured).astimezone(BEIJING).date().isoformat()==day
    snapshot={'schema_version':2 if rolling else 1,'date':day,'captured_at':captured,
              'config':config,'rss_history':history,'rss_initial_since':since,'previous_works':sorted(previous_works)}
    if not rolling:snapshot['window']=window(day)
    save(run/'design/config.json',snapshot)
    return snapshot

def credential_key(ref):
    if ref is None:return None
    result=subprocess.run(['/usr/bin/security','find-generic-password','-s',ref['service'],'-a',ref['account'],'-w'],capture_output=True,text=True,timeout=10)
    if result.returncode:return None
    key=result.stdout.strip()
    return key or None

def api_request(root,endpoint,parameters,key,transport=public_fetch.fetch,*,retry_transient=False,deadline=None):
    identity={'endpoint':endpoint,'parameters':parameters}
    digest=site.sha256(site.canonical(identity))
    retry=retry_transient and endpoint=='user-post-tweet'
    for attempt in range(1,3 if retry else 2):
        name=f'{digest}.json' if attempt==1 else f'{digest}.retry.json'
        record=root/'requests'/name
        if record.exists():
            saved=site.load_json(record)
            if saved['state']=='success':return saved['response']
            if retry and attempt==1 and saved.get('retryable') is True:continue
            raise site.ValidationError('Previous request unresolved or failed; automatic replay disabled')
        if deadline is not None and time.monotonic()>=deadline:
            raise site.ValidationError('Designer collection time budget exhausted')
        if attempt==2:
            if deadline is not None and deadline-time.monotonic()<=RETRY_DELAY_SECONDS:
                raise site.ValidationError('Designer collection time budget exhausted before a retry')
            time.sleep(RETRY_DELAY_SECONDS)
        requested=now()
        entry={**identity,'attempt':attempt,'requested_at':requested,'utc_billing_day':requested[:10],'state':'pending','cost_usd':None}
        save(record,entry)
        try:
            response=transport(API+endpoint,body=site.canonical(parameters),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
            value=json.loads(response['body'].decode('utf-8').replace(key,'[redacted]'))
            billing=value.get('billing',{}) if isinstance(value,dict) else {}
            cost=billing.get('cost_usd')
            entry.update(state='success',response=value,finished_at=now(),request_id=response.get('request_id'),
                         cost_usd=cost if type(cost) in (int,float) and 0<=cost<1e6 else None)
            save(record,entry);return value
        except Exception as error:
            status=error.status if isinstance(error,public_fetch.FetchError) else None
            transient=isinstance(error,(TimeoutError,ConnectionError,ssl.SSLEOFError)) or status in {408,502,503,504}
            entry.update(state='unknown' if isinstance(error,OSError) else 'failed',error_type=type(error).__name__,
                         http_status=status,retryable=transient,finished_at=now())
            save(record,entry)
            if retry and attempt==1 and transient:continue
            raise site.ValidationError('Design API request failed; inspect the private request record') from None

def unwrap(value):
    outputs=value.get('outputs') if isinstance(value,dict) else value
    site.require(isinstance(outputs,list) and len(outputs)==1,'Unexpected API output envelope')
    data=site.obj(outputs[0],'API output').get('data');return site.obj(data,'API data')
def normalize_post(row,handle,user=None):
    site.obj(row,'post');author=site.obj(row.get('author'),'post.author')
    if author.get('screen_name'):
        site.require(str(author['screen_name']).lower()==handle.lower(),'Post author identity not verified')
    else:
        user=user or {};identifier=str(user.get('rest_id') or user.get('id') or '')
        site.require(str(user.get('profile') or user.get('screen_name') or '').lower()==handle.lower()
                     and bool(re.fullmatch(r'[0-9]+',identifier)) and str(author.get('rest_id') or '')==identifier,
                     'Post author identity not verified')
        author={**author,'screen_name':handle,'identity_evidence':{'kind':'verified_timeline_user_id','id':identifier}}
    identifier=str(row.get('tweet_id') or row.get('id') or '')
    site.require(bool(re.fullmatch(r'[0-9]+',identifier)),'Post ID missing')
    created=stamp(row.get('created_at')).isoformat()
    text=row.get('text') or row.get('full_text') or ''
    note=row.get('note_tweet')
    if isinstance(note,dict):text=note.get('text') or note.get('note_tweet_results',{}).get('result',{}).get('text') or text
    site.string(text,'post text')
    return {'id':identifier,'url':f'https://x.com/{handle}/status/{identifier}','author':author,'published_at':created,'text':text,
            'truncated':bool(row.get('truncated')) or text.rstrip().endswith(('…','...')),
            'media':row.get('media') or [],'entities':row.get('entities') or {},
            'reply_to':row.get('in_reply_to_status_id_str') or row.get('reply_to'),
            'retweeted_tweet':row.get('retweeted_tweet'),'quoted':row.get('quoted')}

def designers(root,snapshot,key,request=api_request):
    result={account['handle']:{**account,'status':'partial','coverage':'uncovered','posts':[],'pinned':[],'pages':[],'cursor':None,'profile':None} for account in snapshot['config']['accounts']}
    bounds=snapshot.get('designer_windows',{})
    for handle,record in result.items():
        if handle in bounds:record['window']=bounds[handle]
    if not snapshot['config']['enabled'] or not key:
        return {'status':'not_configured','reason':'disabled' if not snapshot['config']['enabled'] else 'credential_unavailable','people':list(result.values())}
    published=set(snapshot.get('previous_designer_posts',[]))
    pending=list(result);seen={k:set() for k in result};seen_pages={k:set() for k in result};previous={k:None for k in result}
    # Fair pagination: visit all first pages before taking a second page for anyone.
    while pending:
        handle=pending.pop(0);person=result[handle]
        start,end=(stamp(person.get('window',snapshot['window'])[k]) for k in ('start','end'))
        try:
            params={'screen_name':handle}
            if person['cursor']:params['cursor']=person['cursor']
            data=unwrap(request(root,'user-post-tweet',params,key))
            user=site.obj(data.get('user'),'API user')
            site.require(str(user.get('profile') or user.get('screen_name') or '').lower()==handle.lower(),'Timeline user identity missing or changed')
            person['profile']=user
            problems=[]
            if data.get('pinned'):
                try:
                    pin=normalize_post(data['pinned'],handle,user)
                    if pin['id'] not in {p['id'] for p in person['pinned']}:person['pinned'].append(pin)
                except (site.ValidationError,ValueError,TypeError,KeyError):
                    problems.append('Pinned post has unverifiable identity/date')
            rows=[];invalid=[]
            for index,row in enumerate(site.array(data.get('timeline'),'timeline')):
                try:rows.append(normalize_post(row,handle,user))
                except (site.ValidationError,ValueError,TypeError,KeyError) as error:invalid.append({'index':index,'reason':str(error)[:140]})
            # Keep independently verified records even when this page cannot prove coverage.
            known={p['id'] for p in person['posts']}
            for row in rows:
                if start<=stamp(row['published_at'])<end and row['id'] not in known and row['id'] not in published:
                    person['posts'].append(row);known.add(row['id'])
            times=[stamp(row['published_at']) for row in rows]
            cursor=data.get('next_cursor')
            if invalid:problems.append('Timeline contains records with unverifiable identity/date')
            if any(left<right for left,right in zip(times,times[1:])):problems.append('Timeline is not chronological')
            if previous[handle] is not None and times and max(times)>previous[handle]:
                problems.append('Page order overlaps or is not chronological')
            if cursor and not times:problems.append('Empty page with a continuation cannot prove progress')
            page={'earliest':min(times).isoformat() if times else None,'latest':max(times).isoformat() if times else None,'cursor':params.get('cursor'),'next_cursor':cursor,'invalid_rows':invalid}
            if problems:
                page['problems']=problems
                person.setdefault('reason',problems[0])
            person['pages'].append(page)
            if rows:
                signature=site.sha256(site.canonical(sorted({(row['id'],row['published_at']) for row in rows})))
                site.require(signature not in seen_pages[handle],'Repeated page without coverage progress')
                seen_pages[handle].add(signature)
            if times:previous[handle]=min(times)
            site.require('next_cursor' in data and (cursor is None or isinstance(cursor,str)),'Pagination completion is not explicit')
            complete='reason' not in person
            if not cursor or (complete and times and min(times)<start):
                if complete:person.update(coverage='covered',status='success' if person['posts'] else 'no_updates')
                person['cursor']=cursor
                continue
            site.require(cursor not in seen[handle] and cursor!=person['cursor'],'Repeated cursor')
            seen[handle].add(cursor);person['cursor']=cursor;pending.append(handle)
        except (site.ValidationError,ValueError,OSError,TypeError,KeyError) as error:
            person.update(status='partial' if person['pages'] else 'failed',reason=str(error)[:140])
    people=list(result.values());covered=all(p['coverage']=='covered' for p in people)
    return {'status':('success' if any(p['posts'] for p in people) else 'no_updates') if covered else ('partial' if any(p['pages'] for p in people) else 'failed'),'people':people}

class Page(HTMLParser):
    def __init__(self):super().__init__();self.links=[];self.images=[];self.active=None
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='a':self.active={'url':a.get('href',''),'text':'','rel':a.get('rel',''),'class':a.get('class','')}
        if tag=='img' and a.get('src'):self.images.append(a['src'])
        if tag=='meta' and a.get('property')=='og:image':self.images.append(a.get('content',''))
    def handle_data(self,data):
        if self.active:self.active['text']+=data
    def handle_endtag(self,tag):
        if tag=='a' and self.active:self.links.append(self.active);self.active=None

class HeyDesignerPage(Page):
    def __init__(self, published):
        super().__init__()
        self.published = published
        self.in_edition = False

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == 'time':
            published_at = dict(attrs).get('datetime')
            if published_at:
                try:
                    self.in_edition = stamp(published_at) == self.published
                except (TypeError, ValueError):
                    self.in_edition = False
        if tag == 'a':
            self.active['in_edition'] = self.in_edition

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == 'article':
            self.in_edition = False

    def editorial_links(self, issue_url):
        results = {}
        failures = []
        for anchor in self.links:
            if not anchor['in_edition'] or 'link-title' not in (anchor['class'] or '').split():
                continue
            if not anchor['url'] or not anchor['text'].strip() or 'sponsored' in (anchor['rel'] or '').lower().split():
                continue
            try:
                url = urlsplit(urljoin(issue_url, anchor['url']))
            except ValueError as error:
                failures.append({'id': anchor['text'].strip(), 'error_type': type(error).__name__})
                continue
            if url.scheme not in ('http', 'https') or url.hostname in ('heydesigner.com', 'www.heydesigner.com'):
                continue
            query = '&'.join(part for part in url.query.split('&') if part != 'utm_source=heydesigner.com')
            original = urlunsplit((url.scheme, url.netloc, url.path or '/', query, ''))
            results.setdefault(original, anchor['text'].strip())
        return results, failures

def page_images(base, parser):
    for image in parser.images:
        if image:
            try:
                yield site.source_url(urljoin(base, image), 'image candidate')
            except ValueError:
                continue

def rss_work(root, source, key, link, original, title, description, published, fetched, images, transport, *, first_seen=None):
    checked = root / 'rss' / source / (key + '-original.json')
    if checked.exists():
        check = site.load_json(checked)
    else:
        response = transport(original, allow_http=True)
        check = {'url': response['url'], 'checked_at': now(), 'content_type': response['content_type'],
                 'sha256': site.sha256(response['body']), 'body': response['body'].decode('utf-8', 'replace')}
        save(checked, check)
    site.require('text/html' in check['content_type'], 'Original site is not an accessible HTML page')
    original_parser = Page()
    original_parser.feed(check.get('body', ''))
    image_urls = set(images) | set(page_images(check['url'], original_parser))
    publication_time = published.isoformat() if published else None
    return {'id': source + ':' + key, 'source': source, 'source_url': link,
            'url': check['url'], 'work_id': canonical_url(check['url']), 'title': title,
            'published_at': publication_time, 'award_date': publication_time if source == 'awwwards' else None,
            'first_seen_at': first_seen or fetched, 'fetched_at': fetched, 'original_check': str(checked.relative_to(root.parent)),
            'description': description, 'image_urls': sorted(image_urls)}

def rss_items(saved):
    body = saved['body']
    site.require('<!DOCTYPE' not in body.upper() and '<!ENTITY' not in body.upper(), 'RSS entities rejected')
    tree = ET.fromstring(body)
    site.require(tree.tag == 'rss' and tree.find('channel') is not None, 'Unexpected RSS document')
    return tree.findall('./channel/item')

def rss_identity(item):
    link = (item.findtext('link') or '').strip()
    identifier = (item.findtext('guid') or '').strip() or link
    return identifier, link

def awwwards_baseline(root, end):
    path = root / AWWWARDS_PREVIOUS_FEED
    if not path.is_file():
        return None, {}
    saved = site.load_json(path)
    previous_day = stamp(end).astimezone(BEIJING).date() - timedelta(days=1)
    site.require(stamp(saved['fetched_at']).astimezone(BEIJING).date() == previous_day,
                 'Awwwards baseline must be yesterday’s saved RSS response')
    seen, retry = set(), {}
    failed = saved.get('failed_items', {})
    for item in rss_items(saved):
        identifier, link = rss_identity(item)
        identities = set(filter(None, (identifier, link)))
        first_seen = failed.get(identifier) or failed.get(link)
        if first_seen:
            retry.update(dict.fromkeys(identities, first_seen))
        else:
            seen.update(identities)
    return seen, retry

def rss_in_window(published, identifier, link, start, end, previous_ids):
    return published < end and (published >= start or
        previous_ids is not None and identifier not in previous_ids and link not in previous_ids)

def rss(root,source,url,history,since,transport=public_fetch.fetch,*,window=None):
    since=history.get('since',since)
    journal=root/'rss'/source;page=journal/'feed.json'
    if page.exists():saved=site.load_json(page)
    else:
        response=transport(url);saved={'fetched_at':now(),'url':response['url'],'body':response['body'].decode('utf-8-sig')};save(page,saved)
    items = rss_items(saved)
    seen=set(history.get('seen',[]));all_seen=set(seen);rows=[];failures=[]
    previous_ids, previous_failures = None, {}
    if window:
        start,end=stamp(window['start']),stamp(window['end'])
        if source == 'awwwards':
            previous_ids, previous_failures = awwwards_baseline(root, window['end'])
    for position, item in enumerate(items, 1):
        identifier,link=rss_identity(item);title=(item.findtext('title') or '').strip()
        first_seen = previous_failures.get(identifier) or previous_failures.get(link) or saved['fetched_at']
        try:
            site.string(identifier, 'RSS id')
            key=site.sha256(identifier.encode())
            raw_date=item.findtext('pubDate');published=stamp(raw_date) if raw_date else None
            if window:
                site.require(published is not None,'RSS publication time missing')
                if (key in all_seen or (source == 'awwwards' and site.sha256(link.encode()) in all_seen)
                        or not rss_in_window(published,identifier,link,start,end,previous_ids)):
                    continue
            else:
                all_seen.add(key)
                if key in seen or (not seen and (published is None or published<stamp(since))):continue
            site.source_url(link,'RSS source link');site.string(title,'RSS title')
            description=item.findtext('description') or '';parser=Page();parser.feed(description)
            images = list(page_images(link, parser))
            original=link
            if urlsplit(link).hostname in ('www.awwwards.com','awwwards.com','heydesigner.com','www.heydesigner.com'):
                detail=journal/(key+'-source.json')
                if detail.exists():source_page=site.load_json(detail)
                else:
                    response=transport(link);source_page={'url':response['url'],'fetched_at':now(),'body':response['body'].decode('utf-8','replace')};save(detail,source_page)
                if source == 'heydesigner':
                    site.require(published is not None, 'HeyDesigner edition publication time missing')
                    edition = HeyDesignerPage(published)
                    edition.feed(source_page['body'])
                    failure_count = len(failures)
                    links, invalid_links = edition.editorial_links(source_page['url'])
                    site.require(links or invalid_links, 'No editorial links found for the RSS edition')
                    failures.extend(invalid_links)
                    for destination, headline in links.items():
                        work_key = site.sha256(site.canonical([identifier, destination]))
                        try:
                            rows.append(rss_work(root, source, work_key, link, destination, headline, '',
                                                 published, saved['fetched_at'], [], transport))
                        except (ValueError, OSError, http.client.HTTPException) as error:
                            failures.append({'id': destination, 'error_type': type(error).__name__})
                    if len(failures) == failure_count:
                        all_seen.add(key)
                    continue
                parser=Page();parser.feed(source_page['body'])
                destinations = [a['url'] for a in parser.links if a['url'] and
                                (re.search(r'visit\s+(?:site|website)|view\s+(?:site|website)|original|访问网站', a['text'], re.I)
                                 or re.search(r'visit-site|visit-website', a['class'] or ''))]
                site.require(bool(destinations),'No verified original-site link')
                original = urljoin(source_page['url'], destinations[0])
                images.extend(page_images(source_page['url'], parser))
            rows.append(rss_work(root, source, key, link, original, title, description, published,
                                 saved['fetched_at'], images, transport,
                                 first_seen=first_seen))
            all_seen.add(key)
        except (ValueError,OSError,ET.ParseError,http.client.HTTPException) as error:
            failures.append({'id':identifier or f'RSS item {position}','error_type':type(error).__name__,
                             'first_seen_at':first_seen})
    return {'status':'partial' if failures else ('success' if rows else 'no_updates'),'checked_at':saved['fetched_at'],
            'candidates':rows,'seen':sorted(all_seen),'failures':failures}

def costs(root):
    days={}
    for file in sorted((root/'requests').glob('*.json')):
        row=site.load_json(file);day=days.setdefault(row['utc_billing_day'],{'calls':0,'known_usd':0,'unknown_cost_calls':0,'pending_or_unknown':0})
        day['calls']+=1
        if row.get('cost_usd') is None:day['unknown_cost_calls']+=1
        else:day['known_usd']+=row['cost_usd']
        if row['state'] in {'pending','unknown'}:day['pending_or_unknown']+=1
    return {'currency':'USD','billing_timezone':'UTC','days':days,'scope':'Provider receipts only; unknown fees are not zero.'}

def source_files(root):
    return [{'path':str(path.relative_to(root.parent)),'sha256':site.sha256(path.read_bytes())}
            for folder in ('requests','rss','network-resolutions') for path in sorted((root/folder).rglob('*.json'))]

def refresh_sources(run):
    path=run/'design/manifest.json'
    if path.is_file():
        manifest=site.load_json(path)
        records={record['path']:record for record in manifest.get('source_files',[])}
        records.update({record['path']:record for record in source_files(run/'design')})
        files=[records[key] for key in sorted(records)]
        if files!=manifest.get('source_files',[]):
            manifest['source_files']=files;save(path,manifest)

def failed_collection(run, started_at, error):
    """Keep independently finished optional sources and attest the interruption."""
    root=run/'design';config_path=root/'config.json';manifest_path=root/'manifest.json'
    snapshot=site.load_json(config_path)
    if 'window' not in snapshot:
        end=stamp(started_at).astimezone(BEIJING).replace(microsecond=0)
        site.require(end.date().isoformat()==snapshot['date'],'Interrupted design collection date differs')
        snapshot['window']=rolling_bounds(end-timedelta(hours=24),end)
        save(config_path,snapshot)
    prior=site.load_json(manifest_path)['sources'] if manifest_path.is_file() else {}
    sources={name: prior.get(name, {'status':'failed','error_type':type(error).__name__})
             for name in ('designers',*RSS_SOURCES)}
    if 'people' not in sources['designers']:
        people=designers(root,snapshot,None)['people']
        sources['designers']['people']=[{**person,'status':'failed'} for person in people]
    for source,bounds in snapshot.get('rss_windows',{}).items():
        sources[source]['window']=bounds
    result={'schema_version':snapshot['schema_version'],'date':snapshot['date'],'window':snapshot['window'],
            'sources':sources,'collection_error':type(error).__name__,'costs':costs(root),'source_files':source_files(root)}
    save(manifest_path,result)
    return result

def collect(run, *, key_loader=credential_key,request=api_request,transport=None):
    path=run/'design/config.json'
    if not path.is_file():return None
    snapshot=site.load_json(path);root=run/'design';sources={}
    if snapshot.get('schema_version')==2 and 'window' not in snapshot:
        snapshot['window']=rolling_window(run,snapshot)
        snapshot['rss_windows']=rss_windows(run,snapshot['window']['end'])
        if snapshot['config']['enabled']:
            freeze_awwwards_previous_feed(run,snapshot['window']['end'])
            if snapshot['config'].get('designer_recovery_origin'):
                snapshot['designer_windows']=designer_windows(run,snapshot)
                snapshot['previous_designer_posts']=previous_designer_posts(run,snapshot)
        save(path,snapshot)  # Persist before any provider call or evidence is created.
    version=snapshot.get('schema_version',1)
    import design_network
    fetch=transport or design_network.configured_transport(snapshot['config'].get('network'),root)
    manifest=root/'manifest.json';previous=site.load_json(manifest).get('sources',{}) if manifest.is_file() else {}
    try:key=key_loader(snapshot['config'].get('credential')) if snapshot['config']['enabled'] else None
    except (OSError,subprocess.SubprocessError):key=None
    for source in ('designers',*RSS_SOURCES):
        if previous.get(source,{}).get('status') in {'success','no_updates','not_configured'}:
            sources[source]=previous[source];continue
        try:
            deadline=time.monotonic()+SOURCE_BUDGET_SECONDS
            def bounded_fetch(url,**options):
                remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError('Design source time budget exhausted')
                return fetch(url,**options) if transport is not None else fetch(url,timeout=min(25,remaining),**options)
            requester=(lambda root,endpoint,params,key:request(root,endpoint,params,key,transport=bounded_fetch,
                                                              retry_transient=True,deadline=deadline)) if request is api_request else request
            if source=='designers':sources[source]=designers(root,snapshot,key,requester)
            elif not snapshot['config']['enabled']:sources[source]={'status':'not_configured','reason':'disabled'}
            else:sources[source]=rss(root,source,snapshot['config']['rss'][source],snapshot['rss_history'].get(source,{}),snapshot['rss_initial_since'],bounded_fetch,window=snapshot.get('rss_windows',{}).get(source))
        except (ValueError,OSError,ET.ParseError,http.client.HTTPException) as error:sources[source]={'status':'failed','error_type':type(error).__name__}
        if source in snapshot.get('rss_windows',{}):
            sources[source]['window']=snapshot['rss_windows'][source]
        save(manifest,{'schema_version':version,'date':snapshot['date'],'window':snapshot['window'],'sources':sources,'costs':costs(root),'source_files':source_files(root)})
    result={'schema_version':version,'date':snapshot['date'],'window':snapshot['window'],'sources':sources,
            'costs':costs(root),'source_files':source_files(root)}
    prior=set(snapshot.get('previous_works',[]));current={}
    for source in RSS_SOURCES:
        for candidate in result['sources'][source].get('candidates',[]):
            work=candidate['work_id']
            candidate['duplicate_of']='previous_issue' if work in prior else current.get(work)
            current.setdefault(work,candidate['id'])
    result['costs']=costs(root);result['source_files']=source_files(root);save(manifest,result)
    return result

def detail(run,identifier, *, key_loader=credential_key,request=api_request):
    site.require(bool(re.fullmatch(r'[0-9]+',identifier)),'Invalid tweet id')
    snapshot=site.load_json(run/'design/config.json');site.require(snapshot['config']['enabled'],'Design collection disabled')
    key=key_loader(snapshot['config'].get('credential'));site.require(bool(key),'Credential unavailable')
    import design_network
    transport=design_network.configured_transport(snapshot['config'].get('network'),run/'design')
    try:
        row=unwrap(request(run/'design','tweet-detail',{'tweet_id':identifier},key,transport=transport) if request is api_request else request(run/'design','tweet-detail',{'tweet_id':identifier},key))
        site.require(str(row.get('id') or row.get('tweet_id'))==identifier,'Detail identity mismatch')
        save(run/'design/details'/f'{identifier}.json',row)
    finally:
        path=run/'design/manifest.json'
        if path.is_file():
            manifest=site.load_json(path);manifest.update(costs=costs(run/'design'),source_files=source_files(run/'design'));save(path,manifest)
    return {'status':'saved','tweet_id':identifier,'costs':costs(run/'design')}


def verify_motion(run,url,transport=None):
    """Verify one source-provided MP4 variant with a bounded, public HTTPS range read."""
    from design_contract import source_media
    if transport is None:
        import design_network
        snapshot=site.load_json(run/'design/config.json')
        transport=design_network.configured_transport(snapshot['config'].get('network'),run/'design')
    manifest=site.load_json(run/'design/manifest.json');allowed=set()
    for person in manifest['sources']['designers'].get('people',[]):
        for post in person.get('posts',[]):
            for group in source_media(post)[1]:allowed.update(group)
    for path in (run/'design/details').glob('*.json'):
        for group in source_media(site.load_json(path))[1]:allowed.update(group)
    site.require(url in allowed,'Motion URL must come from this run source media')
    path=run/'design/media-checks'/(site.sha256(url.encode())+'.json')
    if not path.is_file():
        try:
            response=transport(url,headers={'Range':'bytes=0-4095'},limit=4096)
            sample=response['body'];site.require(response['content_type'].split(';')[0].strip()=='video/mp4' and len(sample)>=12 and sample[4:8]==b'ftyp','Motion response is not an MP4 sample')
            save(path,{'url':url,'resolved_url':response['url'],'verified_at':now(),'content_type':'video/mp4','sample_hex':sample[:64].hex(),'sample_sha256':site.sha256(sample)})
        finally:refresh_sources(run)
    result=site.load_json(path)
    return {'status':'verified','url':url,'verified_at':result['verified_at'],'evidence':{'path':str(path.relative_to(run)),'sha256':site.sha256(path.read_bytes())}}

def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=['detail','credential-check','verify-motion'])
    parser.add_argument('--run-dir',type=Path,required=True);parser.add_argument('--tweet-id');parser.add_argument('--url')
    args=parser.parse_args();run=args.run_dir.resolve()
    import workflow
    with workflow.lock(run):
        state=workflow.load(run)
        site.require(state['run'].get('design_contract_version') in (1,2),'Run has no frozen design contract')
        if args.command in {'detail','verify-motion'}:
            site.require(not any(state['phases'].get(p,{}).get('status')=='complete' for p in ('prepared','submitted')),'Do not change prepared or submitted inputs')
            result=detail(run,args.tweet_id or '') if args.command=='detail' else verify_motion(run,args.url or '')
        else:
            snapshot=site.load_json(run/'design/config.json');result={'status':'available' if credential_key(snapshot['config'].get('credential')) else 'unavailable','scope':'noninteractive keychain read only; no business request'}
    print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
