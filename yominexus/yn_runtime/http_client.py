"""Bounded upstream requests shared by the Jellyfin and manga integrations."""
import base64
import json
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from i18n import literal as _l


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


CLIENT = build_opener(NoRedirect())


def request(service, path, payload=None, image=False, jellyfin_token=None, archive_limit=0, consume=None, method=None, timeout=12):
    if not service.get("url"):
        raise ValueError(_l('Configure d’abord cette connexion dans Administration.'))
    base = service["url"]
    target = urljoin(base + "/", path)
    if urlsplit(target)[:2] != urlsplit(base)[:2]:
        raise ValueError(_l('Le serveur a renvoyé une page sur une origine différente.'))
    headers = {"Accept": "image/*" if image else "application/zip, application/octet-stream" if archive_limit or consume else "application/json"}
    if urlsplit(target).netloc == "graphql.anilist.co":
        headers["User-Agent"] = "YomiNexus/0.2.0 (+https://github.com/Gakuto-sama/yominexus)"
    if jellyfin_token:
        headers["Authorization"] = f'MediaBrowser Token="{jellyfin_token}"'
    elif service.get("mode") == "basic":
        values = f'{service.get("user", "")}:{service.get("secret", "")}'
        headers["Authorization"] = "Basic " + base64.b64encode(values.encode()).decode()
    elif service.get("mode") == "bearer":
        headers["Authorization"] = "Bearer " + service["secret"]
    elif service.get("mode") == "key":
        headers["X-API-Key"] = service["secret"]
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    with CLIENT.open(Request(target, data=data, headers=headers, method=method), timeout=timeout) as response:
        if consume is not None:
            return consume(response)
        media = response.headers.get_content_type()
        limit = (archive_limit or (16 if image else 4)) * 1024 * 1024
        body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError(_l('Réponse trop volumineuse.'))
        if image:
            if media == "image/jpg":
                media = "image/jpeg"
            if media not in {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}:
                raise ValueError(_l('Le lecteur a reçu un format d’image non pris en charge.'))
            return media, body
        return body if archive_limit else json.loads(body) if body else None
