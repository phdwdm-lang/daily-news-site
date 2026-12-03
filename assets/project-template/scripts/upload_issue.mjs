#!/usr/bin/env node
// Daily content updates: no HTML rendering, browser, or code deployment.
import {readFile,writeFile,realpath,lstat,open,link,unlink} from 'node:fs/promises';
import {resolve,join,relative,sep,dirname} from 'node:path';
import {createHash,randomUUID} from 'node:crypto';
import {execFile,spawnSync} from 'node:child_process';
import {promisify} from 'node:util';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {parseCredential,readCredentialStdin} from './site_access.mjs';

const runFile=promisify(execFile);
const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const project=resolve(fileURLToPath(new URL('../',import.meta.url)));
const HASH=/^[a-f0-9]{64}$/;
const MAX_IMAGE=16*1024*1024;
const types={png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',webp:'image/webp',gif:'image/gif',svg:'image/svg+xml'};
// The server serializes sorted keys directly. JSON.stringify on a sorted
// object would reorder integer-shaped keys.
function serverCanonical(value) {
  if(Array.isArray(value))return '['+value.map(serverCanonical).join(',')+']';
  if(value&&typeof value==='object')return '{'+Object.keys(value).sort()
    .map(key=>JSON.stringify(key)+':'+serverCanonical(value[key])).join(',')+'}';
  return JSON.stringify(value);
}
export const issueDigest=issue=>hash(serverCanonical(issue)+'\n');
const payloadDigest=payload=>hash(serverCanonical({issue:payload.issue,assets:[...payload.assets].sort((a,b)=>a.path<b.path?-1:a.path>b.path?1:0)})+'\n');

function writeFailure(method,path,reason,revision=null) {
  const acknowledged=Number.isInteger(revision)&&revision>0;
  const error=new Error(`Site ${method} ${path} ${acknowledged?`acknowledged revision ${revision}, but verification failed`:'outcome unknown'} (${reason}); do not replay the write. Read back the target hash/revision before deciding.`);
  return Object.assign(error,{code:acknowledged?'WRITE_UNVERIFIED':'WRITE_OUTCOME_UNKNOWN',outcome:acknowledged?'acknowledged-unverified':'unknown',method,path,...(acknowledged?{revision}:{})});
}

function origin(value) {
  const u=new URL(value);
  if(u.protocol!=='https:'||u.username||u.password||u.pathname!=='/'||u.search||u.hash)throw new Error('Use the verified HTTPS Site origin');
  return u;
}
function imagePath(value) {
  return typeof value==='string'&&/^assets\/[A-Za-z0-9_./-]+\.(png|jpe?g|webp|gif|svg)$/.test(value)&&!value.split('/').some(x=>!x||x==='.'||x==='..'||x.startsWith('.'));
}
async function assetBytes(asset) {
  const stat=await lstat(asset.source_path);
  if(!stat.isFile()||stat.isSymbolicLink()||stat.size!==asset.size||stat.size>MAX_IMAGE)throw new Error('Prepared image is missing, changed or oversized');
  const bytes=await readFile(asset.source_path);
  const valid=asset.content_type==='image/png'?bytes.subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10])):
    asset.content_type==='image/jpeg'?bytes[0]===255&&bytes[1]===216:
    asset.content_type==='image/webp'?bytes.subarray(0,4).toString()==='RIFF'&&bytes.subarray(8,12).toString()==='WEBP':
    asset.content_type==='image/gif'?/^GIF8[79]a/.test(bytes.subarray(0,6).toString()):
    asset.content_type==='image/svg+xml'?/<svg\b/i.test(bytes.toString()):false;
  if(!valid||hash(bytes)!==asset.sha256)throw new Error('Prepared image content or digest differs');
  return bytes;
}
export async function loadPreparedBundle(bundleRoot,{check=true}={}) {
  const root=await realpath(resolve(bundleRoot));
  if(check)await runFile('python3',[join(project,'scripts/prepare_data_update.py'),'--check',root],{maxBuffer:65536});
  const [payloadBytes,packageBytes]=await Promise.all([readFile(join(root,'payload.json')),readFile(join(root,'packaging.json'))]);
  const payload=JSON.parse(payloadBytes),pack=JSON.parse(packageBytes);
  if(hash(payloadBytes)!==pack.payload_sha256||issueDigest(payload.issue)!==pack.issue_sha256)throw new Error('Prepared content fingerprint differs');
  if(!Array.isArray(payload.assets)||!Array.isArray(pack.assets)||payload.assets.length!==pack.assets.length)throw new Error('Prepared asset inventory differs');
  const sources=new Map(pack.assets.map(a=>[a.path,a]));
  const assets=[];
  for(const item of payload.assets) {
    const source=sources.get(item.path);
    if(!imagePath(item.path)||!source||!HASH.test(item.sha256)||!Number.isSafeInteger(item.size)||item.size<1||item.size>MAX_IMAGE||!Object.values(types).includes(item.content_type)||['sha256','size','content_type'].some(k=>source[k]!==item[k]))throw new Error('Prepared image inventory is invalid');
    const sourcePath=await realpath(source.source_path);
    const resources=await realpath(join(pack.project_root,'resources'));
    const rel=relative(resources,sourcePath);
    if(rel==='..'||rel.startsWith('..'+sep)||resolve(resources,rel)!==sourcePath)throw new Error('Prepared image is outside the project resources');
    const asset={...item,source_path:sourcePath};await assetBytes(asset);assets.push(asset);
  }
  return {root,payload,assets,pack};
}
export function siteRequest(siteURL,credential,fetcher,beforeWrite=()=>{}) {
  const base=origin(siteURL),token=parseCredential(credential);
  return async function request(path,{method='GET',body,type,allow404=false}={}) {
    const target = new URL(path, base);
    if (target.origin !== base.origin) throw new Error('Site request must use the verified origin');
    method=method.toUpperCase();
    const readOnly=method==='GET'||method==='HEAD',attempts=readOnly?3:1;
    if(!readOnly)beforeWrite();
    let response;
    for(let attempt=0;attempt<attempts;attempt++) {
      try {response=await fetcher(target,{method,body,redirect:'error',signal:AbortSignal.timeout(30000),headers:{'OAI-Sites-Authorization':`Bearer ${token}`,...(type?{'content-type':type}:{})}});}
      catch {
        if(!readOnly)throw writeFailure(method,path,'connection failure');
        if(attempt===attempts-1)throw new Error('Site connection failed; the credential was not logged');
        continue;
      }
      if(response.status>=500) {
        if(!readOnly)throw writeFailure(method,path,`HTTP ${response.status}`);
        if(attempt<attempts-1)continue;
      }
      break;
    }
    if(allow404&&response.status===404)return null;
    if(!response.ok)throw new Error(response.status===409?'Content revision conflict; read the current issue before retrying':`Site content request failed (${response.status})`);
    return response;
  };
}

async function requireDataAPI(request) {
  const service=await(await request('/api/status')).json();
  if(service.mode!=='data')throw new Error('The website data API is not deployed; prepared content was preserved');
  return service;
}

export async function siteCapabilities(siteURL, credential, fetcher = fetch) {
  const service = await requireDataAPI(siteRequest(siteURL, credential, fetcher));
  return {mode: service.mode, reading_contract_version: service.reading_contract_version ?? 0,
    interest_selection_version: service.interest_selection_version ?? 0, feed_content_version: service.feed_content_version ?? 0};
}

function checkLegacyWrite(service, {issue, assets}) {
  const episode = issue.podcast;
  if (issue.feed_content_version === 1 && !service.feed_content_version && (
    issue.additional_podcasts?.length || (episode && (!episode.lead || !episode.series || !episode.paragraphs.length || !episode.links.length))))
    throw new Error('This issue needs feed_content_version: 1 to show every returned episode. The complete issue was preserved.');
  if (issue.interest_selection_version === 1 && !service.interest_selection_version && issue.product.featured.length > 4)
    throw new Error('The existing site accepts only four featured items. The five-item issue is preserved for a site with interest_selection_version: 1.');
  if (issue.reading_contract_version !== 1 ||
      (Number.isInteger(service.reading_contract_version) && service.reading_contract_version >= 1)) return;
  const guidance = 'The audited package was preserved. Deploy a Worker with reading_contract_version: 1 before submitting it.';
  const titles = new Set();
  const paths = new Set();
  for (const group of ['featured', 'personal', 'quick', 'unselected']) {
    for (const item of issue.product[group]) {
      const key = item.url.replace(/\/+$/, '') + '\n' + item.title.trim();
      if (titles.has(key)) throw new Error('Legacy site rejects repeated product source/title. ' + guidance);
      titles.add(key);
      if ((group === 'featured' || group === 'personal') && item.image) paths.add(item.image.path);
    }
  }
  // The old Worker compares manifest paths with exactly these image references.
  for (const builder of issue.builders) if (builder.avatar) paths.add(builder.avatar);
  for (const person of issue.designers?.people ?? []) {
    if (person.avatar) paths.add(person.avatar);
    for (const post of person.posts) for (const image of post.images) paths.add(image.path);
  }
  for (const work of issue.design_inspiration ?? []) paths.add(work.image.path);
  if (assets.some(asset => !paths.has(asset.path)))
    throw new Error('Legacy site cannot bind an additional reading-edition image. ' + guidance);
}

export async function submitIssue({siteURL,credential,payload,assets,replace=false,resetHistory=null,
  allowCreate=true,firstPublicationOnly=false,fetcher=fetch,beforeWrite,beforeCommit=async()=>{}}) {
  const base=origin(siteURL),request=siteRequest(siteURL,credential,fetcher,beforeWrite);
  const day=payload.issue?.date;
  if(!/^\d{4}-\d{2}-\d{2}$/.test(day))throw new Error('Issue date is invalid');
  if(resetHistory!==null&&(resetHistory!==day||!replace))throw new Error('--reset-history must match the issue date and requires --replace');
  const service=await requireDataAPI(request);
  const beforeResponse=await request(`/api/issues/${day}`,{allow404:true});
  const previous=beforeResponse?await beforeResponse.json():null;
  const revision=beforeResponse?Number(beforeResponse.headers.get('x-issue-revision')):null;
  const digest=payloadDigest(payload);
  const sameBody=previous?.date===day&&issueDigest(previous)===issueDigest(payload.issue);
  const identical=sameBody&&(revision>0?beforeResponse.headers.get('x-issue-sha256')===digest:revision===0);
  if(identical&&Number.isSafeInteger(revision)&&revision>0&&!replace) {
    const index=await(await request('/api/issues')).json();
    const entry=index.issues?.find(row=>row.date===day);
    if(!index.dates?.includes(day)||entry?.revision!==revision||entry?.sha256!==digest)
      throw new Error('Published issue differs from the date index during verification');
    for(const asset of assets) {
      const response=await request(`/api/issues/${day}/assets/${asset.path.slice(7)}`);
      const bytes=Buffer.from(await response.arrayBuffer());
      if(response.headers.get('x-asset-sha256')!==asset.sha256||
          response.headers.get('content-type')!==asset.content_type||
          bytes.length!==asset.size||hash(bytes)!==asset.sha256)
        throw new Error('Published issue image differs from the prepared bundle');
    }
    const final=await request(`/api/issues/${day}`);
    if(Number(final.headers.get('x-issue-revision'))!==revision||
        final.headers.get('x-issue-sha256')!==digest||issueDigest(await final.json())!==issueDigest(payload.issue))
      throw new Error('Published issue changed during verification');
    return {schema_version:1,status:'unchanged',verification:'readback-only',
      verified_at:new Date().toISOString(),server_updated_at:entry.updated_at??null,
      site_url:base.origin,date:day,revision,latest:index.latest,dates:index.dates,
      uploaded_images:0,verified_images:assets.length,issue_sha256:issueDigest(payload.issue)};
  }
  if(!allowCreate||(firstPublicationOnly&&beforeResponse)) {
    return {status:beforeResponse?'conflict':'not_published',date:day,revision,site_url:base.origin};
  }
  if(previous&&!identical&&!replace)throw new Error('This date already has different content; an explicit --replace is required');
  if(previous&&(!Number.isInteger(revision)||revision<0))throw new Error('Site returned no valid issue revision');
  const reset=resetHistory===null?null:{date:day,expected_revision:revision,expected_sha256:beforeResponse?.headers.get('x-issue-sha256'),payload_sha256:payloadDigest(payload)};
  if(reset&&(!previous||revision<1||!HASH.test(reset.expected_sha256)))throw new Error('History reset requires an existing database issue and its current payload hash');
  checkLegacyWrite(service,payload);
  let uploaded=0,reused=0;
  for(const asset of assets) {
    const bytes=await assetBytes(asset);
    const found=await request(`/api/assets/${asset.sha256}`,{method:'HEAD',allow404:true});
    if(found&&Number(found.headers.get('content-length'))===asset.size) {reused++;continue;}
    await request(`/api/assets/${asset.sha256}`,{method:'PUT',body:bytes,type:asset.content_type});uploaded++;
  }
  await beforeCommit({day,origin:base.origin});
  const response=await request(`/api/issues/${day}`,{method:'PUT',type:'application/json',body:JSON.stringify({...payload,expected_revision:revision>0?revision:null,...(reset?{reset_history:reset}:{})})});
  let result;
  try {result=await response.json();}
  catch {throw writeFailure('PUT',`/api/issues/${day}`,'unreadable content receipt');}
  if(!result||!['created','updated','unchanged'].includes(result.status)||!Number.isInteger(result.revision)||result.revision<1)throw writeFailure('PUT',`/api/issues/${day}`,'invalid content receipt');
  if(reset&&(result.history_reset!==true||result.revision_count!==1))throw writeFailure('PUT',`/api/issues/${day}`,'history reset not confirmed');
  let index,verificationStep='issue readback request';
  try {
    const readback=await request(`/api/issues/${day}`);
    verificationStep='issue readback JSON';
    const saved=await readback.json();
    verificationStep='issue digest comparison';
    if(issueDigest(saved)!==issueDigest(payload.issue)||readback.headers.get('x-issue-sha256')!==digest)
      throw new Error('Saved issue readback differs');
    verificationStep='issue revision comparison';
    if(Number(readback.headers.get('x-issue-revision'))!==result.revision)throw new Error('Saved issue revision changed during verification');
    verificationStep='history readback comparison';
    if(reset&&(readback.headers.get('x-issue-revision-count')!=='1'||readback.headers.get('x-issue-asset-revision-count')===null||Number(readback.headers.get('x-issue-asset-revision-count'))!==(assets.length?1:0)||result.asset_revision_count!==(assets.length?1:0)))throw new Error('Saved issue still has old history or asset references');
    verificationStep='date list readback';
    index=await(await request('/api/issues')).json();
    if(!Array.isArray(index.dates)||!index.dates.includes(day))throw new Error('Saved issue is missing from the date list');
  } catch {throw writeFailure('PUT',`/api/issues/${day}`,verificationStep,result.revision);}
  return {schema_version:1,status:result.status==='unchanged'?'unchanged':'submitted',server_status:result.status,submitted_at:new Date().toISOString(),site_url:base.origin,date:day,revision:result.revision,latest:index.latest,dates:index.dates,uploaded_images:uploaded,reused_images:reused,issue_sha256:issueDigest(payload.issue),...(reset?{history_reset:true,revision_count:result.revision_count,asset_revision_count:result.asset_revision_count,reset_date:day,previous_revision:revision,previous_payload_sha256:reset.expected_sha256,reset_payload_sha256:reset.payload_sha256}:{})};
}
export async function importSnapshot({siteURL,credential,snapshotRoot,fetcher=fetch}) {
  const {verifyPublishedSnapshot,inspectSnapshot}=await import('./upload_snapshot.mjs');
  await verifyPublishedSnapshot(snapshotRoot);
  const snapshot=await inspectSnapshot(snapshotRoot),results=[];
  for(const day of [...snapshot.metadata.dates].sort()) {
    const record=snapshot.metadata.issues[day];
    const issue=JSON.parse(await readFile(join(snapshot.root,record.json),'utf8'));
    const assets=[];
    for(const [path,sha256] of Object.entries(record.assets)) {
      if(!imagePath(path))throw new Error('Historical issue image path is invalid');
      const source_path=join(snapshot.root,'assets',day,path.slice(7));
      const bytes=await readFile(source_path),content_type=types[path.split('.').pop().toLowerCase()];
      if(hash(bytes)!==sha256)throw new Error('Historical image content differs');
      assets.push({path,sha256,size:bytes.length,content_type,source_path});
    }
    const payload={issue,assets:assets.map(({source_path,...a})=>a)};
    results.push(await submitIssue({siteURL,credential,payload,assets,fetcher,replace:false}));
  }
  return {status:'imported',issue_count:results.length,dates:results.map(x=>x.date),results};
}
async function main() {
  const args={},flags=new Set();
  for(let i=2;i<process.argv.length;i++) {
    const key=process.argv[i];
    if(key==='--replace'||key==='--capabilities') {flags.add(key);continue;}
    if(!['--site-url','--bundle-root','--import-snapshot','--reset-history','--workflow-mode','--probe-day','--submit-intent'].includes(key)||!process.argv[i+1]||Object.hasOwn(args,key))throw new Error('Use --site-url with --bundle-root [--replace] or --import-snapshot');
    args[key]=process.argv[++i];
  }
  const mode=args['--workflow-mode'];
  if(flags.has('--capabilities')) {
    if(!args['--site-url']||Object.keys(args).length!==1||flags.size!==1)
      throw new Error('Use --capabilities with --site-url only');
    const service=await siteCapabilities(args['--site-url'],await readCredentialStdin());
    console.log(JSON.stringify(service));
    return;
  }
  if(!args['--site-url']||['--bundle-root','--import-snapshot','--probe-day'].filter(key=>args[key]).length!==1)
    throw new Error('Choose exactly one prepared bundle, historical snapshot import, or read-only probe');
  origin(args['--site-url']);
  if((mode&&!['create','verify'].includes(mode))||
      (mode&&(flags.has('--replace')||args['--import-snapshot']))||
      (Boolean(args['--submit-intent'])!==(mode==='create'))||
      (args['--probe-day']&&mode!=='verify'))
    throw new Error('Invalid workflow submit options');
  if(args['--reset-history']&&(!args['--bundle-root']||!flags.has('--replace')))throw new Error('--reset-history DATE requires --bundle-root and --replace');
  if(args['--bundle-root']&&!mode&&!flags.has('--replace')) {
    const bundle=await realpath(resolve(args['--bundle-root']));
    const credential=await readCredentialStdin();
    const child=spawnSync('python3',[join(project,'scripts/workflow.py'),'submit',
      '--bundle-dir',bundle,'--site-url',args['--site-url']],{
      input:credential,stdio:['pipe','inherit','inherit']
    });
    if(child.error||child.status===null)throw new Error('Workflow submit did not finish');
    process.exitCode=child.status;
    return;
  }
  let bundle;
  if(args['--bundle-root'])bundle=await loadPreparedBundle(args['--bundle-root']);
  const credential=await readCredentialStdin();
  let result;
  if(args['--probe-day']) {
    result=await probeIssue(args['--site-url'],credential,args['--probe-day']);
  } else if(bundle) {
    const requireToday=()=>{
      const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',
        year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
      if(bundle.payload.issue.date!==today)throw new Error('The issue date has ended; reconcile it without writing');
    };
    result=await submitIssue({siteURL:args['--site-url'],credential,payload:bundle.payload,
      assets:bundle.assets,replace:flags.has('--replace'),resetHistory:args['--reset-history']??null,
      allowCreate:mode!=='verify',firstPublicationOnly:mode==='create',beforeWrite:mode==='create'?requireToday:undefined,
      beforeCommit:async({day,origin:siteOrigin})=>{
        const rechecked=await loadPreparedBundle(bundle.root);
        if(rechecked.pack.payload_sha256!==bundle.pack.payload_sha256)
          throw new Error('Prepared bundle changed during submission');
        if(mode==='create') {
          requireToday();
          await saveIntent(args['--submit-intent'],{date:day,site_url:siteOrigin,
            bundle_dir:bundle.root,payload_sha256:bundle.pack.payload_sha256,
            started_at:new Date().toISOString()});
        }
      }});
    result.payload_sha256=bundle.pack.payload_sha256;
    if(!mode)await writeFile(join(bundle.root,'receipt.json'),JSON.stringify(result,null,2)+'\n');
  } else result=await importSnapshot({siteURL:args['--site-url'],credential,snapshotRoot:args['--import-snapshot']});
  process.stdout.write(JSON.stringify(result)+'\n');
}

async function probeIssue(siteURL,credential,day) {
  if(!/^\d{4}-\d{2}-\d{2}$/.test(day))throw new Error('Issue date is invalid');
  const request=siteRequest(siteURL,credential,fetch);
  await requireDataAPI(request);
  const response=await request(`/api/issues/${day}`,{allow404:true});
  if(!response)return {status:'not_published',date:day};
  const revision=Number(response.headers.get('x-issue-revision'));
  if(!Number.isSafeInteger(revision)||revision<1||(await response.json())?.date!==day)
    throw new Error('Issue readback has no valid database revision');
  return {status:'published_without_local_bundle',date:day,revision};
}

async function saveIntent(path,record) {
  const temporary=path+'.tmp-'+randomUUID();
  try {
    const file=await open(temporary,'wx',0o600);
    try {await file.writeFile(JSON.stringify(record)+'\n');await file.sync();}
    finally {await file.close();}
    // A second writer cannot replace unresolved evidence.
    await link(temporary,path);
    const directory=await open(dirname(path),'r');
    try {await directory.sync();}finally {await directory.close();}
  } finally {
    await unlink(temporary).catch(error=>{if(error.code!=='ENOENT')throw error;});
  }
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href)main().catch(error=>{process.stderr.write(error.message+'\n');process.exitCode=1;});
