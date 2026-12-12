"""Browser sessions for the administration; the connector uses separate authentication."""
from i18n import literal as _l
import base64
import hashlib
import hmac
import ipaddress
import os
import secrets
import i18n
import threading
from http.cookies import SimpleCookie
from time import monotonic
from urllib.parse import parse_qs, urlsplit
from html import escape

LOCK = threading.RLock()
SESSIONS = {}
ATTEMPTS = {}
CSRF_KEY = secrets.token_bytes(32)

def form_token(handler):
    value = token(handler)
    pending = None
    if not value:
        try:
            jar = SimpleCookie(handler.headers.get("Cookie", ""))
            value = jar["mm_form"].value if "mm_form" in jar else ""
        except Exception:
            value = ""
        if not value and handler.command == "GET" and (handler.path.startswith("/auth/") or handler.path.startswith("/admin")):
            value = secrets.token_urlsafe(32)
            secure = "; Secure" if os.environ.get("MANGA_EXTERNAL_HTTPS") == "true" else ""
            pending = f"mm_form={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age=600{secure}"
    return (hmac.new(CSRF_KEY,value.encode(),hashlib.sha256).hexdigest() if value else ""), pending

def client_ip(handler):
    peer = handler.client_address[0]
    try:
        networks = [ipaddress.ip_network(x.strip(),strict=False) for x in os.environ.get("MANGA_TRUSTED_PROXY", "").split(",") if x.strip()]
        address = ipaddress.ip_address(peer)
        if not any(address in network for network in networks):return peer
        chain = [ipaddress.ip_address(x.strip()) for x in handler.headers.get("X-Forwarded-For", "").split(",") if x.strip()]
        for address in reversed(chain):
            if not any(address in network for network in networks):return str(address)
    except ValueError:
        pass
    return peer



def cookie(value, lifetime=28800):
    secure = '; Secure' if os.environ.get('MANGA_EXTERNAL_HTTPS') == 'true' else ''
    return f'mm_admin={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={lifetime}{secure}'


def token(handler):
    try:
        jar = SimpleCookie(handler.headers.get('Cookie', ''))
        return jar['mm_admin'].value if 'mm_admin' in jar else ''
    except Exception:
        return ''


def fingerprint(settings):
    return settings.get('admin_access', {}).get('digest', 'bootstrap')


def session(handler, settings):
    key = hashlib.sha256(token(handler).encode()).hexdigest()
    with LOCK:
        value = SESSIONS.get(key)
        if value and value[0] > monotonic() and value[1] == fingerprint(settings):
            return True
        SESSIONS.pop(key, None)
    return False


def issue(handler, settings):
    value = secrets.token_urlsafe(32)
    with LOCK:
        old = hashlib.sha256(token(handler).encode()).hexdigest()
        SESSIONS.pop(old, None)
        for key, entry in list(SESSIONS.items()):
            if entry[0] <= monotonic():
                SESSIONS.pop(key, None)
        if len(SESSIONS) >= 128:
            SESSIONS.pop(next(iter(SESSIONS)))
        SESSIONS[hashlib.sha256(value.encode()).hexdigest()] = (monotonic() + 28800, fingerprint(settings))
    return cookie(value)


def screen(title, fields, action, csrf, message='', subtitle='', extra=''):
    return ('<!doctype html><html lang="'+i18n.CURRENT.get()+'"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>' + escape(title) + ' · YomiNexus</title><link rel="stylesheet" href="/style.css"></head>'
            '<body class="mm-admin mm-auth-page"><main class="mm-auth-screen"><p>YomiNexus</p><h1>' + escape(title) + '</h1><p>' + escape(subtitle) + '</p>'
            + ('<p role="alert">' + escape(message) + '</p>' if message else '')
            + extra + '<form method="post" action="' + action + '"><input type="hidden" name="csrf" value="' + csrf + '">' + fields + '</form></main></body></html>')


def login(handler, settings, csrf, verify):
    """Handle login/logout endpoints. Returns False for other routes."""
    path = urlsplit(handler.path).path
    if path not in {'/auth/login', '/auth/logout'}:
        return False
    if path == '/auth/logout':
        if handler.command != 'POST':
            handler.send(405, _l('Utilisez le bouton de déconnexion.'))
            return True
    message = ''
    code = 200
    if handler.command == 'POST':
        try:
            size = int(handler.headers.get('Content-Length', '0'))
            if not 0 < size <= 4096:
                raise ValueError()
            values = parse_qs(handler.rfile.read(size).decode(), keep_blank_values=True, max_num_fields=8)
            values = {k: v[0] for k, v in values.items()}
            if not csrf or not hmac.compare_digest(values.get('csrf', ''), csrf):
                raise ValueError()
        except (ValueError, UnicodeError):
            handler.send(400, _l('Rechargez la page avant de recommencer.'))
            return True
        if path == '/auth/logout':
            with LOCK:
                SESSIONS.pop(hashlib.sha256(token(handler).encode()).hexdigest(), None)
            handler.send(303, b'', headers={'Location': '/auth/login', 'Set-Cookie': cookie('', 0)})
            return True
        ip = client_ip(handler)
        with LOCK:
            for key, entry in list(ATTEMPTS.items()):
                if entry[1] <= monotonic():
                    ATTEMPTS.pop(key, None)
            count, until = ATTEMPTS.get(ip, (0, monotonic() + 60))
            if count >= 10 or (len(ATTEMPTS) >= 1024 and ip not in ATTEMPTS):
                handler.send(429, _l('Trop de tentatives. Réessayez dans une minute.'), headers={'Retry-After': '60'})
                return True
            ATTEMPTS[ip] = (count + 1, until)
        user, password = values.get('username', ''), values.get('password', '')
        access = settings.get('admin_access')
        valid = (verify(access, user, password) if access else
                 hmac.compare_digest(user.encode(), b'admin') and hmac.compare_digest(password.encode(), handler.server.admin_password.encode()))
        if valid:
            with LOCK:
                ATTEMPTS.pop(ip, None)
            handler.send(303, b'', headers={'Location': '/admin' if access else '/admin/setup', 'Set-Cookie': issue(handler, settings)})
            return True
        message, code = (_l('Identifiant ou mot de passe incorrect.'), 401)
    fields = _l('<label>Identifiant<input name="username" autocomplete="username" required maxlength="64"></label><label>Mot de passe<input name="password" type="password" autocomplete="current-password" required maxlength="256"></label><button>Se connecter</button>')
    subtitle = _l('Connectez-vous à votre administration.') if settings.get('admin_access') else _l('Utilisez les accès initiaux de votre installation pour créer votre compte.')
    handler.send(code, screen(_l('Connexion'), fields, '/auth/login', csrf, message, subtitle))
    return True


def authorize(handler, settings):
    allowed = session(handler, settings)
    # Initial installation can also be opened using the Docker bootstrap secret.
    if not allowed and not settings.get('admin_access'):
        expected = 'Basic ' + base64.b64encode(('admin:' + handler.server.admin_password).encode()).decode()
        allowed = hmac.compare_digest(handler.headers.get('Authorization', '').encode(), expected.encode())
    if not allowed:
        handler.send(303, b'', headers={'Location': '/auth/login'})
        return False
    if not settings.get('admin_access') and urlsplit(handler.path).path != '/admin/setup':
        handler.send(303, b'', headers={'Location': '/admin/setup'})
        return False
    if settings.get('admin_access') and not settings.get('setup_completed') and urlsplit(handler.path).path not in {'/admin/setup', '/admin/connections', '/admin/libraries'}:
        handler.send(303, b'', headers={'Location': '/admin/setup'})
        return False
    return True


def same_origin(handler):
    """Reject browser POSTs from another origin, including opaque sandbox origins."""
    origin = handler.headers.get('Origin')
    if origin is None:
        return True  # Non-browser integrations still need their CSRF token.
    try:
        parsed = urlsplit(origin)
        return parsed.scheme in {'http', 'https'} and parsed.netloc.lower() == handler.headers.get('Host', '').lower() and not parsed.username and not parsed.password and parsed.path in {'', '/'} and not parsed.query and not parsed.fragment
    except ValueError:
        return False
