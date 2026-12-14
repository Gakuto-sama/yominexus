"""Server-rendered administration. No service secret is rendered in HTML."""
from i18n import literal as _l
from contextlib import closing
from html import escape
import admin_auth
import artwork
import i18n
from requests_manager import module_allowed, quota_exempt, REQUEST_ADMIN

VERSION = "0.2.0"
ROUTES = {"/admin": ("Vue d’ensemble", "Connexions, bibliothèques et activité de votre module."),
          "/admin/setup": ("Configuration guidée", "Préparez vos services, vos bibliothèques et vos accès."),
          "/admin/connections": ("Connexions", "Vos services, une configuration claire."),
          "/admin/libraries": ("Bibliothèques et lecture", "Choisissez où retrouver vos mangas et Webtoons."),
          "/admin/users": ("Gestion des utilisateurs", "Comptes Jellyfin, autorisations et téléchargement automatique."),
          "/admin/search": ("Rechercher et demander", "Choisissez une source et les chapitres à télécharger."),
          "/admin/following": ("Séries suivies", "Vérification des nouvelles sorties."),
          "/admin/activity": ("Activité", "Demandes, décisions et opérations enregistrées."),
          "/admin/settings": ("Paramètres", "Compte administrateur, sauvegardes et diagnostic."),
          "/admin/system": ("Paramètres", "Compte administrateur, sauvegardes et diagnostic.")}
MODES = {"jellyfin": ["key"], "suwayomi": ["none", "basic", "bearer"],
         "komga": ["key", "basic"], "komf": ["none", "basic", "bearer"]}
NAMES = {"jellyfin": "Jellyfin", "suwayomi": "Suwayomi", "komga": "Komga", "komf": "Komf"}
LABELS = {"none": "Sans authentification", "key": "Clé API", "basic": "Identifiant et mot de passe", "bearer": "Jeton Bearer"}
DESCRIPTIONS = {"jellyfin": "Le serveur qui présente vos bibliothèques. Obligatoire pour le connecteur.",
                "suwayomi": "Recherche, demandes et lecture directe. Facultatif pour vos livres locaux.",
                "komga": "Organisation des bibliothèques, séries et tomes existants, catalogue et pages de lecture.",
                "komf": "Enrichissement des métadonnées et couvertures Komga. Son absence ne bloque pas la lecture."}


def esc(value):
    return escape(str(value), quote=True)


def field(name, label, value="", kind="text", note=""):
    label = _l(label)
    return f'<label>{esc(label)}<input name="{esc(name)}" type="{kind}" value="{esc(value)}" autocomplete="{"new-password" if kind == "password" else "off"}"></label>' + (f'<small>{esc(note)}</small>' if note else '')


def form(csrf, action, body, path):
    return f'<form method="post" action="{path}"><input type="hidden" name="csrf" value="{csrf}"><input type="hidden" name="action" value="{action}">{body}</form>'


def service_requirements(path, settings=None, health=None, compact=False):
    dependencies = {'/admin/libraries': [('jellyfin', _l('nécessaire · bibliothèques'), False), ('komga', 'facultatif · catalogue', False)], '/admin/requests': [('jellyfin', _l('nécessaire · comptes et lecture'), False), ('suwayomi', _l('nécessaire · téléchargement'), False), ('komga', _l('facultatif · compléments'), False)], '/admin/search': [('suwayomi', _l('nécessaire · recherche et chapitres'), False), ('jellyfin', _l('nécessaire · publication et lecture'), False)], '/admin/users': [('jellyfin', _l('nécessaire · comptes'), False), ('suwayomi', _l('pour les téléchargements'), False)], '/admin/volumes': [('jellyfin', _l('comptes et demandes'), False), ('suwayomi', _l('chapitres téléchargés'), False), ('komga', _l('catalogue après assemblage · à raccorder'), True), ('komf', _l('facultatif · jaquettes · à raccorder'), True)], '/admin/volumes/chapters': [('suwayomi', _l('nécessaire · recherche et téléchargement'), False), ('komga', _l('nécessaire · comparaison des chapitres'), False)], '/admin/volumes/tomes': [('suwayomi', _l('nécessaire · chapitres téléchargés'), False), ('komga', _l('nécessaire · catalogue des tomes'), False), ('jellyfin', _l('nécessaire · publication et lecture'), False), ('komf', _l('facultatif · métadonnées et jaquettes'), False)], '/admin/connections': [(name, _l('à configurer selon vos usages'), False) for name in NAMES], '/admin/setup': [('jellyfin', _l('nécessaire à l’intégration'), False), ('suwayomi', _l('facultatif · demandes'), False), ('komga', 'facultatif · catalogue', False), ('komf', _l('facultatif · métadonnées'), False)]}
    rows = dependencies.get(path, [])
    if not rows:
        return ''
    items = []
    for name, role, future in rows:
        if path == '/admin/volumes' and (settings or {}).get('assembly', {}).get('enabled'):
            future = False
            role = {'komga': _l('nécessaire · catalogue des tomes'), 'komf': _l('facultatif · métadonnées et jaquettes')}.get(name, role)
        configured = bool((settings or {}).get(name, {}).get('url'))
        checked = (health or {}).get(name)
        state = 'pending' if future or not configured or not checked else checked['state']
        if checked and checked['state'] == 'down':
            state = 'down'
        label = (_l('Fonction à raccorder') if future else 'Utilisable' if state == 'up' else checked.get('label', _l('Indisponible')) if checked else _l('Configuré · à vérifier') if configured else _l('À configurer'))
        items.append(f'<a class="mm-service-hint mm-service-{state}" href="/admin/connections#{name}"><strong>{NAMES[name]}</strong><span>{esc(_l(role))} · {esc(_l(label))}</span></a>')
    note = (_l('<small>Assemblage disponible pour les sommaires approuvés. Métadonnées et jaquettes selon les fournisseurs.</small>') if (settings or {}).get('assembly', {}).get('enabled') else _l('<small>Correspondances : MangaDex actuellement. Activez une sortie d’assemblage pour raccorder le parcours.</small>')) if path == '/admin/volumes' else ''
    if compact:
        return _l('<aside class="mm-dependencies" aria-label="Services pour cette action"><small>Services nécessaires</small><div>') + ''.join(items) + '</div></aside>'
    return _l('<aside class="mm-dependencies" aria-label="Services utilisés"><small>Services utilisés · vert : utilisable · orange : à préparer · rouge : indisponible</small><div>') + ''.join(items) + _l('</div><small>Connexion contrôlée au chargement, résultat conservé au maximum une minute. Le vert ne garantit pas chaque opération chez les fournisseurs.</small>') + note + '</aside>'


def shell(title, subtitle, body, active="/admin", notice="", error=False, settings=None, health=None, header_actions="", show_services=True):
    navigation = [('/admin', _l('Accueil')), ('/admin/setup', _l('Configuration guidée')), ('/admin/search', _l('Rechercher et demander')), ('/admin/series', _l('Fiches manga et demandes')), ('/admin/settings', _l('Paramètres'))]
    installing = bool((settings or {}).get('admin_access')) and not (settings or {}).get('setup_completed')
    if installing:
        navigation = [('/admin/setup', _l('Installation')), ('/admin/connections', '1 · Services'), ('/admin/libraries', _l('2 · Bibliothèques'))]
        if active != '/admin/setup':
            body = _l('<p class="mm-alert">Installation en cours. <a href="/admin/setup">Revenir aux étapes →</a></p>') + body
    if active == '/admin/volumes':
        active = '/admin/volumes?mode=chapters' if title == _l('Trouver les chapitres manquants') else '/admin/volumes?mode=tomes'
    nav_active = '/admin/series' if active.startswith('/admin/volumes?') else active
    nav = ''.join(f'<a href="{path}" {"aria-current=page" if path == nav_active else ""}>{label}</a>' for path, label in navigation)
    alert = f'<p class="mm-alert {"error" if error else ""}" role="{"alert" if error else "status"}">{esc(notice)}</p>' if notice else ''
    return f'''<!doctype html><html lang="{i18n.CURRENT.get()}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · YomiNexus</title><link rel="stylesheet" href="/style.css"></head><body class="mm-admin">
<aside class="mm-sidebar"><a class="mm-brand" href="/admin"><span class="mm-brand-mark">Y</span><span>YomiNexus<small>ADMINISTRATION</small></span></a>
<nav aria-label="Administration">{nav}</nav></aside>
<main class="mm-workspace"><header class="mm-topbar"><span>Administration YomiNexus</span>{header_actions}</header>
<div class="mm-page-heading"><p class="mm-eyebrow">YOMINEXUS</p><h1>{esc(title)}</h1><p>{esc(subtitle)}</p></div>{service_requirements(active, settings, health) if show_services else ''}{alert}{body}
</main></body></html>'''


def connections(settings, csrf):
    cards = []
    recommended = {"jellyfin": "key", "suwayomi": "basic", "komga": "key", "komf": "none"}
    for key in NAMES:
        service = settings.get(key, {})
        current = service.get("mode", recommended[key])
        options = ''.join((f'''<option value="{mode}" {('selected' if mode == current else '')}>{_l(label)}</option>''' for mode, label in LABELS.items() if mode in MODES[key]))
        state = _l('Accès enregistré') if service.get('url') else _l('À connecter')
        body = f'<input type="hidden" name="service" value="{key}">' + field('url', _l('Adresse du service'), service.get('url', ''), 'url', _l('Adresse joignable depuis ce conteneur.'))
        body += _l('<p class="mm-auth-recommendation">Conseillé : ') + (_l('réseau interne privé') if key == 'komf' else _l(LABELS[recommended[key]])) + '.</p>'
        if key == "komf":
            checked = ' checked' if not service.get('url') and not settings.get('setup_completed') else ''
            body += '<label class="mm-check"><input type="checkbox" name="apply_title_language" value="yes"' + checked + '>' + i18n.komf_label() + '</label>'
            body += _l('<p class="mm-auth-note">Sans authentification uniquement sur un réseau privé isolé. Gardez votre protection actuelle si Komf est accessible depuis le réseau.</p>')
        if len(MODES[key]) > 1:
            body += f"""{_l('<details class="mm-auth-options"><summary>Authentification · compatibilité</summary><label>Mode de connexion<select name="mode">')}{options}{_l('</select></label><p class="mm-auth-note">Le mode enregistré est conservé. Un changement de mode demande de nouveaux accès.</p></details>')}"""
        else:
            body += f'<input type="hidden" name="mode" value="{current}">'
        body += '<div class="mm-auth-user">' + field('user', _l('Identifiant'), service.get('user', '')) + '</div>'
        note = _l('Accès enregistré. Laissez vide pour le conserver.') if service.get('secret') else _l('Renseignez un accès dédié à YomiNexus.')
        body += _l('<div class="mm-auth-secret"><h3 class="mm-access-title">Accès au service</h3><label><span class="mm-secret-key">Clé API</span><span class="mm-secret-basic">Mot de passe</span><span class="mm-secret-bearer">Jeton</span><input name="secret" type="password" value="" autocomplete="new-password"></label><small>') + note + '</small></div>'
        body += _l('<details><summary>Options avancées</summary><label class="mm-check"><input type="checkbox" name="clear">Effacer le secret enregistré</label><button name="test" value="no" class="secondary">Enregistrer sans tester</button></details><button name="test" value="yes">Tester et enregistrer</button>')
        cards.append(f'<article class="mm-panel mm-connection" id="{key}"><div class="mm-card-title"><h2>{NAMES[key]}</h2><span class="mm-badge">{state}</span></div><p>{_l(DESCRIPTIONS[key])}</p>' + form(csrf, 'connection', body, '/admin/connections') + '</article>')
    return _l('<h2 class="mm-connection-group">Lecture et demandes</h2><div class="mm-service-grid">') + ''.join(cards[:2]) + _l('</div><h2 class="mm-connection-group">Bibliothèque et enrichissement <small>Facultatif</small></h2><div class="mm-service-grid">') + ''.join(cards[2:]) + '</div>'


def select(name, title, items, selected):
    title = _l(title)
    options = _l('<option value="">Aucune bibliothèque sélectionnée</option>') + ''.join((f'''<option value="{esc(key)}" {('selected' if key == selected else '')}>{esc(label)}</option>''' for key, label in sorted(items.items(), key=lambda i: i[1].casefold())))
    return f'<label>{title}<select name="{name}">{options}</select></label>'


SETTINGS_TABS = {
    'language': 'Langue',
    'connections': 'Connexions',
    'libraries': 'Bibliothèques et lecture',
    'users': 'Gestion des utilisateurs',
    'account': 'Mon compte',
    'artwork': 'Jaquettes et métadonnées',
    'backup': 'Sauvegardes',
    'diagnostic': 'Diagnostic',
    'logs': 'Journaux',
    'assembly': 'Assemblage automatique des tomes',
    'sources': 'Sources de recherche',
}
SETTINGS_ROUTES = {'/admin/connections': 'connections', '/admin/libraries': 'libraries', '/admin/users': 'users'}
USERS_SETTINGS = '/admin/settings?tab=users'


def settings_tabs(active):
    body = _l('<nav class="mm-settings-tabs" aria-label="Rubriques des paramètres">')
    for key, label in SETTINGS_TABS.items():
        label = _l(label)
        current = ' aria-current="page"' if key == active else ''
        body += f'<a href="/admin/settings?tab={key}"{current}>{label}</a>'
    return body + '</nav>'


def recent_activity(database):
    with closing(database()) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mm_events'").fetchone()
        rows = db.execute("SELECT action,detail,created FROM mm_events ORDER BY id DESC LIMIT 40").fetchall() if exists else []
    if not rows:
        return _l('<p>Aucune opération de demandes enregistrée.</p>')
    return '<ol class="mm-events">' + ''.join(
        f'<li><strong>{esc(action)}</strong><span>{esc(detail)}</span><small>{esc(date)}</small></li>'
        for action, detail, date in rows) + '</ol>'


def page(path, params, settings, csrf, helpers, notice="", error=False):
    if not settings.get('admin_access'):
        fields = '<input type="hidden" name="action" value="admin_access">'
        fields += _l('<label>Identifiant<input name="username" autocomplete="username" required minlength="3" maxlength="64"></label>')
        fields += _l('<label>Mot de passe<input name="password" type="password" autocomplete="new-password" required minlength="16" maxlength="256"></label>')
        fields += _l('<label>Confirmer le mot de passe<input name="confirmation" type="password" autocomplete="new-password" required minlength="16" maxlength="256"></label>')
        fields += _l('<small>Au moins 16 caractères. Ce compte est indépendant de Jellyfin.</small><button>Créer mon compte</button>')
        return admin_auth.screen(_l('Créer votre compte'), fields, '/admin/setup', csrf, notice, _l('Protégez votre administration YomiNexus.'), extra=i18n.locale_form(settings, csrf, '/admin/setup'))
    title, subtitle = ROUTES[path]
    title, subtitle = _l(title), _l(subtitle)
    tab = None
    active = path
    if path in {"/admin/settings", "/admin/system"} or (settings.get('setup_completed') and path in SETTINGS_ROUTES):
        tab = SETTINGS_ROUTES.get(path) or params.get('tab') or ('sources' if params.get('diagnostic') else 'connections')
        if tab not in SETTINGS_TABS:
            tab = 'connections'
        active = '/admin/settings'
        title, subtitle = (_l('Paramètres'), '')
        path = next((route for route, key in SETTINGS_ROUTES.items() if key == tab), '/admin/settings')
    ready = bool(settings.get("jellyfin", {}).get("url"))
    if tab == 'language':
        body = i18n.locale_form(settings, csrf)
    elif path == "/admin/connections":
        body = connections(settings, csrf)
    elif path == "/admin/libraries":
        jellyfin, komga = settings.get("jellyfin", {}), settings.get("komga", {})
        jf = helpers["jellyfin_libraries"](jellyfin) if jellyfin.get("url") else {}
        kg = helpers["komga_libraries"](komga) if komga.get("url") else {}
        saved = helpers["webtoon_bridge"](settings)
        manga = settings.get("manga_library", {})
        manga_id = manga.get("id", "") if manga.get("server") == jellyfin.get("url") else ""
        fields = _l('<section class="mm-library-choice"><h2>Manga</h2><p>Choisissez la bibliothèque de vos mangas. Lecture page par page ; Komga peut fournir les pages des tomes associés.</p>')
        fields += select('manga_library', _l('Bibliothèque Manga dans Jellyfin'), jf, manga_id)
        selected_catalogue = settings.get('manga_catalogue')
        catalogue = (selected_catalogue.get('id','') if selected_catalogue.get('server')==komga.get('url') else '') if isinstance(selected_catalogue,dict) else settings.get('assembly',{}).get('komga_library','')
        fields += select('manga_komga_library', _l('Catalogue Manga dans Komga (facultatif)'), kg, catalogue)
        fields += _l('<p>Facultatif pour la lecture depuis Suwayomi. Ce catalogue sert à retrouver les mangas dans Komga ; la destination des volumes assemblés se configure séparément ci-dessous.</p>') + '</section>'
        fields += _l('<section class="mm-library-choice"><h2>Webtoon</h2><p>La bibliothèque Jellyfin active le lecteur vertical.</p>')
        fields += select('jellyfin_library', _l('Bibliothèque Webtoon dans Jellyfin'), jf, saved.get('jellyfin_id', ''))
        fields += select('library', _l('Catalogue Webtoon dans Komga (facultatif)'), kg, helpers['webtoon_library'](komga).get('id', '')) + '</section>'
        body = _l('<article class="mm-panel"><h2>Bibliothèques et lecture</h2><p>Choisissez parmi vos bibliothèques Jellyfin de type Livres. Les playlists ne sont pas proposées. Vous retrouvez ici les noms définis dans Jellyfin.</p>')
        if not jf:
            body += _l('<p class="mm-alert">Aucune bibliothèque Livres trouvée. Vérifiez la connexion Jellyfin et créez une bibliothèque de type Livres dans Jellyfin.</p>')
        body += form(csrf, 'libraries', fields + _l('<button>Enregistrer</button>'), path) + '</article>'
        assembly = settings.get('assembly', {})
        choices = '<label class="mm-check"><input type="checkbox" name="assembly_enabled" ' + ('checked' if assembly.get('enabled') else '') + _l('>Activer l’assemblage des sommaires approuvés</label>')
        if 'automatic' not in assembly:
            choices += _l('<label class="mm-check"><input type="checkbox" name="initial_automation" value="yes" checked>Lors de la première activation, assembler automatiquement les tomes complets et accepter les sommaires Wikipédia cohérents même si l’édition reste à confirmer.</label>')
        choices += select('assembly_komga_library', _l('Catalogue Manga dans Komga (tomes assemblés)'), kg, assembly.get('komga_library', ''))
        choices += select('assembly_jellyfin_library', _l('Bibliothèque Jellyfin de destination'), jf, assembly.get('jellyfin_library', ''))
        choices += field('assembly_public', _l('Adresse de Jellyfin accessible depuis votre navigateur'), assembly.get('jellyfin_public', ''), 'url')
        body += _l('<article class="mm-panel"><h2>Manga · destination des tomes assemblés</h2><p>Renseignez ces destinations si vous assemblez des tomes. Komga et Jellyfin doivent voir le même dossier de sortie.</p>') + form(csrf, 'assembly', choices + _l('<button>Enregistrer la destination</button>'), path) + '</article>'
    elif path == '/admin/search':
        body = helpers['admin_search_panel'](settings,params)
    elif path == '/admin/following':
        body = helpers['following_panel'](settings)
    elif path == '/admin/users':
        manager = helpers['requests_manager'](settings)
        policy = manager.policy()
        jellyfin = settings.get('jellyfin', {})
        people = helpers['request'](jellyfin, 'Users', jellyfin_token=jellyfin['secret']) if jellyfin.get('secret') else []
        sources = helpers['suwayomi_sources'](settings['suwayomi']) if settings.get('suwayomi', {}).get('url') else []
        body = module_access_form(settings.get('module_access', {}), people, sources, csrf)
        body += policy_form(policy, sources, people, csrf)
        body += _l('<article class="mm-panel"><h2>Utilisateurs Jellyfin</h2><p>État des demandes pour chaque compte. Les comptes et les rôles se gèrent dans Jellyfin.</p><div class="mm-user-list">')
        usage = manager.daily_usage()
        for person in [REQUEST_ADMIN, *people]:
            disabled = person.get('Policy', {}).get('IsDisabled', False)
            has_access = module_allowed(settings, person)
            allowed = policy['automatic'] and not policy['paused'] and (policy.get('allUsers') or person['Id'] in policy['users'])
            if not has_access:
                state, tone = (_l('Compte désactivé') if disabled else _l('Accès au module désactivé'), 'disabled')
            elif allowed and not quota_exempt(person, policy) and usage.get(person['Id'], 0) >= policy['dailyQuota']:
                state, tone = _l('Quota atteint'), 'manual'
            elif allowed:
                state, tone = (_l('Automatique'), 'automatic')
            else:
                state, tone = (_l('Envois suspendus') if policy['paused'] else _l('Validation manuelle')), 'manual'
            role = _l('Administrateur Jellyfin') if person.get('Policy', {}).get('IsAdministrator') else _l('Utilisateur Jellyfin')
            name = person.get('Name', _l('Compte sans nom'))
            if person is REQUEST_ADMIN:
                role, name = _l('Compte interne'), _l('Administration YomiNexus')
            limit = '∞ ' + _l('Illimité') if quota_exempt(person, policy) else str(policy['dailyQuota'])
            quota = _l('Validations automatiques du jour') + f" · {usage.get(person['Id'], 0)} / {limit}"
            body += f'<section class="mm-user-row"><span class="mm-user-avatar" aria-hidden="true">{esc(name[:1].upper())}</span><div><h3>{esc(name)}</h3><small>{role}</small><br><small>{esc(quota)}</small></div><span class="mm-user-state mm-state-{tone}">{state}</span></section>'
        if not people:
            body += _l('<p>Connectez Jellyfin pour afficher ses utilisateurs.</p>')
        body += _l('</div><p>Les sources, langues et quotas peuvent encore soumettre une demande à validation manuelle.</p></article>')
    elif path == "/admin/activity":
        body = _l('<article class="mm-panel"><h2>Dernières opérations</h2>') + recent_activity(helpers['database']) + '</article>'
    elif tab == 'artwork':
        body = artwork.panel(helpers['database'], settings, csrf, form)
    elif tab == 'account':
        account = settings.get('admin_access', {})
        account_fields = field('username', _l('Identifiant'), account.get('username', ''))
        account_fields += field('current_password', _l('Mot de passe actuel'), kind='password')
        account_fields += _l('<details><summary>Changer le mot de passe</summary>') + field('password', _l('Nouveau mot de passe'), kind='password', note=_l('Au moins 16 caractères. Laissez vide pour conserver le mot de passe actuel.')) + field('confirmation', _l('Confirmer le nouveau mot de passe'), kind='password') + '</details>'
        account_fields += _l('<p class="mm-auth-note">Votre mot de passe actuel est nécessaire. Après modification, toutes les sessions seront fermées.</p><button>Enregistrer mon compte</button>')
        body = _l('<article class="mm-panel"><h2>Mon compte</h2><p>Connecté en tant que <strong>') + esc(account.get('username', '')) + _l('</strong></p><details><summary>Modifier mes accès</summary>') + form(csrf, 'account', account_fields, '/admin/settings') + '</details>'
        body += _l('<details><summary>Sessions de connexion</summary><p>Fermez toutes les sessions, y compris celle-ci. Chaque navigateur devra se reconnecter.</p>') + form(csrf, 'revoke_sessions', field('current_password', _l('Mot de passe actuel'), kind='password') + _l('<button class="secondary">Fermer toutes les sessions</button>'), '/admin/settings') + '</details></article>'
    elif tab == 'backup':
        body = _l('<article class="mm-panel"><h2>Sauvegardes</h2><p>Conservez vos réglages, règles et historiques.</p><p class="mm-auth-note">La sauvegarde contient les accès aux services et le compte administrateur. Gardez-la dans un emplacement privé.</p><a class="mm-button" href="/admin/backup">Télécharger une sauvegarde</a><details><summary>Comment restaurer une sauvegarde</summary><p>Arrêtez le conteneur et conservez une copie du volume actuel. Remplacez le fichier SQLite du volume de données par votre sauvegarde, puis redémarrez une version compatible. Cette opération reste manuelle.</p></details></article>')
    elif tab == 'diagnostic':
        states = helpers['service_health'](settings) if 'service_health' in helpers else {}
        body = _l('<article class="mm-panel"><h2>Diagnostic</h2><p>YomiNexus ') + VERSION + _l(' · protocole du connecteur : 1</p><div class="mm-settings-health">')
        for key in NAMES:
            check = states.get(key, {})
            tone = check.get('state', 'missing')
            body += '<div class="mm-service-hint mm-service-' + esc(tone) + '"><strong>' + NAMES[key] + '</strong><span>' + esc(check.get('label', _l('À configurer'))) + '</span></div>'
        body += _l('</div><p class="mm-auth-note">Ces tests vérifient les services. Ils ne confirment pas que le connecteur est chargé dans chaque client Jellyfin.</p><div class="mm-home-actions">') + form(csrf, 'diagnostic', _l('<button>Relancer les contrôles</button>'), '/admin/settings') + _l('<a class="mm-button secondary" href="/admin/diagnostics">Télécharger le diagnostic</a></div><p class="mm-auth-note">Rapport sans mots de passe, jetons, adresses de services ni noms des utilisateurs.</p></article>')
    elif tab == 'logs':
        body = helpers['http_log_panel']()
    elif tab == 'assembly':
        body = helpers['assembly_settings'].panel(settings, csrf, helpers['request'])
    elif tab == 'sources':
        body = helpers['search_diagnostic_panel'](settings, csrf)
    elif path == "/admin/setup":
        steps = [('01', _l('Connecter vos services'), _l('Jellyfin accueille le module. Suwayomi permet les demandes et la lecture en direct. Komga et Komf restent facultatifs.'), '/admin/connections', _l('Configurer les connexions'), _l('Obligatoire : Jellyfin. Suwayomi, Komga et Komf sont facultatifs.')), ('02', _l('Choisir vos bibliothèques'), _l('Indiquez où retrouver vos mangas et vos Webtoons dans Jellyfin. Le lecteur vertical accompagne la bibliothèque Webtoon.'), '/admin/libraries', _l('Choisir les bibliothèques'), _l('Obligatoire : au moins une bibliothèque Manga ou Webtoon.'))]
        if settings.get('setup_completed'):
            steps.append(('03', _l('Gestion des utilisateurs'), _l('Choisissez qui peut utiliser le module et quelles demandes sont validées automatiquement.'), USERS_SETTINGS, _l('Gérer les utilisateurs'), _l('Facultatif')))
        body = (_l('<p class="mm-alert">Complétez les étapes obligatoires pour accéder à votre administration. Les services facultatifs peuvent être ajoutés plus tard.</p>') if not settings.get('setup_completed') else '') + '<div class="mm-setup-steps">'
        for number, label, explanation, url, action, note in steps:
            body += '<article class="mm-panel mm-setup-step"><span class="mm-step-number">' + number + '</span><div><h2>' + label + '</h2><p>' + explanation + '</p><p class="mm-auth-note">' + note + '</p><a class="mm-button" href="' + url + '">' + action + '</a></div></article>'
        checks = helpers['service_health'](settings) if 'service_health' in helpers else {}
        ready = {key: (checks.get(key) or {}).get('state') == 'up' for key in ('jellyfin', 'suwayomi')}
        def required_service(key):
            state = 'up' if ready[key] else 'down' if settings.get(key, {}).get('url') else 'missing'
            label = _l('Disponible') if ready[key] else _l('Indisponible') if state == 'down' else _l('À connecter')
            return f'<a class="mm-service-hint mm-service-{state}" href="/admin/connections#{key}"><strong>{NAMES[key]}</strong><span>obligatoire · {label}</span></a>'
        flags = ''
        for key, feature_title, description, dependencies in [('bridge', _l('Afficher YomiNexus dans Jellyfin'), _l('Ajouter le menu du module et ses lecteurs.'), ['jellyfin']), ('requests', _l('Demandes et lecture en direct'), _l('Rechercher des titres, demander des chapitres et lire depuis Suwayomi.'), ['jellyfin', 'suwayomi'])]:
            available = all(ready[name] for name in dependencies)
            flags += '<section class="mm-feature-option"><label class="mm-check"><input type="checkbox" name="' + key + '" ' + ('checked ' if settings.get(key) else '') + ('' if available else 'disabled ') + '>' + feature_title + '</label><p class="mm-auth-note">' + description + '</p><div class="mm-feature-services">' + ''.join(required_service(name) for name in dependencies) + '</div>'
            if not available:
                flags += _l('<p class="mm-feature-blocked">Activation indisponible : connectez ou rétablissez les services indiqués.</p>')
                if settings.get(key):
                    flags += '<input type="hidden" name="' + key + '" value="on">'
            flags += '</section>'
        blocked = not ready['jellyfin'] or bool(settings.get('requests') and not ready['suwayomi'])
        flags += _l('<p class="mm-auth-note">Komga et Komf ne sont pas nécessaires pour ces deux fonctionnalités. Le connecteur YomiNexus et File Transformation doivent également être installés dans Jellyfin.</p><button ') + ('disabled title="Rétablissez les services obligatoires avant de continuer"' if blocked else '') + _l('>Enregistrer les fonctionnalités</button>')
        if blocked:
            flags += _l('<p class="mm-feature-blocked">Enregistrement bloqué : un service obligatoire est indisponible. <a href="/admin/connections">Vérifier les connexions →</a></p>')
        step_number = f'{len(steps) + 1:02d}'
        body += f"""<article class="mm-panel mm-setup-step" id="activation"><span class="mm-step-number">{step_number}{_l('</span><div><h2>Activer les fonctionnalités</h2><p>Vert : service disponible · orange : à connecter · rouge : indisponible.</p>')}""" + form(csrf, 'features', flags, '/admin/setup') + '</div></article></div>'
        if not settings.get('setup_completed'):
            body += '<div class="mm-setup-finish">' + form(csrf, 'finish_setup', _l('<p>La connexion Jellyfin, la bibliothèque et votre choix de fonctionnalités seront vérifiés avant de continuer.</p><button>Terminer et ouvrir mon administration</button>'), '/admin/setup') + '</div>'
    else:
        count = sum(bool(settings.get(key, {}).get("url")) for key in NAMES)
        body = f"""{_l('<div class="mm-stats"><article><span>Services configurés</span><strong>')}{count}{_l('<small> / 4</small></strong></article><article><span>Intégration Jellyfin</span><strong>')}{(_l('Activée') if settings.get('bridge') else _l('Désactivée'))}{_l('</strong></article><article><span>Demandes</span><strong>')}{(_l('Activées') if settings.get('requests') else _l('Désactivées'))}</strong></article></div>"""
        if 'operation_summary' in helpers:
            body += '<div class="mm-stats">' + ''.join(f'<article><a href="{esc(url)}"><span>{esc(label)}</span><strong>{value}</strong></a></article>' for value,label,url in helpers['operation_summary'](settings)) + '</div>'
        show_activity = params.get('activity') == '1'
        body += _l('<article class="mm-panel" id="activite"><h2>Votre activité</h2><div class="mm-home-actions"><a class="mm-button" href="/admin/requests">Demandes et téléchargements</a>')
        if show_activity:
            body += _l('<a class="mm-button secondary" href="/admin#activite">Masquer l’activité</a></div><h3>Dernières opérations</h3>')
            body += recent_activity(helpers['database'])
        else:
            body += _l('<a class="mm-button secondary" href="/admin?activity=1#activite">Voir l’activité</a></div>')
        body += '</article>'
    if not settings.get('setup_completed') and path == '/admin/connections':
        body += _l('<p class="mm-auth-note">Seul Jellyfin est obligatoire. Vous pouvez ignorer les autres services pour cette installation.</p><a class="mm-button" href="/admin/libraries">Continuer vers les bibliothèques →</a>')
    if not settings.get('setup_completed') and path == '/admin/libraries':
        body += _l('<a class="mm-button" href="/admin/setup#activation">Continuer vers les fonctionnalités →</a>')
    if tab:
        body = settings_tabs(tab) + '<div class="mm-settings-pane">' + body + '</div>'
    if path == '/admin/setup':
        body = i18n.locale_form(settings, csrf, '/admin/setup') + body
    health = helpers['service_health'](settings) if not tab and 'service_health' in helpers else None
    logout = '<form class="mm-logout" method="post" action="/auth/logout"><input type="hidden" name="csrf" value="' + csrf + _l('"><button class="secondary">Se déconnecter</button></form>')
    return shell(title, subtitle, body, active, notice or (_l('Vos réglages ont été enregistrés.') if params.get('saved') else ''), error, settings=settings, health=health, header_actions=logout, show_services=not tab)


def update_connection(settings, form, validate_url):
    key = form.get("service")
    if key not in MODES or form.get("mode") not in MODES[key]:
        raise ValueError("Service ou authentification invalide.")
    url = form.get("url", "").strip()
    url = validate_url(url) if url else ""
    previous = settings.get(key, {})
    user, mode = form.get("user", "").strip(), form["mode"]
    same = all(previous.get(k, "") == v for k, v in (("url", url), ("user", user), ("mode", mode)))
    secret = form.get("secret") or (previous.get("secret", "") if same else "")
    value = {"url": url, "mode": mode, "user": user, "secret": "" if form.get("clear") or mode == "none" else secret}
    return {**settings, key: value, "connection_tests": {k:v for k,v in settings.get("connection_tests", {}).items() if k != key}}, key


def module_access_form(access, people, sources, csrf):
    def selection(key, title, all_label, values, allow_all, selected):
        options = ('<option value="all"' + (' selected' if allow_all else '') + '>' + all_label + '</option><option value="selected"' + ('' if allow_all else ' selected') + _l('>Sélection uniquement</option>'))
        checks = ''.join(
            f'<label class="mm-check"><input type="checkbox" name="module_{key}" value="{esc(value)}"'
            + (' checked' if value in selected else '') + f'> {esc(label)}</label>'
            for value, label in values
        )
        field_key = 'user' if key == 'users' else 'source'
        return (f"""<label>{title}<select name="module_{field_key}_mode">{options}{_l('</select></label><details><summary>Modifier la sélection</summary>')}{checks or _l('<p>Aucune entrée disponible.</p>')}</details>""")

    users = [(p['Id'], p.get('Name', _l('Compte sans nom'))) for p in people if not p.get('Policy', {}).get('IsAdministrator')]
    source_options = [(str(s['id']), s['name']) for s in sources]
    fields = (_l('<p>Réglez qui peut rechercher, lire en direct et demander des chapitres via Suwayomi. Les administrateurs Jellyfin conservent cet accès. Jellyfin gère l’accès aux livres de ses bibliothèques.</p>'))
    fields += selection('users', _l('Utilisateurs autorisés'), _l('Tous les utilisateurs Jellyfin'), users, access.get('allUsers', True), access.get('users', []))
    fields += selection('sources', _l('Sources pour ces utilisateurs'), _l('Toutes les sources Suwayomi'), source_options, access.get('allSources', True), access.get('sources', []))
    fields += _l('<button>Enregistrer les accès</button>')
    return _l('<article class="mm-panel"><h2>Accès au module</h2>') + form(csrf, 'module_access', fields, '/admin/users') + '</article>'


def policy_form(policy, sources, people, csrf):
    def check(name, label, checked):
        return f'<label class="mm-check"><input type="checkbox" name="{name}" {"checked" if checked else ""}>{esc(label)}</label>'
    def choices(name, title, values, chosen):
        descriptions = {'manga': _l('Lecture par pages'), 'webtoon': _l('Défilement vertical'), 'complement': _l('Compléter une série de la bibliothèque')}
        rows = []
        for key, label in values:
            primary, separator, secondary = label.rpartition(' · ') if name in {'sources', 'languages'} else (label, '', '')
            if not separator:
                primary, secondary = label, descriptions.get(str(key), '') if name == 'kinds' else ''
            info = '<span class="mm-choice-copy"><span class="mm-choice-name">' + esc(primary) + '</span>'
            if secondary and name == 'kinds':
                info += '<small>' + esc(secondary) + '</small>'
            info += '</span>'
            if secondary and name != 'kinds':
                info += '<span class="mm-choice-language">' + esc(secondary.upper()) + '</span>'
            rows.append(f'<label class="mm-check mm-choice"><input type="checkbox" name="{name}" value="{esc(key)}" {"checked" if str(key) in chosen else ""}>' + info + '</label>')
        grid = '<div class="mm-policy-choices mm-choices-' + name + '">' + ''.join(rows) + '</div>'
        if name == 'kinds':
            return '<fieldset class="mm-kind-choices"><legend>' + esc(title) + _l('</legend><p>Choisissez les demandes qui peuvent partir automatiquement.</p>') + grid + '</fieldset>'
        return '<details class="mm-choice-group"><summary>' + esc(title) + '</summary>' + grid + (_l('<p class="mm-choice-empty">Aucune source disponible. Vérifiez Suwayomi dans Connexions.</p>') if not rows and name == 'sources' else '') + '</details>'
    mode = 'all' if policy.get('allUsers') else 'selected'
    body = f'<input type="hidden" name="version" value="{policy["version"]}">'
    body += '<div class="mm-policy-toggle">' + check('automatic', _l('Téléchargement automatique'), policy['automatic']) + _l('<span class="mm-policy-on">Activé</span><span class="mm-policy-off">Validation manuelle</span></div>')
    body += _l('<p class="mm-policy-intro">Les demandes qui respectent vos règles sont validées et téléchargées automatiquement.</p>')
    body += _l('<section class="mm-policy-section"><h3>Pour qui ?</h3><label>Utilisateurs<select name="userMode"><option value="all" ') + ('selected' if mode == 'all' else '') + _l('>Tous les utilisateurs, actuels et futurs</option><option value="selected" ') + ('selected' if mode == 'selected' else '') + _l('>Certains utilisateurs</option></select></label>')
    body += '<div class="mm-policy-users">' + choices('users', _l('Sélectionner les utilisateurs'), [(p['Id'], p['Name']) for p in people], policy['users']) + '</div></section>'
    source_mode = 'all' if policy.get('allSources') else 'selected'
    body += _l('<section class="mm-policy-section"><h3>Quelles sources ?</h3><label>Sources<select name="sourceMode"><option value="all" ') + ('selected' if source_mode == 'all' else '') + _l('>Toutes les sources autorisées</option><option value="selected" ') + ('selected' if source_mode == 'selected' else '') + _l('>Choisir les sources</option></select></label>')
    body += '<div class="mm-policy-sources">' + choices('sources', _l('Sélectionner les sources'), [(str(s['id']), s['name'] + ' · ' + s['lang']) for s in sources], policy['sources']) + _l('</div><small>Les restrictions de langue restent appliquées.</small></section>')
    if policy['automatic'] and not policy['allSources'] and not policy['sources']:
        body += _l('<p class="mm-alert" role="status">Aucune source sélectionnée. Les nouvelles demandes attendront une validation manuelle.</p>')
    body += choices('kinds', _l('Types de demandes'), [('manga', 'Manga'), ('webtoon', 'Webtoon'), ('complement', _l('Chapitres manquants'))], policy['kinds'])
    body += _l('<details class="mm-policy-advanced"><summary>Options avancées</summary>')
    body += choices('languages', _l('Langues autorisées'), [('fr', _l('Français · fr')), ('fr-fr', _l('Français · fr-fr')), ('en', _l('English · en')), ('en-us', _l('English · en-us')), ('en-gb', _l('English · en-gb'))], policy['languages'])
    body += field('maxChapters', _l('Chapitres par lot · 1 à 50'), policy['maxChapters'], 'number')
    body += field('dailyQuota', _l('Demandes automatiques hors Webtoons par utilisateur et par jour · 1 à 100'), policy['dailyQuota'], 'number')
    body += check('adminQuotaExempt', _l('Exempter les administrateurs YomiNexus et Jellyfin du quota quotidien'), policy.get('adminQuotaExempt', False))
    body += '<small>' + _l('Les autres règles restent applicables. Le compteur est remis à zéro à minuit UTC.') + '</small>'
    body += check('paused', _l('Suspendre les nouveaux envois'), policy['paused'])
    body += _l('<p>Les gros téléchargements progressent par lots. Le lot suivant part après vérification de la fin du précédent.</p></details>')
    body += _l('<div class="mm-policy-recap"><strong>Résumé des règles</strong><p><span class="mm-policy-on">Automatique</span><span class="mm-policy-off">Validation manuelle</span> · <span class="mm-recap-users-all">Tous les utilisateurs</span><span class="mm-recap-users-selected">Utilisateurs sélectionnés</span> · <span class="mm-recap-sources-all">Toutes les sources autorisées</span><span class="mm-recap-sources-selected">Sources sélectionnées</span><span class="mm-recap-paused"> · Envois suspendus</span></p></div><button>Enregistrer les règles</button><p class="mm-auth-note">Ces règles concernent les nouvelles demandes. Les demandes existantes ne sont pas relancées.</p>')
    return _l('<article class="mm-panel mm-policy-panel"><h2>Validation et téléchargement automatiques</h2>') + form(csrf, 'policy', body, '/admin/users') + '</article>'

CHAPTER_SELECTION_JS = r"""
(() => {
  for (const grid of document.querySelectorAll('.mm-select-grid')) {
    const form = grid.closest('form');
    const boxes = [...grid.querySelectorAll('input[name="chapter_id"]')];
    const counter = form.querySelector('.mm-select-count');
    const submit = form.querySelector('button:not([type="button"])');
    const selected = () => boxes.filter(b => b.checked);
    let sending = false;
    const update = () => {
      const n = selected().length;
      counter.textContent = n + (n === 1 ? ' chapitre sélectionné' : ' chapitres sélectionnés') + (n === 250 ? ' · limite par demande' : '');
      submit.disabled = n === 0;
      submit.textContent = n ? 'Demander ' + n + (n === 1 ? ' chapitre sélectionné' : ' chapitres sélectionnés') : 'Sélectionner des chapitres';
    };
    for (const box of boxes) box.addEventListener('change', () => {
      if (selected().length > 250) box.checked = false;
      update();
    });
    form.addEventListener('submit', event => {
      if (sending) {event.preventDefault(); return;}
      sending = true;
      form.setAttribute('aria-busy','true');
      grid.inert = true;
      submit.disabled = true;
      submit.textContent = 'Envoi de la demande…';
      counter.textContent = 'Vérification des chapitres auprès de la source. Merci de patienter…';
      for (const button of form.querySelectorAll('[data-select]')) button.disabled = true;
    });
    window.addEventListener('pageshow', () => {
      sending = false;
      form.removeAttribute('aria-busy');
      grid.inert = false;
      for (const button of form.querySelectorAll('[data-select]')) button.disabled = false;
      update();
    });
    for (const button of form.querySelectorAll('[data-select]')) button.addEventListener('click', () => {
      const action = button.dataset.select;
      if (action === 'missing') {
        const enabled = button.getAttribute('aria-pressed') !== 'true';
        button.setAttribute('aria-pressed', String(enabled));
        for (const cell of grid.querySelectorAll('.present')) cell.hidden = enabled;
        return;
      }
      if (action === 'none') boxes.forEach(b => b.checked = false);
      else {
        const count = action === 'all' ? 250 : Number(action);
        boxes.filter(b => !b.checked).slice(0, Math.min(count, 250 - selected().length)).forEach(b => b.checked = true);
      }
      update();
    });
    update();
  }
})();
"""
