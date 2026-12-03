// Read the authoritative revision for the requested date before choosing local evidence.
import assert from 'node:assert/strict';
import {access, readFile, readdir, rename, writeFile} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {join, resolve} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {parseArgs} from 'node:util';
import vm from 'node:vm';
import {spawnSync} from 'node:child_process';
import {issueDigest, loadPreparedBundle, siteRequest, submitIssue} from './upload_issue.mjs';
import {readCredentialStdin} from './site_access.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const json = async path => JSON.parse(await readFile(path, 'utf8'));
async function defaultWebDir() {
  const checkout = join(root, 'deployment/deploy-source/web');
  try { await access(join(checkout, 'site.js')); return checkout; }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
  return join(root, 'skills/daily-news-site/assets/site-template/web');
}
async function optional(path, {receipt=false}={}) {
  try { return await json(path); }
  catch (error) { if (error.code === 'ENOENT' || (receipt && error instanceof SyntaxError)) return null; throw error; }
}

export async function findBundle(runsRoot, day, observed) {
  const folder = join(runsRoot, day);
  const matches = [];
  for (const entry of await readdir(folder, {withFileTypes:true})) {
    if (!entry.isDirectory()) continue;
    const run = join(folder, entry.name);
    const meta = await optional(join(run, 'run.json'));
    if (meta?.date !== day || meta.id !== entry.name) continue;
    // Both standard layouts and separately named correction bundles keep the receipt next to the payload.
    for (const directory of await readdir(run, {withFileTypes:true})) {
      if (!directory.isDirectory()) continue;
      const bundle = join(run, directory.name);
      for (const name of ['receipt.json', 'reconciled-receipt.json']) {
        const receipt = await optional(join(bundle, name), {receipt:true});
        if (receipt?.schema_version !== 1 || !['submitted','unchanged'].includes(receipt.status)) continue;
        if (receipt.date === day && Object.entries(observed).every(([k,v]) => receipt[k] === v)) {
          matches.push({run, bundle, receipt});
        }
      }
    }
  }
  if (!matches.length) throw new Error(day + ' revision ' + observed.revision + ' has no matching local receipt');
  return matches.sort((a,b) => Number(b.receipt.status === 'submitted') - Number(a.receipt.status === 'submitted') ||
    a.bundle.localeCompare(b.bundle))[0];
}

async function renderChecked(issue, request, origin, webDir) {
  const shell = await (await request('/')).text();
  const scripts = [...shell.matchAll(/<script\b[^>]*\bsrc=["']([^"']+)["']/gi)].map(m => new URL(m[1], origin));
  const context = vm.createContext({URL, URLSearchParams});
  for (const name of ['people.js','site.js']) {
    const source = scripts.find(url => url.pathname.split('/').at(-1) === name);
    assert.ok(source && source.origin === origin, 'Missing same-site renderer ' + name);
    const trusted = await readFile(join(webDir, name));
    const online = Buffer.from(await (await request(source.pathname + source.search)).arrayBuffer());
    assert.ok(online.equals(trusted), 'Published renderer differs from local ' + name);
    vm.runInContext(trusted.toString(), context, {filename:name});
  }
  const markup = context.DailyNewsClient.renderIssue(issue).html;
  const result = spawnSync('python3', [join(root,'scripts/check_edition_markup.py')], {
    input:JSON.stringify({issue, markup}), encoding:'utf8', maxBuffer:16*1024*1024
  });
  if (result.status !== 0) throw new Error(result.stderr || result.error?.message || 'Edition item comparison failed');
  return JSON.parse(result.stdout);
}

export async function verify({siteURL, day, runsRoot, webDir, credential, fetcher=fetch}) {
  assert.match(day, /^\d{4}-\d{2}-\d{2}$/);
  const request = siteRequest(siteURL, credential, fetcher);
  const response = await request('/api/issues/' + day);
  const issue = await response.json();
  assert.equal(issue.date, day);
  const revision = Number(response.headers.get('x-issue-revision'));
  assert.ok(Number.isSafeInteger(revision) && revision > 0, 'Missing revision');
  const observed = {site_url:new URL(siteURL).origin, revision, payload_sha256:response.headers.get('x-issue-sha256'), issue_sha256:issueDigest(issue)};
  const {run, bundle} = await findBundle(runsRoot, day, observed);
  const {payload, assets, pack} = await loadPreparedBundle(bundle);
  assert.deepEqual(payload.issue, issue, 'Local prepared issue differs from online');
  // Historical data lacks per-post copy and explicit candidate identities.
  const currentContract = issue.reading_contract_version === 1 && issue.interest_selection_version === 1;
  const rows = currentContract ? await renderChecked(issue, request, observed.site_url, webDir) : {};
  let designRSS = null;
  if (currentContract) {
    const audit = spawnSync('python3', ['-B', join(root,'scripts/editorial_coverage.py'),'--run-dir',run,'--issue',pack.issue_path],
      {encoding:'utf8',maxBuffer:4*1024*1024});
    if (audit.status !== 0) throw new Error(audit.stderr || audit.stdout || 'Source accounting failed');
    const coverage = JSON.parse(audit.stdout);
    assert.equal(coverage.status, 'covered', 'Current edition lacks source accounting');
    designRSS = coverage.design_rss;
  }
  const readback = await submitIssue({siteURL, credential, payload, assets, allowCreate:false, fetcher,
    beforeWrite() { throw new Error('Only readback is allowed'); }});
  assert.equal(readback.verification, 'readback-only', 'Edition changed during verification');
  assert.equal(readback.revision, revision, 'Edition revision changed during verification');
  const report = {status:currentContract ? 'verified' : 'archive_data_verified',date:day,...observed,run,verified_at:readback.verified_at,
    site_latest_date:readback.latest,verified_assets:readback.verified_images,design_rss:designRSS,
    counts:currentContract ? Object.fromEntries(['headlines','interests','builders','designers','podcasts','works','briefs'].map(k => [k,rows[k]?.length || 0])) : null,items:rows};
  const reportPath = join(bundle,'edition-readback-r'+revision+'.json');
  const temp = reportPath + '.' + randomUUID() + '.tmp';
  await writeFile(temp, JSON.stringify(report,null,2)+'\n', {flag:'wx'});
  await rename(temp,reportPath);
  return {reportPath, ...report};
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    const {values} = parseArgs({options:{'site-url':{type:'string'},date:{type:'string'},'runs-root':{type:'string'},'web-dir':{type:'string'}}});
    const {items, ...summary} = await verify({siteURL:values['site-url'],day:values.date,runsRoot:values['runs-root'] || join(root,'data/runs'),
      webDir:values['web-dir'] || await defaultWebDir(),credential:await readCredentialStdin()});
    console.log(JSON.stringify(summary,null,2));
  } catch (error) { console.error(error.message); process.exitCode = 1; }
}
