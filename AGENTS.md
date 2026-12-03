# Zasady dla agentów AI i ludzi — mrFOUNDRY

Plan projektu i decyzje (ADR) są w prywatnym repo `mrapp-pl/mrfoundry-internal`, klonowanym obok tego: `../mrfoundry-internal/docs/PLAN.md` i `../mrfoundry-internal/docs/adr/`. Jeśli go nie widzisz, zapytaj człowieka. Nie zgaduj.

1. **Jednostki:** wewnątrz wyłącznie SI. Konwersje tylko w `mrf-app` i przy imporcie/eksporcie. Nazwy z sufiksem jednostki, np. `modulus_m`, `pour_time_s`.
2. **Żadnych magicznych liczb.** Każda stała jest w `data/constants/*.toml` ze źródłem (klucz BibTeX + strona) i zakresem ważności.
3. Nie zmieniaj `packages/mrf-rules/` ani `data/` bez nowego lub zmienionego testu.
4. **Nie wymyślaj źródeł.** Brak źródła oznacza `TODO(source)` i przerwanie zadania z pytaniem do człowieka.
5. **Reguły to czyste funkcje** na skalarach: bez I/O, losowości, NumPy, OCP i wywołań LLM. Zależą tylko od `mrf-core`.
6. **Asystent nigdy nie liczy sam.** Każda liczba w jego odpowiedzi pochodzi z wywołania narzędzia i jest w dzienniku.
7. **To repo jest publiczne.** Nie commituj plików CAD klientów, danych z odlewni ani planów i analiz biznesowych. Plany i analizy idą do `mrfoundry-internal`.
8. **Przed commitem** uruchom: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run pytest -m "not slow"`.
9. Conventional Commits. Jeden temat na PR. Złote pliki (`tests/golden/`) tylko w osobnym PR i tylko przez człowieka.
10. Decyzja architektoniczna oznacza nowy ADR w `mrfoundry-internal/docs/adr/`.
11. Wynik poza zakresem ważności reguły daje ostrzeżenie, nigdy cichy wynik.
12. Nie kopiuj kodu z projektów na licencji GPL (np. OpenFOAM) ani tekstów z norm i podręczników.
