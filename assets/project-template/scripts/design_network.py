"""Use trusted DNS and certificate references for public fetches."""
import ipaddress
import json
import socket
import ssl
import time
from pathlib import Path
from urllib.parse import urlencode
import uuid
import daily_site as site
import public_fetch

SETTINGS = {'dns': 'cloudflare-doh', 'ca': 'certifi'}

def validate(value):
    site.require(value is None or value == SETTINGS, 'Only the fixed trusted public DNS and installed CA reference are supported')

def configured_transport(value, evidence_root):
    validate(value)
    if value is None:
        return public_fetch.fetch
    cache = {}
    context = None
    def tls_connection(host, address, timeout):
        nonlocal context
        if context is None:
            try:
                import certifi
                context = ssl.create_default_context(cafile=certifi.where())
            except (ImportError, OSError):
                raise site.ValidationError('Configured certificate bundle is unavailable') from None
        return public_fetch.PinnedHTTPS(host, address, timeout, context=context)
    def resolver(host, port, **kwargs):
        key = host.lower().rstrip('.')
        saved = cache.get(key)
        if saved and saved[0] > time.monotonic():
            addresses = saved[1]
        else:
            response = public_fetch.fetch('https://cloudflare-dns.com/dns-query?' + urlencode({'name':key,'type':'A'}),
                headers={'Accept':'application/dns-json'}, limit=65536, timeout=10,
                resolver=lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('1.1.1.1',443))],
                connection=tls_connection)
            data = json.loads(response['body'])
            site.require(data.get('Status') == 0 and any(q.get('name','').lower().rstrip('.') == key and q.get('type') == 1
                for q in data.get('Question',[])), 'Trusted DNS response does not match this host')
            answers = [row for row in data.get('Answer',[]) if row.get('type') == 1]
            addresses = sorted({row['data'] for row in answers})
            site.require(bool(addresses) and all(ipaddress.ip_address(a).is_global and not ipaddress.ip_address(a).is_multicast
                for a in addresses), 'Trusted DNS returned a non-public destination')
            ttl = min(300, max(0, min(int(row.get('TTL',0)) for row in answers)))
            cache[key] = (time.monotonic() + ttl, addresses)
            # Each query owns a new record; concurrent stages cannot overwrite evidence.
            import design_collect
            design_collect.save(Path(evidence_root)/'network-resolutions'/(uuid.uuid4().hex+'.json'),
                {'host':key,'resolved_at':design_collect.now(),'provider':'Cloudflare DNS over HTTPS',
                 'addresses':addresses,'response':data,'scope':'Process-only; TLS verified; original public-address and pinning checks apply'})
        return [(socket.AF_INET,socket.SOCK_STREAM,6,'',(a,port)) for a in addresses]
    def fetch(url, **kwargs):
        return public_fetch.fetch(url, resolver=resolver, connection=tls_connection, **kwargs)
    return fetch
