import assert from 'node:assert/strict';
import test from 'node:test';
import {mkdtemp, mkdir, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {fileURLToPath} from 'node:url';
import {join} from 'node:path';
import {spawnSync} from 'node:child_process';
import {findBundle} from '../scripts/verify_published_edition.mjs';

test('match observed revision, issue hash, payload hash and origin across same-day runs', async t => {
  const root = await mkdtemp(join(tmpdir(), 'edition-receipts-'));
  t.after(() => rm(root, {recursive:true, force:true}));
  const date = '2026-04-10';
  const observed = {site_url:'https://example.org',revision:2,issue_sha256:'b'.repeat(64),payload_sha256:'c'.repeat(64)};
  for (const [name, revision] of [['first',1], ['revision',2]]) {
    const run = join(root,date,name), bundle = join(run,'data-update');
    await mkdir(bundle,{recursive:true});
    await writeFile(join(run,'run.json'),JSON.stringify({date,id:name}));
    if (revision === 2) await writeFile(join(bundle,'receipt.json'),'{interrupted');
    const filename = revision === 1 ? 'receipt.json' : 'reconciled-receipt.json';
    await writeFile(join(bundle,filename),JSON.stringify({...observed,date,revision,schema_version:1,status:'unchanged'}));
  }
  assert.equal((await findBundle(root,date,observed)).run,join(root,date,'revision'));
  for (const override of [{revision:3},{payload_sha256:'other'},{issue_sha256:'other'},{site_url:'https://other.example'}])
    await assert.rejects(findBundle(root,date,{...observed,...override}), /no matching local receipt/);
});

test('post copy belongs to its own author, time and link even when all words occur on the page', () => {
  const posts = ['one','two'].map((p,i) => ({url:'https://example.org/'+p,paragraphs:[p],published_at:'2026-04-01T00:0'+i+':00Z'}));
  const issue = {date:'2026-04-02',overview:{highlights:[]},product:{featured:[],personal:[],quick:[],unselected:[]},
    builders:[{author:'Example',publication:{posts}}]};
  function compare(reverse) {
    const entries = posts.map((p,i) => '<div class="person-entry"><div class="person-entry-meta"><time datetime="'+
      new Date(p.published_at).toISOString()+'"></time><a href="'+p.url+'">X</a></div><p>'+posts[reverse ? 1-i : i].paragraphs[0]+'</p></div>');
    const markup = '<div id="people-panel-builders"><article class="person-sheet" aria-label="Example 的动态">'+entries.join('')+'</article></div>';
    return spawnSync('python3',[fileURLToPath(new URL('../scripts/check_edition_markup.py',import.meta.url))],
      {input:JSON.stringify({issue,markup}),encoding:'utf8'});
  }
  assert.equal(JSON.parse(compare(false).stdout).builders.length,2);
  const wrong = compare(true);
  assert.notEqual(wrong.status,0);
  assert.match(wrong.stderr,/Wrong post text/);
});
