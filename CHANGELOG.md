# Ändringslogg

Projektet följer [Semantic Versioning](https://semver.org/).

## [0.4.0] - 2026-09-16

### Tillagt

- Separat `CONTENT_INTERVAL_MINUTES` för inlägg, händelser och meddelanden.
- Kortlivad återanvändning av access-token mellan innehållskontroller för att undvika onödig tokenrotation.

### Ändrat

- Kalendern använder fortsatt `SYNC_INTERVAL_MINUTES`, medan innehåll kontrolleras var femte minut som standard.
- Lägsta tillåtna innehållsintervall är fem minuter för att begränsa belastningen på Haldors odokumenterade API.

## [0.3.0] - 2026-09-16

### Tillagt

- Valfria e-postmeddelanden för nya Haldor-inlägg och händelser.
- Generella e-postnotiser när antalet olästa Haldor-meddelanden ökar.
- Beständig baslinje och deduplicering som förhindrar utskick av gammalt innehåll vid första aktiveringen.
- Separat felstatus för inlägg, händelser och meddelanden utan att kalenderns health-status påverkas.

### Säkerhet

- Signerade bilageadresser och elev-ID:n inkluderas inte i e-postmeddelanden.

## [0.2.0] - 2026-09-02

### Tillagt

- Valfria SMTP-varningar efter ett konfigurerbart antal synkroniseringsfel.
- Spärrtid för upprepade varningar och valfritt återställningsmejl.
- Stöd för SMTP med STARTTLS, direkt TLS eller okrypterad anslutning.

## [0.1.0] - 2026-08-31

Första publika versionen.

### Tillagt

- Docker- och Docker Compose-installation.
- Automatisk OAuth-refresh med atomisk lagring av roterad refresh-token.
- Hämtning av schema för ett eller flera student-ID:n.
- Generering av prenumererbar iCalendar-feed med stabila UID:n när Haldor tillhandahåller aktivitets-ID.
- Cachning av senast fungerande kalender vid tillfälliga fel.
- Hemlig kalenderadress samt status- och health-endpoints.
- Stöd för Haldors verifierade format `startTime` plus `length`.
- Automatiska tester och GitHub Actions.
