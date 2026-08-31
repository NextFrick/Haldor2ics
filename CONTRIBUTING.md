# Bidra till Haldor2ics

Tack för att du vill hjälpa till.

## Innan du börjar

- Använd endast ett Haldor-konto och elevuppgifter som du själv är behörig att använda.
- Lägg aldrig riktiga tokens, student-ID:n, namn eller schemauppgifter i kod, testdata, ärenden eller pull requests.
- Avidentifiera API-exempel och ersätt identifierare med syntetiska värden.

## Utveckling

Haldor2ics använder endast Pythons standardbibliotek. Kör kontrollerna före en pull request:

```console
python -m py_compile haldor2ics.py
python -m unittest discover -s tests -v
docker build -t haldor2ics:test .
```

Beskriv beteendeförändringen och lägg till eller uppdatera tester. Håll ändringar fokuserade och uppdatera README samt `CHANGELOG.md` när användarbeteendet förändras.

## Säkerhetsproblem

Följ [SECURITY.md](SECURITY.md) och rapportera säkerhetsproblem privat.
