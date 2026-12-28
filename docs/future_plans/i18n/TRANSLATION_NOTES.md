# Translation decisions (Phase T)

Decisions on ambiguous terms for `pl` / `de` / `ru`, and the rules that
were applied while filling `ui_strings.tsv`. The glossary
(`glossary.md`) fixes term ↔ translation; this file records **why**.

## 1. "rig" stays a loanword

- PL: "rig" is already common among Polish miners/hardware folks
  ("rig kopalczy"). Declension: "riga" (gen.), "rigów" (pl. loc.);
  "Zmień nazwę riga".
- DE: "Rig" is a natural German noun — capitalized, compounds like
  "Rig-Name" work. No article in UI labels.
- RU: "rig" is widely used in the mining/hardware community; decline as
  a masculine noun ending in a consonant: "rigа", "rigу", "rigом",
  plural "rigи". In plural "N rigов" (like "N компьютеров").
- The UI never translates "rig" to "maszyna"/"Rechner"/"машина":
  "Machine" is reserved for Vast.ai machines, which are a different
  concept in the same UI.

## 2. Formality

All three languages use the **informal** register typical of monitoring
tools and dashboards:
- PL: second person singular ("Podaj adres e-mail") — never impersonal
  "należy podać" in buttons; modal verbs avoided.
- DE: informal "du"? **No** — German UIs of technical tools use the
  impersonal imperative form ("Speichern", "Abmelden"), which is
  register-neutral. No "Sie" anywhere: the UI has no prose addressing
  the user as "Sie".
- RU: formal imperative ("Сохранить", "Войти") — infinitive-based
  labels, standard for RU software UIs.

## 3. Capitalization

- DE: All nouns capitalized (standard German orthography); sentence
  case for full sentences (only the first word + nouns).
- PL: Sentence case; only the first word capitalized in labels ("Widok
  floty"), proper nouns capitalized.
- RU: Sentence case; sentence starts capitalized; middle-dot "·" kept as
  a separator without spaces around it inside RU sentences? **No** —
  keep the exact original spacing around separators; only translate
  words.

## 4. Plural forms

- PL: 3 plural forms — one/few/many (`n==1` → 0; `n%10>=2 &&
  n%10<=4 && (n%100<10 || n%100>=20)` → 1; else 2).
- RU: 3 plural forms — one/few/many (`n%10==1 && n%100!=11` → 0;
  `n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20)` → 1; else 2).
- DE: 2 forms (n != 1 → 1).
- EN: 2 forms (n != 1 → 1).
- Template strings with `{{ n|pluralize }}` become
  `{% blocktranslate count %}`; the TSV rows carry singular + plural
  forms for each language. JS `ngettext('Loading %s chart…', …)`.

## 5. Ambiguous-term decisions

| Term | PL | DE | RU | Why |
|---|---|---|---|---|"|---|---|---|---|
| stale | nieaktualne | veraltet | устарел | "veraltet" fits the "data old" meaning; "nieaktualne" (neuter) agrees with implied "dane". RU "устарел" matches "статус: устарел" badge usage. |
| rig status "offline" | offline | offline | офлайн | Status badges keep the borrowed form, consistent with "online". |
| "Last seen" | Ostatnio widziany | Zuletzt gesehen | Последняя активность | RU prefers "Последняя активность" (last activity) — "Последний раз замечен" is awkward. Table header shortened to fit. |
| snapshot | migawka | Snapshot | снапшот | PL: "migawka" (photographic snapshot metaphor); DE/RU: loanword standard in tech. |
| Fleet | flota | Flotte | парк | RU uses "парк (машин)" — "rig park" concept; "флот" is for ships. |
| Job (active job) | zadanie | Job | задача | DE keeps "Job" (common in German tech UIs); PL/RU translate. |
| Machine (Vast.ai) | maszyna | Maschine | машина | Distinct from "rig". |
| Utilization | wykorzystanie | Auslastung | загрузка | DE "Auslastung" (load) is the standard term for util %. |
| Uptime | czas pracy | Betriebszeit | время работы | |
| Report tab | Raport | Bericht | Отчёт | |
| " ago" | temu | vor | назад | Order: PL "5 minut temu", DE "vor 5 Minuten" (placeholder reordering inside blocktranslate), RU "5 минут назад". |
| °C/day | °C/dzień | °C/Tag | °C/день | Unit abbreviation — but the slash form is language-neutral enough to keep as-is in most contexts. |
| throttle / slowdown | dławienie | Drosselung | троттлинг | GPU thermal slowdown. |
| "Show details" | Pokaż szczegóły | Details anzeigen | Показать подробности | |

## 6. What is never translated (with the reason)

- Shell commands, paths, config keys, JSON samples in `add_rig.html`:
  users copy-paste them into a terminal; translation would break them.
- API error messages (agent-facing, plan §2.1).
- Unit symbols (°C, W, MHz, GB/s, IOPS, kWh, Mbps, TFLOPS) and currency
  symbols ($).
- Telemetry identifiers (`eth0`, PCI bus IDs, UUIDs, serial numbers).
- Chart dataset suffixes that are interface/disk names from telemetry
  (e.g. `eth0 RX` — "eth0" part stays; only "RX"/"Errors" translate).
- Native language names (English/Polski/Deutsch/Русский) — must not
  enter the TSV (plan §8).

## 7. Length / layout constraints

- Nav items, buttons, tab labels, table headers must stay short: PL/DE
  can run ~30% longer than EN. The TSV `status` column records where a
  shorter alternative was chosen (e.g. DE "Bericht" not
  "Berichtsübersicht"; RU "Отчёт" not "Отчёт о работе").
- Where the German noun compound would exceed the layout, the shorter
  synonym from the glossary is used.
- The audit-log action words ("Created", "Revoked", "Reactivated",
  "Deleted", "Updated", "Transferred") must stay distinguishable when
  translated; the same verb root is used for tag/key variants.

## 8. Emoji prefixes

Strings like "🟢 Active", "🔴 Revoked", "⚠️ This key is used by N rigs",
"✓ No errors" keep the emoji; translations translate only the words.
Emoji are part of the msgid and must appear in translations unchanged.

## 9. Punctuation

- PL/DE/RU sentences end with `.` `!` `?` as in English; ellipsis `…`
  kept.
- Quotes: PL and RU use „…" (lower-opening, inner apostrophe "); DE
  uses „…" as well. Inside msgids that use `"`, the TSV keeps the
  original ASCII quotes — the `.po` files escape them; do not change
  quote style mid-string.

## 10. Email (password reset) specifics

- Subject: "GPU Rig Monitor — password reset" style: keep brand
  untranslated, translate the rest. The template
  `password_reset_email.html` is plain text; translations must keep the
  same line breaks as msgid where line breaks matter (blocktranslate
  trimmed).
- No HTML in the email template; no tags to preserve.

## 11. Language code notes

- `en` has no catalog (source). `pl`, `de`, `ru` catalogs generated by
  `makemessages` with correct `Plural-Forms` headers.
- Cookie values validated against `LANGUAGES` by `set_language`.

## 12. Process

- The first fill of every `.po` comes from this TSV (plan §9); native
  review can refine entries afterwards without changing the workflow.
- `docs/future_plans/i18n/ui_strings.tsv` is the translation memory;
  unmatched msgids found by later `makemessages` runs are translated on
  the spot, then added back to the TSV.
