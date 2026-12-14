"""Assembly policy and live Komf provider switches, restricted to administrators."""
from i18n import literal as _l
from html import escape
import chapter_retirement
import i18n

PROVIDERS = {'mangaDex': 'MangaDex', 'aniList': 'AniList', 'mangaBaka': 'MangaBaka'}


def providers(settings, request):
    config = request(settings.get('komf', {}), 'api/config')
    return config.get('metadataProviders', {}).get('defaultProviders', {})


def apply_title_language(settings, request):
    """Update only Komf's default Komga series-title policy, never library overrides."""
    service = settings.get('komf', {})
    desired = {'seriesTitle': True, 'seriesTitleLanguage': i18n.language(settings),
               'fallbackToAltTitle': False}

    def current():
        cfg = request(service, 'api/config')
        post = cfg.get('komga', {}).get('metadataUpdate', {}).get('default', {}).get('postProcessing', {})
        if not desired.keys() <= post.keys():
            raise ValueError(_l('Cette version de Komf ne propose pas les réglages de titres attendus.'))
        return {key: post[key] for key in desired}

    if current() != desired:
        request(service, 'api/config', {'komga': {'metadataUpdate': {'default': {
            'postProcessing': desired}}}}, method='PATCH')
        if current() != desired:
            raise ValueError(_l('Komf ne confirme pas les nouveaux réglages. Vérifiez son interface.'))


def destination_policy(previous, enabled, form):
    result = dict(previous, enabled=enabled)
    if enabled and 'automatic' not in previous and form.get('initial_automation') == 'yes':
        result.update(automatic=True, wikipedia=True, accept_unconfirmed_edition=True)
    return result


def update(settings, form, request):
    if form.get('action') == 'chapter_retirement':
        delay = int(form.get('delay_hours') or '24')
        if not 0 <= delay <= 720:
            raise ValueError(_l('Le délai doit être compris entre 0 et 720 heures.'))
        mode = form.get('retirement_mode')
        if mode not in {'keep', 'hide', 'delete'}:
            raise ValueError(_l('Choisissez le devenir des chapitres après assemblage.'))
        if mode == 'delete' and form.get('confirm_delete_originals') != 'yes':
            raise ValueError(_l('Confirmez l’effacement définitif des fichiers originaux avant d’enregistrer.'))
        return {**settings, 'chapter_retirement': {
            'mode': mode, 'enabled': mode == 'hide', 'delay_hours': delay, 'delete_originals': mode == 'delete',
            'clean_komga_trash': mode != 'keep' and form.get('clean_komga_trash') == 'yes'}}
    if form.get('action')=='tome_summary_sources':
        import re
        current=settings.get('tome_summaries',{})
        key=form.get('google_books_key','').strip()
        if key and not re.fullmatch(r'[A-Za-z0-9_-]{20,200}',key):
            raise ValueError(_l('La clé Google Books a un format invalide.'))
        if not key:key='' if form.get('clear_google_books_key')=='yes' else current.get('google_books_key','')
        return {**settings,'tome_summaries':{**current,**{name:form.get(name)=='yes' for name in ('enabled','publishers','google_books','open_library')},'google_books_key':key}}
    if form.get('action') == 'assembly_providers':
        current = providers(settings, request)
        if any(key not in current for key in PROVIDERS):
            raise ValueError(_l('Configuration Komf incompatible : aucun fournisseur modifié.'))
        desired = {key: {'enabled': form.get(key) == 'yes'} for key in PROVIDERS}
        request(settings['komf'], 'api/config', {'metadataProviders': {'defaultProviders': desired}}, method='PATCH')
        actual = providers(settings, request)
        if any(actual.get(key, {}).get('enabled') != value['enabled'] for key, value in desired.items()):
            raise ValueError(_l('Komf ne confirme pas les nouveaux réglages. Vérifiez son interface.'))
        return settings
    enabled = form.get('automatic_volumes') == 'yes'
    if enabled and not settings.get('assembly', {}).get('enabled'):
        raise ValueError(_l('Configurez et activez d’abord la destination dans Bibliothèques et lecture.'))
    return {**settings, 'assembly': {**settings.get('assembly', {}), 'automatic': enabled, 'optional_fractions': form.get('optional_fractions') == 'yes', 'wikipedia':form.get('wikipedia') == 'yes', 'accept_unconfirmed_edition':form.get('accept_unconfirmed_edition') == 'yes'}}


def panel(settings, csrf, request):
    hidden = '<input type="hidden" name="csrf" value="' + escape(csrf, quote=True) + '">'
    checked = ' checked' if settings.get('assembly', {}).get('automatic') else ''
    body = _l('<article class="mm-panel" id="assemblage-automatique"><h2>Assemblage automatique des tomes</h2>')
    body += _l('<p>Pour toutes les séries manga demandées et validées : attendre les téléchargements, vérifier les chapitres, assembler les tomes complets puis les publier. La confirmation de l’édition dépend de l’option ci-dessous ; les conflits et fichiers manquants restent bloquants.</p>')
    wiki_checked = ' checked' if settings.get('assembly', {}).get('wikipedia') else ''
    body += _l('<p>Priorité des références : sommaires validés pour l’édition, puis Wikipédia si activé, puis MangaDex et les autres propositions. Une nouvelle recherche ne remplace pas un sommaire validé compatible.</p>')
    body += '<form method="post" action="/admin/settings">' + hidden + '<input type="hidden" name="action" value="assembly_automation"><label><input type="checkbox" name="automatic_volumes" value="yes"' + checked + _l('> Activer l’assemblage automatique des tomes</label><label><input type="checkbox" name="wikipedia" value="yes"') + wiki_checked + _l('> Utiliser Wikipédia pour les sommaires des tomes</label><p>Lecture des listes de chapitres, mise en cache locale et conservation des sommaires identifiés. YomiNexus interroge Wikipédia directement ; aucun agent ni service supplémentaire à installer.</p><button>Enregistrer l’automatisation</button></form>')
    acceptance = ' checked' if settings.get('assembly',{}).get('accept_unconfirmed_edition') else ''
    option = '<label><input type="checkbox" name="accept_unconfirmed_edition" value="yes"' + acceptance + _l('> Accepter automatiquement les sommaires Wikipédia même si l’édition n’est pas confirmée</label><p>Autorise l’assemblage sans confirmation manuelle de l’édition pour une liste Wikipédia structurée, sans conflit détecté et dont toutes les archives sont présentes. L’édition reste indiquée comme non confirmée. Les propositions MangaDex partielles et les tomes incomplets restent bloqués.</p>')
    optional = ' checked' if settings.get('assembly', {}).get('optional_fractions') else ''
    option += '<label><input type="checkbox" name="optional_fractions" value="yes"' + optional + '>'
    option += _l('Intégrer les chapitres décimaux disponibles et ignorer les absents (bonus, épisodes spéciaux…)') + '</label>'
    option += '<p>' + _l('Un chapitre comme 44,5 peut aussi faire partie du récit. Pour toutes les séries, cette option permet de l’ignorer s’il n’est pas téléchargé et si le découpage est fiable. Un 44,5 hors sommaire rejoint le tome du chapitre 44 si la source et la numérotation concordent. Un bonus indiqué avec un chapitre ne nécessite pas de fichier séparé. Les chapitres entiers restent obligatoires.') + '</p>'
    body = body.replace(_l('<button>Enregistrer l’automatisation</button>'), option + _l('<button>Enregistrer l’automatisation</button>'))
    summaries=settings.get('tome_summaries',{})
    retirement = settings.get('chapter_retirement', {})
    mode = chapter_retirement.mode(settings)
    delay = escape(str(retirement.get('delay_hours', 24)))
    body += _l('<h3>Chapitres déjà inclus dans un tome</h3><form method="post" action="/admin/settings">') + hidden
    body += '<input type="hidden" name="action" value="chapter_retirement">'
    body += _l('<label>Que faire des chapitres inclus dans un tome publié ?<select name="retirement_mode">')
    for key, label in [('hide', _l('Afficher le tome seul · garder les originaux')), ('delete', _l('Afficher le tome seul · effacer les originaux')), ('keep', _l('Afficher le tome et les chapitres séparés'))]:
        selected = ' selected' if key == mode else ''
        body += f'<option value="{key}"{selected}>{label}</option>'
    body += '</select></label>'
    body += _l('<label class="mm-check"><input type="checkbox" name="confirm_delete_originals" value="yes"> Je confirme l’effacement définitif des originaux si ce mode est choisi, y compris pour les tomes déjà publiés.</label>')
    body += f"""{_l('<label>Délai avant effacement des originaux (heures)<input type="number" name="delay_hours" min="0" max="720" value="')}{delay}" required></label>"""
    cleanup_checked = ' checked' if retirement.get('clean_komga_trash') else ''
    body += '<label class="mm-check"><input type="checkbox" name="clean_komga_trash" value="yes"' + cleanup_checked + _l('> Nettoyer les fiches des chapitres remplacés dans Komga</label>')
    body += _l('<p>La corbeille Manga est vidée uniquement si toutes ses entrées correspondent à des chapitres dont le tome de remplacement est vérifié.</p>')
    body += _l('<p>Les doublons sont retirés après publication et vérification du tome. Le délai s’applique uniquement si vous choisissez d’effacer les fichiers Suwayomi.</p><button>Enregistrer le réglage des chapitres</button></form>')
    body += _l('<h3>Volume synopses</h3><p>Priority: English, romanized Japanese when available, then Japanese. French is excluded. Series synopses do not replace volume synopses. Cached lookups do not change approved tables of contents.</p>') if i18n.language(settings) == 'en' else _l('<h3>Résumés des tomes</h3><p>Priorité : français, anglais, japonais romanisé si fourni, puis japonais. Un résumé de série ne remplace pas celui du tome. Les recherches sont mises en cache et ne modifient pas les sommaires d’assemblage.</p>')
    body += '<p>External metadata preferences: Komf configuration. Locked Komga metadata is preserved. Reader interface languages are set in each application.</p>' if i18n.language(settings) == 'en' else _l('<p>Préférences des métadonnées externes : configuration Komf. Les métadonnées verrouillées dans Komga sont préservées. La langue des lecteurs se règle dans chaque application.</p>')
    body += '<form method="post" action="/admin/settings">'+hidden+'<input type="hidden" name="action" value="tome_summary_sources">'
    for name,label in [('enabled', _l('Rechercher automatiquement les résumés des tomes')), ('publishers', _l('Utiliser les éditeurs raccordés')), ('open_library', 'Utiliser Open Library'), ('google_books', _l('Utiliser Google Books avec une clé API'))]:
        check=' checked' if summaries.get(name,True) else ''
        body+='<label><input type="checkbox" name="'+name+'" value="yes"'+check+'> '+label+'</label>'
    import os
    configured=bool(summaries.get('google_books_key') or os.environ.get('MANGA_GOOGLE_BOOKS_KEY'))
    body+='<p>Google Books : ' + (_l('clé configurée') if configured else _l('clé absente · service non interrogé')) + _l('. Open Library et les éditeurs : disponibilité vérifiée pendant la recherche.</p>')
    body+=_l('<label>Clé API Google Books<input type="password" name="google_books_key" value="" autocomplete="new-password"></label><small>Laisser vide pour conserver la clé. Elle est enregistrée côté serveur et n’est jamais incluse dans les descriptions.</small><label><input type="checkbox" name="clear_google_books_key" value="yes"> Effacer la clé enregistrée</label><button>Enregistrer les sources des résumés</button></form>')
    body += _l('<h3>Références pour l’assemblage des tomes · Komf / Komga</h3><p>Réutilise l’identification déjà disponible dans Komga. Ces fournisseurs aident à identifier la série ; un découpage exact des chapitres par tome reste nécessaire. Les cases modifient les fournisseurs par défaut de Komf et concernent aussi son enrichissement dans Komga.</p>')
    try:
        current = providers(settings, request)
    except (OSError, ValueError, KeyError, TypeError):
        return body + _l('<p role="status">Komf indisponible ou non configuré : état des fournisseurs inconnu.</p></article>')
    body += '<p role="status">Komf joignable · configuration lue.</p><form method="post" action="/admin/settings">' + hidden + '<input type="hidden" name="action" value="assembly_providers">'
    for key, name in PROVIDERS.items():
        row = current.get(key)
        checked = ' checked' if row and row.get('enabled') else ''
        disabled = '' if row is not None else ' disabled'
        status = (_l('Activé') if row.get('enabled') else _l('Désactivé')) if row is not None else _l('Non disponible')
        body += f'<label><input type="checkbox" name="{key}" value="yes"{checked}{disabled}> {name} · {status}</label>'
    body += _l('<p>État des fournisseurs par défaut ; une bibliothèque peut avoir ses propres réglages. La disponibilité externe est vérifiée lors de son utilisation.</p><button>Enregistrer les fournisseurs Komf</button></form></article>')
    return body
