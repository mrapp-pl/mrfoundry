# Glossary

Foundry terms used in mrFOUNDRY, with the English term to use in documentation and code. The team works in Polish, so the Polish column helps keep names consistent. This file is the only place in the repo where Polish appears on purpose.

Use American English spelling (`mold`, `license`, `anonymized`). In identifiers, use the term from the "Identifier" column with a unit suffix where it holds a quantity (see rule 1 in [AGENTS.md](../AGENTS.md)).

| Polish | English | Identifier | Notes |
|---|---|---|---|
| odlew | casting | `casting` | |
| odlewnia | foundry | `foundry` | |
| model odlewu | casting model | `casting_model` | Input geometry (STL/STEP). |
| bryła | solid | `solid` | CAD solid, e.g. exported STEP body. |
| forma | mold | `mold` | |
| rdzeń | core | `core` | |
| technolog (odlewnik) | casting engineer | — | The user of Cast Design. |
| krzepnięcie | solidification | `solidification` | |
| moduł krzepnięcia | solidification modulus | `modulus_m` | Volume-to-cooling-surface ratio, in meters. |
| gorący węzeł, węzeł cieplny | hot spot | `hot_spot` | |
| skurcz | shrinkage | `shrinkage` | |
| jama skurczowa | shrinkage cavity | `shrinkage_cavity` | |
| nadlew | riser (feeder) | `riser` | Use "riser" in code; "feeder" only in prose when needed. |
| ochładzalnik | chill | `chill` | |
| układ wlewowy | gating system | `gating_system` | |
| wlew główny | sprue | `sprue` | |
| belka wlewowa | runner | `runner` | |
| wlew doprowadzający | ingate | `ingate` | |
| czas zalewania | pour time | `pour_time_s` | |
| silnik reguł | rules engine | — | Deterministic, see rule 5 in AGENTS.md. |

Add new terms here in the same PR that first uses them.
