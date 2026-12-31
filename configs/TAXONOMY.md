# Tagging taxonomy

The tags produced by `src/tagging` do two jobs:
- they are the **metadata filters** of the RAG index;
- they are the **nodes and edges** of the research knowledge graph.

Every type below therefore has a definition, a boundary rule against each type it can be confused with, and a reason to exist. This file is both the annotation guideline and the design record. When a rule changes, change it here first and then in the YAML.

| What | File | Runs on |
|---|---|---|
| Entity types, one task per type | [extraction/](extraction/) | each chunk, merged into one pass |
| Themes | [classification/theme.yaml](classification/theme.yaml) | each chunk |
| Sector (parked) | [sublabels/sector.yaml](sublabels/sector.yaml) | not compiled |
| Asset class, market coverage | *derived*, not predicted | each document |
| Publisher, author | *document metadata*, not tagged | each document |

## 1. Entity types

Each type is one extraction task in `configs/extraction/<type>.yaml`, and the type is a **node type** in the graph. The task's labels are the subtypes (§4); the model sees only those. `sector` is parked while its design is open.

| Key | Definition | Examples | Graph role |
|---|---|---|---|
| `person` | A named individual. Titles are not part of the span. A role without a name is not tagged. | Powell, Lagarde, Jensen Huang | node; `speaks_for` ORG |
| `organization` | A named institution. | the Fed, ECB, IMF, Treasury, Moody's, Apple, BlackRock | node; `sets` POLICY, `issues` INSTRUMENT, `in_sector` SECTOR |
| `instrument` | Anything traded or priced, specific or generic. | UST 10y, AAPL, S&P 500, EUR/USD, the yen, Bunds, HY, EM local bonds, Brent, gold, fed funds futures | node; asset class = f(label) |
| `sector` (parked) | An industry or sector grouping of companies. | semiconductors, European banks, the energy sector, housebuilders | node |
| `macro_variable` | An abstract economy-wide quantity. | inflation, growth, unemployment, wages, the output gap, term premium, financial conditions | node |
| `macro_indicator` | A published statistic with a release. | US CPI, core PCE, nonfarm payrolls, ISM manufacturing, euro area HICP, the Tankan | node; `measures` MACRO_VARIABLE |
| `policy` | A standing policy, programme, tool or measure set by an authority. | the fed funds rate, Bank Rate, QT, YCC, TLTRO, the tariffs, the Inflation Reduction Act, a fiscal rule | node; `affects` MACRO_VARIABLE |
| `geography` | A country, subnational place, region, economic bloc or market grouping. | Japan, Texas, Asia, the euro area, emerging markets, G10 | node; coverage = g(·) |
| `event` | A dated occurrence. | the FOMC meeting, the June ECB decision, the US election, the Ukraine war, the SVB collapse, Q3 earnings | node with a date; `involves` any node |

**Why these 9.**
- **PERSON and ORG** are the actors.
- **INSTRUMENT and SECTOR** are what investors hold and allocate between.
- **MACRO_VARIABLE, MACRO_INDICATOR and POLICY** are the macro causal chain: an authority sets a policy, the policy affects a variable, and an indicator measures the variable.
- **GEOGRAPHY** carries coverage.
- **EVENT** anchors all of it in time.

Each type answers a retrieval question that no other type does: "who said", "what to trade", "which economy", "which data", "what changed", "when".

**Not tagged.**
- **Publisher and author.** These come from document metadata and the parsed header, as `published_by` and `authored_by` edges. A firm or analyst *mentioned* in the text is still ORG or PERSON.
- **Credit ratings** (BBB+, investment grade). These are attributes of an issuer or instrument, for a later structured task.
- **Dates and numbers.** These are attributes, extracted in post-processing.

## 2. Boundary rules

Apply the rules in order. Each comes with the hard cases it settles.

1. **Set, measured, traded or abstract.** This is the main test between POLICY, MACRO_INDICATOR, INSTRUMENT and MACRO_VARIABLE.
   - Set by an authority → `policy`: "the fed funds rate", "Bank Rate", "the deposit rate".
   - A published statistic → `macro_indicator`: "CPI".
   - Traded or priced → `instrument`: "fed funds futures", "OIS", "10y yields".
   - An abstract quantity → `macro_variable`: "inflation", "rates" in the sense of the level of interest rates in general.
2. **Indicator or variable.** Does it have a release date?
   - "core PCE inflation" and "May payrolls" → `macro_indicator`.
   - "core inflation" and "employment" → `macro_variable`.
3. **Release or event.** A data release is tagged as its indicator, not as an event.
   - "Friday's payrolls" → `macro_indicator`.
   - "the FOMC meeting" → `event`.
4. **Policy or event.** A standing measure is a policy; a dated action is an event.
   - "the tariffs" and "QT" → `policy`.
   - "the April tariff announcement", "a June hike" and "the decision to end QT" → `event`.
5. **Metonymy.** Country and city names are always `geography`, even when they act. Explicit bodies are `organization`.
   - "China retaliated" and "Washington" → `geography`.
   - "the Chinese government", "the Fed" and "the Commission" → `organization`.
   - "the euro area" and "the EU" → `geography`; "the European Commission" → `organization`.
6. **Currency or country.**
   - "the yen", "JPY" and "the dollar" → `instrument`.
   - "Japan" and "the US" → `geography`.
7. **Sector or instrument.** A phrase that names a security type is an instrument; a phrase that names the industry is a sector.
   - "bank stocks", "bank AT1s" and "energy credit" → `instrument`.
   - "banks", "the energy sector" and "semiconductors" → `sector`.
   - A single named firm is `organization`.
8. **Instrument span.** Tag the whole noun phrase that names the priced thing, including tenor and measure. Post-processing splits the measure off as an attribute, so "10y UST yields" and "10y UST" link to the same node.
   - "10y UST yields", "EUR/USD 1m vol", "HY spreads", "Brent".
9. **Person span.** The name only.
   - "Chair Powell" → `Powell`.
   - "the Fed chair" is not tagged.
10. **Nesting.** Tag the longest span of a single type.
    - "the Bank of Japan" → one `organization`, not `geography` inside it.
    - "US CPI" → one `macro_indicator`.

## 3. Themes

The theme classifier says what a chunk is **about**; entities say what it **mentions**. Themes stay a classifier because several have no entity anchor (valuation, volatility, liquidity) and because being the subject is not the same as being mentioned. Document-level themes are a salience-weighted aggregate of chunk themes.

Each theme has a `group` for two-level filtering:

| Group | Themes |
|---|---|
| macro | growth, inflation, labour_market, external_balance, housing |
| policy | central_bank_policy, fiscal_policy, trade_policy, regulation |
| political | politics, geopolitics |
| markets | capital_flows, liquidity, volatility, valuation, supply_issuance |
| credit | sovereign_credit, corporate_credit, financial_stability |
| corporate | corporate |
| structural | climate, technology, commodity_supply |

`economic_data` and `technical` are deprecated. They describe a document's format or method, not its subject. They are candidates for a later `document_type` classifier: data preview or review, technical note, strategy, trade idea.

## 4. Subtypes: the labels of each type

Each entity type is its own extraction task, and its labels are the subtypes: `organization.yaml` has `central bank`, `regulator`, `company` and so on. The model extracts subtype spans directly, with a description for every label. The entity type is the task id, so it is never predicted separately.

**How it runs in GLiNER2.**
- GLiNER2 keeps one entity label set per schema. `merge_extraction` combines the per-type tasks into that set before compiling, so all types run in **one pass**.
- Merged label keys are `<type>.<subtype>` (e.g. `organization.central_bank`), which maps each result back to its type. A type's threshold moves onto its labels.
- Results come back keyed by display name, so **display names must be unique across all types**. The merge rejects a repeat, and this is why the macro labels read "price variable" and "price indicator".
- **Training uses the same merged task**, so the model trains on exactly the label set it sees at inference.

**Why not the alternatives.**
- **Coarse types plus GLiNER2 `entity_attributes`:** attribute labels cannot carry descriptions, and the descriptions are where the boundary rules live.
- **Coarse types plus a classification pass per span:** GLiNER2 classification scores whole texts, not spans, so this would mean one extra call per mention.

**What it costs.**
- About 56 labels and roughly 1,000 words of names and descriptions go into the encoder with every chunk, plus about 280 words for themes.
- Keep descriptions to about 20 words.
- If a smoke test shows the prompt crowds out the text or slows inference too much, split the merged set into two or three schemas (separate passes). The tasks do not change.

**Rules every label carries.** The model never sees the type-level definition, so each type's boundary rules (§2) live in its labels' descriptions:
- country names are geography even when they act;
- a data release is an indicator, not an event;
- a dated action is an event, not a policy;
- an indicator is a published series, a variable an abstract quantity.

**Design points.**
- **Instrument labels are asset classes** (rates, credit, equity, fx, commodity, digital_asset, multi_asset), so asset class is a lookup. Product form (cash, future, swap, option, NDF, index) is a post-processing attribute from a lexicon.
- **macro_variable and macro_indicator share one set of family keys** (activity, prices, labour, external, fiscal, monetary_financial, housing), so that the `measures` edge stays within a family. A test keeps the keys in sync.
- **The reference KB can still override a subtype** after linking. Countries, central banks, currencies and indicators are closed sets.

## 5. Derived document tags

Asset class and market coverage are **derived from linked entities, not classified**:
- every derived tag traces back to the spans that produced it;
- the graph stores facts rather than a second, possibly contradictory opinion;
- reclassifying something (a country moving into DM, a new regional definition) is a table edit, not a retrain;
- there is one model and one dataset instead of three.

Three conditions apply:
1. **A mention is not the subject.** Weight mentions by salience: count, share of mentions, and position (title, headings and the first paragraph weigh more). Assign a document tag only above a share threshold.
2. **Coverage uses the linked country of every type,** not only GEOGRAPHY. The BRL, Copom, the Fed and Bunds all imply a country. g works on GEOGRAPHY ∪ INSTRUMENT (currency, sovereign bond) ∪ ORGANIZATION (central bank, ministry), linked to a country reference table (ISO code, aliases, region, DM/EM/frontier).
3. **The derivation is measured, not assumed.** A small set of documents with gold doc-level labels is scored against the target label sets below.

**Asset class: f(instrument label).**
- Targets: equities, rates, credit, fx, commodities.
- `multi_asset` means three or more asset classes are salient.

**Market coverage: g(linked countries).** Targets, carried over from the retired classifier:

| Target | Definition |
|---|---|
| global | Several regions salient; worldwide or multi-region outlooks |
| dm | Developed markets as a group (G10, G7) |
| em | Emerging or frontier markets as a group, or any single EM economy |
| north_america | United States and Canada |
| europe | Euro area, UK, Switzerland, Nordics and other European markets |
| asia | East, South and Southeast Asia, including China, Japan, Korea and India |
| australasia | Australia and New Zealand |
| latam | Mexico, Central and South America and the Caribbean |
| ceemea | Central and Eastern Europe, Middle East and Africa (Poland, Czechia, Hungary, Romania, Türkiye, South Africa) |
| middle_east | Gulf and other Middle Eastern markets (Saudi Arabia, UAE, Qatar, Israel, Egypt) |
| africa | North and Sub-Saharan Africa (South Africa, Nigeria, Kenya) |

The targets overlap on purpose: Brazil is both `em` and `latam`. Membership comes from the country table. Market groupings mentioned directly in the text ("EM", "G10") count towards their own target.
