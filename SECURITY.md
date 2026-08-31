# Säkerhet

## Rapportera en sårbarhet

Publicera inte säkerhetsproblem, refresh-tokens, student-ID:n, kalenderadresser eller skärmbilder med autentiseringsuppgifter i ett publikt GitHub-ärende.

Använd i första hand GitHubs funktion **Report a vulnerability** under repots flik **Security**. Repoägaren bör aktivera *Private vulnerability reporting* i GitHub-inställningarna efter publicering.

Beskriv problemet, vilken version som påverkas och hur det kan reproduceras med syntetiska uppgifter. Bifoga aldrig en fungerande Haldor-token.

## Versioner

Säkerhetsuppdateringar görs för den senaste publicerade versionen. Projektet använder ett odokumenterat tredjeparts-API och kan inte garantera att integrationen fortsätter fungera efter ändringar hos Haldor.

## Hemligheter

En Haldor refresh-token ger åtkomst med vårdnadshavarens behörigheter. Kalenderns hemliga URL ger läsbehörighet till det genererade schemat. Båda ska hanteras som lösenord och bytas om de röjs.
