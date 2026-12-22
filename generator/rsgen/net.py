"""Tiny stdlib HTTP helper for the web-firmware collectors.

These cheap managed switches speak cookie-auth + HTML tables; no session
machinery beyond a Cookie header (some need one login POST first).

POST is deliberately implemented over a raw socket as ONE write of
header+body: firmware confirmed in the field (MokerLink POE-G080GM,
/pse_port.cgi) reads the socket exactly once and hangs forever when the
body arrives as a second TCP segment — which is what urllib does.
"""
import socket, ssl, urllib.parse


def get(url, cookie=None, timeout=8):
    import urllib.request
    req = urllib.request.Request(url)
    if cookie:
        req.add_header('Cookie', cookie)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def post(url, data, cookie=None, timeout=8):
    body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data.encode()
    p = urllib.parse.urlparse(url)
    port = p.port or (443 if p.scheme == 'https' else 80)
    path = p.path or '/'
    if p.query:
        path += '?' + p.query
    head = (f'POST {path} HTTP/1.1\r\nHost: {p.netloc}\r\n'
            f'Content-Type: application/x-www-form-urlencoded\r\n'
            + (f'Cookie: {cookie}\r\n' if cookie else '')
            + f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n')
    s = socket.create_connection((p.hostname, port), timeout=timeout)
    if p.scheme == 'https':
        s = ssl.create_default_context().wrap_socket(s, server_hostname=p.hostname)
    try:
        s.sendall(head.encode() + body)          # ONE segment — see module doc
        chunks = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            chunks.append(b)
    finally:
        s.close()
    raw = b''.join(chunks)
    head_blob, _, body_blob = raw.partition(b'\r\n\r\n')
    status = head_blob.split(b'\r\n', 1)[0].decode('iso-8859-1', 'replace')
    code = int(status.split(' ')[1]) if len(status.split(' ')) > 1 else 0
    if code >= 400:
        raise RuntimeError(f'HTTP {code} posting {url}')
    if b'transfer-encoding: chunked' in head_blob.lower():
        out, i = b'', 0
        while i < len(body_blob):
            j = body_blob.index(b'\r\n', i)
            n = int(body_blob[i:j], 16)
            if not n:
                break
            out += body_blob[j + 2:j + 2 + n]
            i = j + 2 + n + 2
        body_blob = out
    return body_blob.decode('utf-8', 'replace')
