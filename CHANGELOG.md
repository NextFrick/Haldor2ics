# Ändringslogg

Projektet följer [Semantic Versioning](https://semver.org/).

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
