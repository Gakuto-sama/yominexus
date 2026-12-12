"""Account-scoped Suwayomi streaming reader; never submits a download/import."""
from i18n import literal as _l
import secrets
import re
import threading
from time import monotonic, time_ns
from urllib.parse import urljoin, urlsplit
from requests_manager import ModuleAccessDenied, positive, source_allowed

LOCK = threading.RLock()
TICKETS = {}
TTL = 7200
MAX_TICKETS = 128


def page_number(value, count):
    if type(value) is not int or not 0 <= value < count:
        raise ValueError("Page invalide.")
    return value


class Reader:
    def __init__(self, database, settings, graph, request, inspect):
        self.database, self.graph, self.request, self.inspect = database, graph, request, inspect
        self.settings = settings
        self.service = settings.get("suwayomi", {})
        self.server = self.service.get("url", "")
        db = self.database()
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS mm_reader_progress(
                server TEXT NOT NULL, user TEXT NOT NULL, manga INTEGER NOT NULL, chapter INTEGER NOT NULL,
                page INTEGER NOT NULL, pages INTEGER NOT NULL, completed INTEGER NOT NULL, touched INTEGER NOT NULL,
                PRIMARY KEY(server,user,manga,chapter))""")
            db.commit()
        finally:
            db.close()

    def saved(self, user, manga):
        db = self.database()
        try:
            return db.execute("SELECT chapter,page,pages,completed,touched FROM mm_reader_progress "
                              "WHERE server=? AND user=? AND manga=? ORDER BY touched DESC",
                              (self.server, user, manga)).fetchall()
        finally:
            db.close()

    def chapters(self, body, account):
        manga = positive(body.get("mangaId"))
        info = self.inspect(manga)
        chapters = sorted(info["chapters"], key=lambda c: (c.get("chapterNumber") or 0, c["id"]))
        saved = self.saved(account["Id"], manga)
        by_id = {row[0]: row for row in saved}
        for chapter in chapters:
            row = by_id.get(chapter["id"])
            chapter.update(page=row[1] if row else None, pageCount=row[2] if row else None,
                           completed=bool(row[3]) if row else False)
        latest = next((row for row in saved if row[0] in {c["id"] for c in chapters}), None)
        resume = latest[0] if latest else (chapters[0]["id"] if chapters else None)
        if latest and latest[3]:
            index = next(i for i, c in enumerate(chapters) if c["id"] == latest[0])
            if index + 1 < len(chapters):
                resume = chapters[index + 1]["id"]
        return {"title": info["title"], "chapters": chapters,
                "hasProgress": latest is not None, "resumeChapterId": resume}

    def open(self, body, account):
        manga, chapter = positive(body.get("mangaId")), positive(body.get("chapterId"))
        info = self.inspect(manga)
        if chapter not in {c["id"] for c in info["chapters"]}:
            raise ValueError(_l('Ce chapitre n’appartient pas à cette série.'))
        data = self.graph(self.service, """mutation Pages($id:Int!){
            fetchChapterPages(input:{chapterId:$id}){chapter{name} pages}}""",
                          {"id": chapter})["fetchChapterPages"]
        pages = data["pages"]
        if not isinstance(pages, list) or not 1 <= len(pages) <= 2000:
            raise ValueError(_l('Aucune page disponible ou chapitre trop volumineux.'))
        # Only chapter-page endpoints on the configured Suwayomi origin are accepted.
        clean = []
        for index, value in enumerate(pages):
            target = urlsplit(urljoin(self.server + "/", value))
            base = urlsplit(self.server)
            expected = base.path.rstrip("/") + f"/api/v1/chapter/{chapter}/page/{index}"
            rest_page = re.fullmatch(re.escape(base.path.rstrip("/")) +
                rf"/api/v1/manga/{manga}/chapter/[0-9]+/page/{index}", target.path)
            if (target[:2] != base[:2] or not (target.path == expected or rest_page)
                    or target.query or target.fragment):
                raise ValueError(_l('Suwayomi a renvoyé une adresse de page non reconnue.'))
            clean.append(target.geturl())
        ticket = secrets.token_urlsafe(24)
        with LOCK:
            for key, value in list(TICKETS.items()):
                if value["expires"] <= monotonic():
                    del TICKETS[key]
            while len(TICKETS) >= MAX_TICKETS:
                del TICKETS[next(iter(TICKETS))]
            TICKETS[ticket] = {"user": account["Id"], "server": self.server, "manga": manga,
                               "source": info.get("sourceId"),
                               "chapter": chapter, "pages": clean, "expires": monotonic() + TTL,
                               "served": set()}
        previous = next((r for r in self.saved(account["Id"], manga) if r[0] == chapter), None)
        return {"ticket": ticket, "chapterId": chapter, "name": data["chapter"]["name"],
                "pageCount": len(pages), "page": min(previous[1], len(pages) - 1) if previous else 0,
                "completed": bool(previous[3]) if previous else False}

    def ticket(self, body, account):
        with LOCK:
            entry = TICKETS.get(str(body.get("ticket", "")))
            if (not entry or entry["expires"] <= monotonic() or entry["user"] != account["Id"]
                    or entry["server"] != self.server):
                raise ValueError(_l('Session de lecture expirée. Rouvrez le chapitre.'))
            if not source_allowed(self.settings, account, entry["source"]):
                raise ModuleAccessDenied(_l('Cette source Suwayomi est désactivée pour ce compte.'))
            entry["expires"] = monotonic() + TTL
            return entry

    def image(self, body, account):
        entry = self.ticket(body, account)
        page = page_number(body.get("page"), len(entry["pages"]))
        result = self.request(self.service, entry["pages"][page], image=True)
        with LOCK:
            entry["served"].add(page)
        return result

    def progress(self, body, account):
        entry = self.ticket(body, account)
        page = page_number(body.get("page"), len(entry["pages"]))
        with LOCK:
            if page not in entry["served"]:
                raise ValueError(_l('Cette page n’a pas encore été chargée.'))
        if type(body.get("completed")) is not bool:
            raise ValueError("Progression invalide.")
        completed = body["completed"] and page == len(entry["pages"]) - 1
        db = self.database()
        try:
            db.execute("INSERT OR REPLACE INTO mm_reader_progress VALUES(?,?,?,?,?,?,?,?)",
                       (self.server, account["Id"], entry["manga"], entry["chapter"], page,
                        len(entry["pages"]), int(completed), time_ns()))
            db.commit()
        finally:
            db.close()
        return {"saved": True}

    def handle(self, action, body, account):
        if action not in {"chapters", "open", "progress"}:
            raise ValueError(_l('Action de lecture inconnue.'))
        return getattr(self, action)(body, account)
