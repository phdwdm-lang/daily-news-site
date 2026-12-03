#!/usr/bin/env python3
"""Fetch selected public images, retain provenance, and reuse verified identity assets."""
import argparse
from datetime import datetime, timezone
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import tempfile
from daily_site import DEFAULT_ASSETS_ROOT, ValidationError, image_size, source_url, site_lock, write_file, canonical


def fetch_asset(url, identity, source, root=DEFAULT_ASSETS_ROOT, refresh=False, *, transport=None):
    source_url(url,'image URL');source_url(source,'source page')
    root=Path(root);index_file=root/'asset-index.json'
    with site_lock(root):
        index=json.loads(index_file.read_text()) if index_file.exists() else {'schema_version':1,'items':{}}
        cached=index['items'].get(identity)
        if cached and not refresh:
            path=root/cached['path']
            if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==cached['sha256']:
                return {'status':'cached',**cached}
        from public_fetch import fetch, MAX_IMAGE
        response=(transport or fetch)(url,limit=MAX_IMAGE)
        payload=response['body'];final_url=response['url']
        suffix=('.png' if payload.startswith(b'\x89PNG') else '.jpg' if payload.startswith(b'\xff\xd8') else '.webp' if payload[:4]==b'RIFF' and payload[8:12]==b'WEBP' else None)
        if suffix is None:raise ValidationError('只接收实际PNG/JPEG/WebP图片，拒绝网页或未知文件')
        digest=hashlib.sha256(payload).hexdigest();relative='assets/cache/'+digest[:24]+suffix
        target=root/relative;target.parent.mkdir(parents=True,exist_ok=True)
        temporary=None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent,suffix=suffix,delete=False) as handle:
                temporary=Path(handle.name);handle.write(payload);handle.flush();os.fsync(handle.fileno())
            width,height=image_size(temporary)
            os.replace(temporary,target)
            item={'identity':identity,'source_page':source,'asset_url':url,'resolved_url':final_url,'path':relative,'width':width,'height':height,'sha256':digest,'fetched_at':datetime.now(timezone.utc).isoformat(),'visual_verified':False}
            index['items'][identity]=item
            write_file(index_file,canonical(index))
            return {'status':'fetched',**item}
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)


def fetch_for_design_run(url,identity,source,root,refresh,run_dir):
    import daily_site as site, design_collect, design_network, workflow
    run=run_dir.resolve();site.require(run.is_relative_to(root.resolve().parent/'data/runs'),'Design run must belong to this project')
    with workflow.lock(run):
        state=workflow.load(run)
        site.require(state['run'].get('design_contract_version') in (1,2),'Run has no frozen design contract')
        site.require(not any(state['phases'].get(p,{}).get('status')=='complete' for p in ('prepared','submitted')),'Do not change prepared or submitted inputs')
        snapshot=site.load_json(run/'design/config.json')
        transport=partial(design_network.configured_transport(snapshot['config'].get('network'),run/'design'),
                          allow_http=True)
        try:return fetch_asset(url,identity,source,root,refresh,transport=transport)
        finally:design_collect.refresh_sources(run)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url');parser.add_argument('--identity',required=True);parser.add_argument('--source',required=True);parser.add_argument('--assets-root',type=Path,default=DEFAULT_ASSETS_ROOT);parser.add_argument('--refresh',action='store_true')
    parser.add_argument('--run-dir',type=Path,help='Use this frozen design run network reference for selected design images')
    args=parser.parse_args()
    try:
        if args.run_dir is not None:
            result=fetch_for_design_run(args.url,args.identity,args.source,args.assets_root,args.refresh,args.run_dir)
        else:result=fetch_asset(args.url,args.identity,args.source,args.assets_root,args.refresh)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (OSError,ValueError) as exc:parser.exit(1,json.dumps({'status':'error','message':str(exc)},ensure_ascii=False)+'\n')


if __name__=='__main__':main()
