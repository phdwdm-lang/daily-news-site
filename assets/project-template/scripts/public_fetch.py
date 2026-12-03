"""Bounded public reads: validate and pin each address, including redirects."""
from __future__ import annotations
import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import urlsplit, urljoin
import daily_site as site

MAX_IMAGE = 16 * 1024 * 1024
class FetchError(site.ValidationError):
    def __init__(self, message, status=None):
        super().__init__(message); self.status = status

def public_address(url, resolver=socket.getaddrinfo, *, allow_http=False):
    site.source_url(url, 'public URL')
    p = urlsplit(url)
    port = 443 if p.scheme == 'https' else 80
    site.require((p.scheme == 'https' or allow_http) and p.port in (None, port) and not p.fragment,
                 'Expected public HTTPS, or opted-in HTTP, on the default port')
    addresses = {row[4][0] for row in resolver(p.hostname, port, type=socket.SOCK_STREAM)}
    site.require(bool(addresses), 'Host has no address')
    for address in addresses:
        ip = ipaddress.ip_address(address)
        site.require(ip.is_global and not ip.is_multicast and not (ip.version == 6 and ip.ipv4_mapped and not ip.ipv4_mapped.is_global), 'Non-public destination rejected')
    return p, sorted(addresses)[0]

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout, *, context=None):
        super().__init__(host, timeout=timeout, context=context or ssl.create_default_context()); self.address = address
    def connect(self):
        raw = socket.create_connection((self.address, 443), self.timeout)
        try: self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException: raw.close(); raise

class PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, timeout=timeout)
        self.address = address

    def connect(self):
        self.sock = socket.create_connection((self.address, 80), self.timeout)

def fetch(url, *, body=None, headers=None, limit=4*1024*1024, timeout=25,
          resolver=socket.getaddrinfo, connection=PinnedHTTPS, allow_http=False):
    site.require(not allow_http or (body is None and not headers),
                 'HTTP opt-in is only for public GET requests without caller headers')
    deadline = time.monotonic() + timeout
    initial = url
    for hop in range(6):
        p, address = public_address(url, resolver, allow_http=allow_http)
        remaining = deadline - time.monotonic()
        if remaining <= 0: raise TimeoutError('Public request timed out')
        factory = connection if p.scheme == 'https' else PinnedHTTP
        conn = factory(p.hostname, address, remaining)
        try:
            conn.request('POST' if body is not None else 'GET', p.path + ('?' + p.query if p.query else ''), body=body,
                         headers={'User-Agent':'DailyBriefing/1.0', 'Accept-Encoding':'identity', **(headers or {})})
            remaining = deadline - time.monotonic()
            if remaining <= 0: raise TimeoutError('Public request timed out')
            if conn.sock: conn.sock.settimeout(remaining)
            response = conn.getresponse()
            if response.status in (301,302,303,307,308):
                if body is not None or any(k.lower()=='authorization' for k in (headers or {})):
                    raise FetchError('Authenticated requests cannot redirect', response.status)
                location = response.getheader('Location')
                if not location: raise FetchError('Redirect has no destination')
                url = urljoin(url, location)
                continue
            if response.status != 200 and not (response.status == 206 and (headers or {}).get('Range')): raise FetchError('HTTP request failed', response.status)
            if int(response.getheader('Content-Length') or 0) > limit: raise FetchError('Response exceeds size limit')
            chunks=[]; size=0
            while True:
                remaining=deadline-time.monotonic()
                if remaining <= 0: raise TimeoutError('Public request timed out')
                if conn.sock: conn.sock.settimeout(remaining)
                chunk=response.read(min(65536,limit+1-size))
                if not chunk: break
                size+=len(chunk)
                if size>limit: raise FetchError('Response exceeds size limit')
                chunks.append(chunk)
            return {'body':b''.join(chunks),'url':url,'requested_url':initial,'content_type':response.getheader('Content-Type') or '',
                    'request_id':response.getheader('x-request-id'),'status':response.status}
        except http.client.HTTPException:
            raise FetchError('Invalid or incomplete HTTP response') from None
        finally: conn.close()
    raise FetchError('Too many redirects')
