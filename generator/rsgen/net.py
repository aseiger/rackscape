"""Tiny stdlib HTTP helper for the web-firmware collectors.

These cheap managed switches speak cookie-auth + HTML tables; no session
machinery beyond a Cookie header (some need one login POST first).
"""
import urllib.request, urllib.parse


def get(url, cookie=None, timeout=8):
    req = urllib.request.Request(url)
    if cookie:
        req.add_header('Cookie', cookie)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def post(url, data, cookie=None, timeout=8):
    body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data.encode()
    req = urllib.request.Request(url, data=body)
    req.add_header('Content-Type', 'application/x-www-form-urlencoded')
    if cookie:
        req.add_header('Cookie', cookie)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')
