# Haldor2ics

Haldor2ics är en inofficiell, självhostad brygga som omvandlar en vårdnadshavares Haldor-schema till en prenumererbar iCalendar-feed (`.ics`).

Tjänsten körs i en liten Docker-container, förnyar Haldor-sessionen automatiskt, cachar det senast fungerande schemat och publicerar kalendern på en hemlig URL. Haldor2ics har ingen koppling till och stöds inte av Haldor AB.

> [!WARNING]
> En Haldor refresh-token ger åtkomst till vårdnadshavaruppgifter. Behandla den som ett lösenord. Lägg aldrig `.env` i Git och publicera aldrig tokens i ärenden, skärmbilder, chattar eller loggar.

## Funktioner

- Automatisk synkronisering och säker refresh-tokenrotation.
- Ett eller flera barn i samma kalender.
- Prenumererbar ICS-feed för Outlook, Apple Kalender, Google Kalender och andra kompatibla klienter.
- Beständig cache som fortsätter fungera om Haldor tillfälligt ligger nere.
- Stabilt aktivitets-ID när Haldor tillhandahåller ett ID.
- Health- och statuskontroller utan tokens eller student-ID:n.
- Valfria SMTP-varningar vid upprepade synkroniseringsfel och när tjänsten återhämtar sig.
- Valfria e-postmeddelanden om nya Haldor-inlägg, händelser och olästa meddelanden.
- Inga externa Python-beroenden.

## Du behöver

- Docker med Docker Compose.
- En refresh-token från din egen autentiserade Haldor-session.
- Ett eller flera Haldor-student-ID:n som tillhör ditt konto.
- En lång slumpmässig hemlighet för kalenderadressen.

Haldor har inget dokumenterat API eller officiellt API-nyckelflöde för detta användningsfall. Instruktionerna nedan är därför för tekniskt vana användare och kan sluta fungera om Haldor ändrar sina applikationer. Haldor2ics frågar aldrig efter ditt användarnamn, lösenord eller BankID.

## Hitta Haldor-värdena

Variabelnamnen är avsiktliga:

- `HALDOR_REFRESH_TOKEN` står i singular eftersom det finns en aktuell token som ersätts vid rotation.
- `HALDOR_STUDENT_IDS` står i plural eftersom ett eller flera UUID:n kan anges kommaseparerade.

### Student-ID

1. Öppna [https://vh.haldor.se](https://vh.haldor.se) i Edge eller Chrome och logga in som vårdnadshavare.
2. Öppna utvecklarverktygen med `F12` och välj **Network/Nätverk**.
3. Välj **Fetch/XHR** och öppna eller ladda om barnets schema i Haldor.
4. Filtrera anropen på `studentList` eller `schedule`.
5. Ett schemaanrop innehåller en adress av följande form:

   ```text
   /api/Guardians/me/students/00000000-0000-0000-0000-000000000000/schedule/...
   ```

6. Kopiera endast UUID:t mellan `students/` och `/schedule`. Det är värdet för `HALDOR_STUDENT_IDS`.

Flera barn anges kommaseparerade:

```dotenv
HALDOR_STUDENT_IDS=första-studentens-uuid,andra-studentens-uuid
```

### Refresh-token

Följande metod är verifierad i Haldors webbapp med Microsoft Edge. Chrome har motsvarande utvecklarverktyg.

1. Öppna ett nytt InPrivate-/inkognitofönster så att installationen får en separat Haldor-session.
2. Gå till [https://vh.haldor.se](https://vh.haldor.se) och logga in som vårdnadshavare.
3. Tryck `F12`, välj **Application/Program** och expandera **Local storage/Lokal lagring** under **Storage/Lagring**.
4. Välj `https://vh.haldor.se` och filtrera tabellen på `refre` eller `refreshtoken`.
5. Välj posten vars värde innehåller båda följande fält:

   ```text
   "clientId":"haldor.guardian.native"
   "credentialType":"RefreshToken"
   ```

6. Expandera eller kopiera JSON-värdet. Kopiera endast innehållet i fältet `secret`, utan citattecken. Det är värdet för `HALDOR_REFRESH_TOKEN`.
7. Klistra in värdet direkt i `.env`, stäng det privata webbläsarfönstret och använd inte den sessionen igen.

   ```dotenv
   HALDOR_REFRESH_TOKEN=innehållet-från-secret
   ```

Kopiera inte `idToken`, `accessToken`, Local Storage-nyckeln, `homeAccountId` eller hela JSON-objektet. Haldor2ics behöver endast `secret` från posten märkt `RefreshToken`.

Haldor2ics roterar tokenen vid start. Om samma privata webbläsarsession används igen kan webbläsaren eller Haldor2ics återanvända en gammal token och ogiltigförklara kedjan. Håll därför din vanliga Haldor-session åtskild från det tillfälliga privata fönstret.

> [!IMPORTANT]
> Utvecklarverktygen visar `secret` i klartext. Om värdet har synts i en skärmbild eller delats någonstans ska du stänga den privata sessionen och upprepa proceduren innan Haldor2ics startas.

## Installation

1. Klona eller ladda ner repot.
2. Kopiera `.env.example` till `.env`:

   ```console
   cp .env.example .env
   ```

   I PowerShell:

   ```powershell
   Copy-Item .env.example .env
   ```

3. Fyll i dina egna värden:

   ```dotenv
   HALDOR_REFRESH_TOKEN=din-aktuella-refresh-token
   HALDOR_STUDENT_IDS=ditt-student-id
   CALENDAR_SECRET=en-lång-slumpmässig-hemlighet
   ```

   Generera gärna `CALENDAR_SECRET` med en lösenordshanterare eller `openssl rand -hex 32`. Värdet måste vara minst 24 tecken.

4. Starta tjänsten:

   ```console
   docker compose up -d --build
   ```

   Compose läser autentiseringsuppgifterna direkt från `.env`; importera inte filen manuellt till PowerShell med `Set-Item Env:`.

5. Kontrollera status:

   ```console
   docker compose logs --tail=50
   curl http://localhost:8080/status
   ```

   En lyckad synkronisering visar `last_success`, tomt `last_error` och ett positivt `event_count`.

6. Prenumerera med följande adress:

   ```text
   http://DIN-SERVER:8080/calendar/DIN-CALENDAR-SECRET.ics
   ```

För åtkomst över internet ska Haldor2ics placeras bakom en HTTPS-reverse proxy. Publicera inte ett okrypterat HTTP-flöde: hela kalenderadressen fungerar som en autentiseringsuppgift.

## Uppdatering och tokenrotation

Den första refresh-tokenen läses från `.env`. Haldor kan rotera den vid varje användning, så Haldor2ics sparar den senaste tokenen atomiskt i Docker-volymen.

Vid senare omstarter används den sparade tokenen så länge värdet i `.env` är oförändrat. Om du avsiktligt ersätter tokenen i `.env` upptäcker Haldor2ics ändringen och startar en ny rotationskedja.

Kör inte flera klienter mot samma konto och token. Parallella refresh-anrop kan ogiltigförklara tokenkedjan.

Om sessionen återkallas eller löper ut hämtar du en ny refresh-token, ersätter värdet i `.env` och kör:

```console
docker compose up -d --build --force-recreate
```

## Endpoints

| Endpoint | Funktion |
| --- | --- |
| `/calendar/<secret>.ics` | Prenumererbar kalenderfeed |
| `/health` | Returnerar `200` efter första lyckade synkroniseringen |
| `/status` | Version, synkronisering, antal aktiviteter och säker status för innehållskontroller |

Ingen endpoint returnerar refresh-token, access-token eller student-ID.

## Beteende

- En synkronisering körs direkt vid start och därefter var 30:e minut som standard.
- Datumintervallet delas upp i sjudagarsanrop eftersom Haldors API är odokumenterat.
- En nyroterad refresh-token sparas innan schemat hämtas.
- Föregående kalender behålls om Haldor är otillgängligt eller returnerar ett okänt/tomt svar.
- Haldors `startTime` utan offset tolkas som UTC och `length` som minuter.
- Händelsetider skrivs som UTC i ICS-filen och visas i lokal tid av kalenderklienten.
- Haldors aktivitets-ID används för stabila ICS-UID:n när ett sådant finns.

Kalenderklienten bestämmer själv hur ofta externa prenumerationer hämtas. En ändring kan därför visas senare än Haldor2ics eget synkroniseringsintervall.

## E-postvarningar (valfritt)

Haldor2ics kan skicka e-post direkt när flera synkroniseringar i rad har misslyckats. Funktionen reagerar på synkresultatet i programmet och behöver därför inte läsa eller tolka loggfilen. Lägg exempelvis följande i `.env` för en vanlig SMTP-server med STARTTLS:

```dotenv
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=anvandare@example.com
SMTP_PASSWORD=app-losenord
SMTP_FROM=anvandare@example.com
SMTP_TO=du@example.com
SMTP_STARTTLS=true
SMTP_SSL=false
ALERT_AFTER_FAILURES=2
ALERT_COOLDOWN_MINUTES=360
ALERT_ON_RECOVERY=true
# Aktivera även mejl om nya inlägg, händelser och meddelanden:
CONTENT_EMAIL_ENABLED=true
CONTENT_INTERVAL_MINUTES=5
```

Starta därefter om containern:

```console
docker compose up -d --build --force-recreate
docker compose logs --tail=50
```

Lämna `SMTP_HOST` och `SMTP_TO` tomma för att stänga av funktionen. Port 587 med `SMTP_STARTTLS=true` är vanligast. För direkt TLS används normalt port 465 med `SMTP_SSL=true` och `SMTP_STARTTLS=false`. Om din server tillåter okrypterad SMTP kan båda sättas till `false`, men det rekommenderas endast på ett betrott internt nät.

Standardinställningen skickar en varning efter två fel i rad, därefter högst en ny varning var sjätte timme så länge felet kvarstår. När synkroniseringen fungerar igen skickas ett återställningsmejl. Mejl innehåller inga tokens, student-ID:n eller kalenderadresser. SMTP-fel loggas separat och påverkar inte kalendercachen.

En intern e-postvarning kan inte skickas om hela containern, servern eller internetanslutningen ligger nere. Använd gärna en extern övervakning av `/health` om även sådana avbrott ska upptäckas.

## Mejl om nytt innehåll (valfritt)

När SMTP är konfigurerad och `CONTENT_EMAIL_ENABLED=true` bevakar Haldor2ics tre typer av innehåll för varje angivet barn:

- **Inlägg:** mejlet innehåller rubrik, avsändare, publiceringstid, textutdrag, viktighetsmarkering, händelsedatum och bilagenamn.
- **Händelser:** mejlet innehåller händelsetext, tidpunkt, typ och en länk tillbaka till Haldor.
- **Meddelanden:** Haldors räknar-API visar inte meddelandetext eller avsändare. Därför skickas ett generellt mejl när antalet olästa meddelanden ökar, med en länk till meddelandevyn.

Vid första aktiveringen sparas befintliga inlägg, händelser och meddelanderäknare som en baslinje utan utskick. Därefter används stabila ID:n för inlägg och händelser för att undvika dubbletter, även efter omstart. Signerade bilagelänkar förs avsiktligt inte vidare till e-post, eftersom de kan ge tidsbegränsad åtkomst till innehåll.

Meddelandebevakningen har en begränsning: en förändring kan missas om ett gammalt meddelande markeras som läst samtidigt som ett nytt anländer mellan två synkroniseringar och antalet olästa därför inte ökar.

Kalendern kontrolleras enligt `SYNC_INTERVAL_MINUTES`, medan inlägg, händelser och meddelanden kontrolleras separat enligt `CONTENT_INTERVAL_MINUTES`. Standardvärdet för innehåll är fem minuter och den nedre gränsen är fem minuter. Båda körs fortfarande i samma container och delar en samordnad Haldor-session.

Exempel med kalender var 30:e minut och innehåll var femte minut:

```dotenv
SYNC_INTERVAL_MINUTES=30
CONTENT_INTERVAL_MINUTES=5
```

Starta om den enda containern med:

```console
docker compose up -d --build
```

Kontrollera sedan med:

```console
docker compose logs --tail=50 haldor2ics
```

| Variabel | Standard | Betydelse |
| --- | --- | --- |
| `POSTS_PAGE_SIZE` | `25` | Antal senaste inlägg per barn som läses, 1–100 |

## Konfiguration

| Variabel | Standard | Betydelse |
| --- | --- | --- |
| `HALDOR_REFRESH_TOKEN` | krävs | Första refresh-tokenen för vårdnadshavaren |
| `HALDOR_STUDENT_IDS` | krävs | Ett eller flera kommaseparerade student-ID:n |
| `CALENDAR_SECRET` | krävs | Minst 24 slumpmässiga tecken |
| `CALENDAR_NAME` | `Haldor` | Namn som visas i kalenderklienten |
| `TZ` | `Europe/Stockholm` | Lokal tidszon för val av dagens datumintervall |
| `HALDOR_TIMEZONE` | `UTC` | Tidszon för Haldor-tider utan offset |
| `SYNC_INTERVAL_MINUTES` | `30` | Synkroniseringsintervall, minst 5 minuter |
| `DAYS_BACK` | `14` | Antal dagar bakåt |
| `DAYS_FORWARD` | `90` | Antal dagar framåt |
| `SCHEDULE_CHUNK_DAYS` | `7` | Antal dagar per Haldor-anrop, högst 31 |
| `HALDOR2ICS_PORT` | `8080` | Port som publiceras av Compose |
| `LOG_LEVEL` | `INFO` | Loggnivå |
| `SMTP_HOST` | avstängt | SMTP-server; tillsammans med `SMTP_TO` aktiverar detta varningar |
| `SMTP_PORT` | `587` (`465` med SSL) | SMTP-port |
| `SMTP_USERNAME` | tomt | Användarnamn; lämna tomt för server utan inloggning |
| `SMTP_PASSWORD` | tomt | SMTP-lösenord eller app-lösenord |
| `SMTP_FROM` | `SMTP_USERNAME` | Avsändaradress |
| `SMTP_TO` | avstängt | Mottagaradress |
| `SMTP_STARTTLS` | `true` | Uppgradera anslutningen med STARTTLS |
| `SMTP_SSL` | `false` | Använd direkt TLS; kan inte kombineras med STARTTLS |
| `ALERT_AFTER_FAILURES` | `2` | Antal fel i rad före första varningen |
| `ALERT_COOLDOWN_MINUTES` | `360` | Minsta tid mellan felvarningar |
| `ALERT_ON_RECOVERY` | `true` | Skicka mejl när synkroniseringen fungerar igen |
| `CONTENT_EMAIL_ENABLED` | `false` | Skicka e-post för nytt innehåll; kräver SMTP-inställningar |
| `CONTENT_INTERVAL_MINUTES` | `5` | Intervall för inlägg, händelser och meddelanden; minst 5 minuter |
| `POSTS_PAGE_SIZE` | `25` | Antal senaste inlägg per barn |

## Utveckling och test

Applikationen använder endast Pythons standardbibliotek.

```console
python -m py_compile haldor2ics.py
python -m unittest discover -s tests -v
docker build -t haldor2ics:test .
```

Testerna använder syntetiska data och kontaktar aldrig Haldor. GitHub Actions kör automatiskt tester med Python 3.11 och 3.13 samt verifierar Docker-bygget.

## Integritet och begränsningar

Projektet läser data med det konfigurerade vårdnadshavarkontots behörigheter. Kör det endast för konton och barn som du har rätt att komma åt. Skydda säkerhetskopior av Docker-volymen eftersom den innehåller aktuell refresh-token och ett cachat schema.

Haldors API för vårdnadshavare är odokumenterat. Endpoints och svarsfält kan ändras utan förvarning. Om parsningen slutar fungera behåller Haldor2ics den senaste fungerande kalendern och visar felet via `/status`.

## Bidra och rapportera säkerhetsproblem

Se [CONTRIBUTING.md](CONTRIBUTING.md) för bidrag och [SECURITY.md](SECURITY.md) för privat rapportering av sårbarheter.

## Licens

[MIT](LICENSE) © Haldor2ics contributors.
