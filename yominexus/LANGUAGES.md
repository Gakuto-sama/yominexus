# Interface and metadata languages

New installations start in English. Choose **English** or **Français** in the
setup wizard, including the account creation step. Change the saved choice under
**Settings → Language** (`/admin/settings?tab=language`). Existing installations
keep French until an administrator selects another language.

The setting applies to YomiNexus administration, its Jellyfin module and
reader controls, and the metadata YomiNexus retrieves for assembled volumes.
English synopsis preference is **English → explicitly romanized Japanese →
Japanese**, with no French fallback. French preference is **French → English →
explicitly romanized Japanese → Japanese**. No synopsis is automatically
translated. A missing volume synopsis leaves the factual table of contents;
a series synopsis is never substituted for it.

Search defaults to sources in the selected language. Existing requests keep
their source, chapters, edition and approval rules. Source exclusions, account
permissions and automatic download policies still apply. The selected interface
language does not convert an existing manga into a different edition.

Terminology: **Volume** (English) corresponds to **Tome** (French); **Chapter** to
**Chapitre**; **Table of contents** to **Sommaire**. Chapter numbers and edition
checks remain independent from the display language. Existing volume paths are
preserved when changing languages, as are the original files and their actual
`LanguageISO` metadata.

Komga, Suwayomi and Jellyfin have separate reader interface preferences, often
saved in the browser or account. Komf has its own metadata configuration, including
series title and cover language preferences. YomiNexus does not silently
rewrite those services' settings when its language is changed. Locked/custom
Komga and Jellyfin metadata remains protected. Configure those applications
separately when preparing an English or French stack.

Under Libraries and reading, Manga has separate selectors for its Jellyfin
library and its optional Komga catalog. The optional reading catalog is saved
independently from the destination for assembled volumes. Existing configurations
retain their previous catalog until changed; clearing the optional choice leaves
Suwayomi reading available. A Komga catalog is required for library chapter
comparison, and assembly still requires its own destinations and shared storage.

Translations are a bundled static catalogue in `locales/en.json`. French source
literals are localized before user or provider data is interpolated. No rendered
HTML or DOM translation is applied to manga titles, descriptions, URLs or form
values. JavaScript string literals are localized before the bundle is served;
its language participates in the bridge cache key and ETag. No translation
service is needed at runtime.

When connecting Komf during setup, **Test and save** can apply the chosen
series title language and turn off alternate title fallback. This option is
visible and checked for a new connection during setup. It affects the default
Komga policy in Komf, not library overrides. Use **Settings → Language** to
apply it again when switching languages. Existing titles and provider-supplied
episode titles are not translated retroactively.
