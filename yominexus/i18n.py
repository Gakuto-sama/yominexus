"""Static UI translations, independent from content and provider languages.

Only source literals are passed to literal(); never translate rendered HTML or
user/provider data. ContextVar keeps concurrent HTTP requests isolated.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
import json
import re

CURRENT = ContextVar('yominexus_language', default='fr')
SUPPORTED = ('en', 'fr')
TEXT = re.compile(r'(?<=>)[^<>]+(?=<|$)|^[^<>]+(?=<)')
ATTR = re.compile(r'\b(aria-label|title|placeholder|alt)=("|\x27)(.*?)\2')


def language(settings):
    value = settings.get('ui_language')
    if value in SUPPORTED:
        return value
    # Existing installations retain French; a fresh installation starts English.
    return 'fr' if settings.get('admin_access') or settings.get('setup_completed') or any(
        settings.get(name, {}).get('url') for name in ('jellyfin', 'komga', 'suwayomi')) else 'en'


def content_languages(settings):
    return ('en', 'ja-Latn', 'ja') if settings.get('ui_language') == 'en' else ('fr', 'en', 'ja-Latn', 'ja')


def title(titles, fallback=''):
    keys = ('en', 'ja-ro', 'ja-Latn', 'ja') if CURRENT.get() == 'en' else ('fr', 'en', 'ja-ro', 'ja-Latn', 'ja')
    return next((titles[key] for key in keys if titles.get(key)), fallback)


@contextmanager
def using(value):
    token = CURRENT.set(value if value in SUPPORTED else 'fr')
    try:
        yield
    finally:
        CURRENT.reset(token)


def localized(fn):
    """Capture only the caller's language for background work."""
    selected = CURRENT.get()

    def run(*args, **kwargs):
        with using(selected):
            return fn(*args, **kwargs)
    return run


@lru_cache(maxsize=1)
def catalogue():
    return json.loads((Path(__file__).parent / 'locales' / 'en.json').read_text(encoding='utf-8'))


def text(value):
    if CURRENT.get() != 'en' or not isinstance(value, str):
        return value
    stripped = value.strip()
    translated = catalogue().get(stripped)
    if translated is None:
        return value
    start = len(value) - len(value.lstrip())
    return value[:start] + translated + value[len(value.rstrip()):]


def literal(value):
    if CURRENT.get() != 'en' or not isinstance(value, str):
        return value
    if value.startswith('{"error":'):
        payload = json.loads(value)
        payload['error'] = text(payload['error'])
        return json.dumps(payload, ensure_ascii=False)
    if '<' not in value and '>' not in value:
        return text(value)
    value = TEXT.sub(lambda match: text(match[0]), value)
    return ATTR.sub(lambda match: match[1] + '=' + match[2] + text(match[3]) + match[2], value)


def javascript_tokens(source):
    """Yield source string spans, skipping comments and regular expressions.

    Regex contents can include quote characters. Treating JS as a list of quoted
    strings would desynchronize at those characters and miss later UI messages.
    """
    index = 0
    expression = True
    size = len(source)
    while index < size:
        char = source[index]
        if char.isspace():
            index += 1
            continue
        if source.startswith('//', index):
            newline = source.find('\n', index + 2)
            index = size if newline < 0 else newline + 1
            continue
        if source.startswith('/*', index):
            end = source.find('*/', index + 2)
            index = size if end < 0 else end + 2
            continue
        if char in ('"', "'", '`'):
            start = index
            index += 1
            while index < size:
                if source[index] == '\\':
                    index += 2
                elif source[index] == char:
                    index += 1
                    break
                else:
                    index += 1
            yield start, index, source[start:index]
            expression = False
            continue
        if char == '/' and expression:
            index += 1
            in_class = False
            while index < size:
                current = source[index]
                if current == '\\':
                    index += 2
                    continue
                if current == '[':
                    in_class = True
                elif current == ']':
                    in_class = False
                elif current == '/' and not in_class:
                    index += 1
                    while index < size and source[index].isalpha():
                        index += 1
                    break
                index += 1
            expression = False
            continue
        if char.isalnum() or char in ('_', '$'):
            start = index
            while index < size and (source[index].isalnum() or source[index] in ('_', '$')):
                index += 1
            expression = source[start:index] in {'return', 'throw', 'case', 'typeof', 'void', 'delete', 'new', 'yield'}
            continue
        expression = char not in (')', ']','.')
        index += 1


def javascript(source, language):
    """Localize source string tokens before runtime data is interpolated.

    No DOM rewriting: provider titles, URLs, CSS and stored data stay untouched.
    """
    if language != 'en':
        return source
    def replace(token):
        quote, value = token[0], token[1:-1]
        if quote == '`':
            parts = re.split(r'(\$\{[^}]*\})', value)
            value = ''.join(part if part.startswith('${') else literal(part) for part in parts)
            return '`' + value.replace('`', '\\`') + '`'
        # These strings have ordinary JS escapes; preserving the original token
        # unless a known literal changed also preserves regexes and selectors.
        decoded = value.replace('\\' + quote, quote)
        translated = literal(decoded)
        return json.dumps(translated, ensure_ascii=True) if translated != decoded else token
    with using(language):
        chunks = []
        previous = 0
        for start, end, token in javascript_tokens(source):
            chunks.extend((source[previous:start], replace(token)))
            previous = end
        chunks.append(source[previous:])
        return ''.join(chunks)


def komf_label():
    return text('Appliquer la langue choisie aux titres de séries dans Komf et désactiver le recours aux titres alternatifs pour toutes les bibliothèques sans réglage spécifique.')


def locale_form(settings, csrf, path='/admin/settings'):
    from html import escape
    selected = language(settings)
    komf = ''
    if settings.get('admin_access') and settings.get('komf', {}).get('url'):
        komf = '<label class="mm-check"><input type="checkbox" name="apply_title_language" value="yes">' + komf_label() + '</label>'
    heading = 'Language' if selected == 'en' else 'Langue'
    save = 'Save' if selected == 'en' else 'Enregistrer'
    options = ''.join('<option value="' + code + '"' + (' selected' if code == selected else '') + '>' + label + '</option>'
                      for code, label in [('en', 'English'), ('fr', 'Français')])
    return ('<section class="mm-panel" id="language"><h2>' + heading + '</h2>'
            '<form method="post" action="' + path + '"><input type="hidden" name="csrf" value="' + escape(csrf, quote=True) + '">'
            '<input type="hidden" name="action" value="language"><label>' + heading + '<select name="ui_language">' + options + '</select></label>'
            '<p>' + text('La langue choisie s’applique à l’interface et aux métadonnées recherchées par YomiNexus. Les chapitres et l’édition ne changent pas. Les métadonnées verrouillées dans Komga sont préservées.') + '</p>'
            + komf + '<button>' + save + '</button></form></section>')
