# i18n Glossary — fixed terminology (pl / de / ru)

Source language: English. These translations are **binding**: the same
English term always gets the same translation in every string. Rows are
the seed of every TSV translation; when a term is missing here, add it
here first, then translate.

| English | Polish | German | Russian | Notes |
|---|---|---|---|---|
| rig | rig | Rig | rig | Loanword in all three; do not translate to "maszyna"/"Rechner"/"машина" — it is a named entity in the UI. Capitalize "Rig" in German nouns. |
| fleet | flota | Flotte | парк | "Fleet Overview" → "Przegląd floty". |
| Fleet Overview | Przegląd floty | Flottenübersicht | Обзор парка rigs | Page title; PL uses genitive. |
| telemetry | telemetria | Telemetrie | телеметрия | |
| snapshot | migawka | Snapshot | снапшот | PL: "migawka" (common usage); RU keeps the loanword as widely used. |
| tag | tag | Tag | тег | PL: indeclinable "tag" as used in dev tools. |
| API key | klucz API | API-Schlüssel | ключ API | |
| stale | nieaktualne | veraltet | устарел | Status: rig that stopped sending data but is not fully offline. PL neuter to match "dane". |
| offline | offline | offline | офлайн | Status badge. |
| online | online | online | онлайн | Status badge. |
| dashboard | panel | Dashboard | панель | RU "панель" without "управления" (shorter). |
| report | raport | Bericht | отчёт | Tab name on rig detail. |
| Report | Raport | Bericht | Отчёт | Tab label. |
| Activity | Aktywność | Aktivität | Активность | Nav item; audit log page title "Activity Feed". |
| Activity Feed | Dziennik aktywności | Aktivitätsprotokoll | Журнал активности | |
| uptime | czas pracy | Betriebszeit | время работы | |
| power draw | pobór mocy | Leistungsaufnahme | потребление мощности | GPU power draw. |
| power consumption | zużycie energii | Stromverbrauch | потребление энергии | |
| cooling efficiency | wydajność chłodzenia | Kühleffizienz | эффективность охлаждения | Report metric. |
| VRAM | VRAM | VRAM | VRAM | Do not expand. |
| GPU temperature | temperatura GPU | GPU-Temperatur | температура GPU | |
| fan speed | prędkość wentylatora | Lüftergeschwindigkeit | скорость вентилятора | |
| clock speed | taktowanie | Taktfrequenz | тактовая частота | |
| core clock | taktowanie rdzenia | Kerntakt | частота ядер | |
| memory clock | taktowanie pamięci | Speichertakt | частота памяти | |
| utilization | wykorzystanie | Auslastung | загрузка | GPU/CPU utilization. |
| Core Utilization | Wykorzystanie rdzenia | Kernauslastung | Загрузка ядра | Report metric row. |
| Memory Controller Utilization | Wykorzystanie kontrolera pamięci | Speichercontroller-Auslastung | Загрузка контроллера памяти | |
| threshold | próg | Schwelle | порог | |
| exceedance | przekroczenie | Überschreitung | превышение | Temperature threshold exceedance. |
| percentile | percentyl | Perzentil | перцентиль | P50/P95/P99 rows. |
| reboot | restart | Neustart | перезагрузка | |
| chart | wykres | Diagramm | график | |
| Historical Charts | Wykresy historyczne | Historische Diagramme | Исторические графики | Tab name. |
| Live Metrics | Metryki na żywo | Live-Metriken | Метрики реального времени | Tab name. |
| Containers | Kontenery | Container | Контейнery | Tab name. |
| Errors | Błędy | Fehler | Ошибки | Tab name. |
| balance | saldo | Guthaben | баланс | Vast.ai balance. |
| earnings | zarobki | Einnahmen | доход | Vast.ai earnings. |
| invoice | faktura | Rechnung | счёт | Vast.ai invoices. |
| transaction | transakcja | Transaktion | транзакция | |
| machine | maszyna | Maschine | машина | Vast.ai machine card. |
| reliability | niezawodność | Zuverlässigkeit | надёжность | Vast.ai field. |
| occupancy | obłożenie | Auslastung | занятость | Vast.ai GPU occupancy. |
| listed | wystawiona | gelistet | выставлен | Vast.ai listing status. |
| hostname | nazwa hosta | Hostname | имя хоста | Keep Latin "hostname" out where a natural word exists. |
| bandwidth | przepustowość | Bandbreite | пропускная способность | |
| storage | pamięć masowa | Speicher | хранилище | Disk storage; not RAM. |
| bandwidth up/down | przepustowość wysyłania/pobierania | Bandbreite hoch/runter | пропускная способность вверх/вниз | Vast.ai earnings columns. |
| Power Settings | Ustawienia zasilania | Energieeinstellungen | Настройки питания | Profile section. |
| electricity rate | taryfa energetyczna | Stromtarif | тариф на электроэнергию | Profile field. |
| estimated | szacowane | geschätzt | расчётное | "Est." abbreviations. |
| show emails | pokaż adresy e-mail | E-Mails anzeigen | Показать email | JS toggle button. |
| hide emails | ukryj adresy e-mail | E-Mails verbergen | Скрыть email | JS toggle button. |
| Loading chart data... | Ładowanie danych wykresu... | Diagrammdaten werden geladen... | Загрузка данных графика... | JS. |
| No data available for this period. | Brak danych za ten okres. | Für diesen Zeitraum liegen keine Daten vor. | Нет данных за этот период. | JS empty status. |
| Unable to load chart data. | Nie udało się wczytać danych wykresu. | Diagrammdaten konnten nicht geladen werden. | Не удалось загрузить данные графика. | JS error status. |
| Active job | Aktywne zadanie | Aktiver Job | Активная задача | Chart tooltip + table title attr. |
| No active job | Brak aktywnego zadania | Kein aktiver Job | Нет активной задачи | |
| Upload (network) | wysyłanie | Upload | отдача | net_tx; RU short "отдача". |
| Download (network) | pobieranie | Download | приём | net_rx. |
| Never (last seen) | Nigdy | Nie | Никогда | last_seen_short fallback. |
| Agent | agent | Agent | агент | Monitoring agent column. |
| Save | Zapisz | Speichern | Сохранить | |
| Cancel | Anuluj | Abbrechen | Отмена | |
| Delete | Usuń | Löschen | Удалить | |
| Edit | Edytuj | Bearbeiten | Изменить | |
| Create | Utwórz | Erstellen | Создать | |
| Revoke | Unieważnij | Widerrufen | Отозвать | API key action. |
| Reactivate | Aktywuj ponownie | Reaktivieren | Реактивировать | API key action. |
| Sign In | Zaloguj się | Anmelden | Войти | |
| Logout | Wyloguj się | Abmelden | Выйти | |
| Create Account | Utwórz konto | Konto erstellen | Создать аккаунт | |
| Password | Hasło | Passwort | Пароль | |
| Email | Adres e-mail | E-Mail | Email | RU keeps Latin "email" (common usage). |
| Failed login attempt | Nieudana próba logowania | Fehlgeschlagener Anmeldeversuch | Неудачная попытка входа | Audit log. |
| Transferred API key | Przeniesiono klucz API | API-Schlüssel übertragen | Ключ API передан | Audit log. |
| New rig enrolled | Zarejestrowano nowy rig | Neues Rig registriert | Зарегистрирован новый rig | Audit log. |
| Renamed rig | Zmieniono nazwę riga | Rig umbenannt | Переименован rig | Audit log. |
| Added tag | Dodano tag | Tag hinzugefügt | Добавлен тег | Audit log. |
| Removed tag | Usunięto tag | Tag entfernt | Удалён тег | Audit log. |
| Temperature | Temperatura | Temperatur | Температура | |
| Power Draw | Pobór mocy | Leistungsaufnahme | Потребление мощности | Report row label. |
| Fan Speed | Prędkość wentylatora | Lüftergeschwindigkeit | Скорость вентилятора | Report row label. |
| VRAM Used | Użycie VRAM | VRAM-Nutzung | Использовано VRAM | Report row label. |
| Averages | średnie | Durchschnitt | средние | Report section header. |
| Max | Maks. | Max. | Макс. | |
| Average | Średnia | Durchschnitt | Среднее | |
| Total | Razem | Gesamt | Всего | |
| Samples | Próbki | Samples | Сэмплы | |
| Invalid chart API response. | Nieprawidłowa odpowiedź API wykresu. | Ungültige Diagramm-API-Antwort. | Некорректный ответ API графика. | JS. |
| Dataset length does not match chart labels. | Długość zbioru danych nie zgadza się z etykietami wykresu. | Datensatzlänge stimmt nicht mit den Diagrammbezeichnungen überein. | Длина набора данных не совпадает с метками графика. | JS. |
| Chart dataset contains an invalid value. | Zestaw danych wykresu zawiera nieprawidłową wartość. | Der Diagrammdatensatz enthält einen ungültigen Wert. | Набор данных графика содержит недопустимое значение. | JS. |
| Chart datasets use different time ranges. | Zestawy danych wykresu obejmują różne zakresy czasu. | Diagrammdatensätze verwenden unterschiedliche Zeiträume. | Наборы данных графика используют разные диапазоны времени. | JS. |
| The chart API returned invalid JSON. | API wykresu zwróciło nieprawidłowy JSON. | Die Diagramm-API gab ungültiges JSON zurück. | API графика вернул некорректный JSON. | JS. |
| Unnamed series | Seria bez nazwy | Unbenannte Serie | Безымянный ряд | JS. |
| Read / Write (disk) | odczyt / zapis | Lesen / Schreiben | чтение / запись | Disk metrics. |
| Received / Transmitted (network) | odebrane / wysłane | empfangen / gesendet | получено / отправлено | Network report rows. |
| Increase | zwiększ | erhöhen | увеличить | |
| Decrease | zmniejsz | verringern | уменшить | Typo guard: never "увелишить". |
| Archive | archiwum | Archiv | архив | |

## Never translate

- Brand names: `GPU Rig Monitor`, `GPU Rig Monitoring Platform`, `Vast.ai`,
  `GitHub`, `NVIDIA`, `Docker`, `Ubuntu`, `PostgreSQL`, `HTMX`.
- Units and symbols: `°C`, `%`, `W`, `MHz`, `GB`, `MB`, `GB/s`, `MB/s`,
  `Mbps`, `IOPS`, `kWh`, `$`, `h`, `d`, `min`, `TFLOPS`.
- Shell commands, file paths, config keys (`rig_uuid:`, `api_key:`,
  `server_endpoint:`, `expected_gpu_count:`), URLs, JSON samples,
  `sudoers` entries, cron expressions.
- API routes and API error messages (`/api/v1/…`) — see plan §2.1.
- Telemetry identifiers: `eth0`, GPU UUIDs, PCI bus IDs, serial numbers.
- Native language names in the selector: English, Polski, Deutsch, Русский.
