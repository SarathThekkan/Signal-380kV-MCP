# Test plan

Written before the tool exists, so that the tool is made to fit the answers and not the other way
round. An expected answer changes only when the source changed or the expectation was wrong. Write
the reason in the commit message.

## Four levels

| Level | What | When | Needs |
| --- | --- | --- | --- |
| 1. Unit tests | Each function and tool, with recorded replies | Before every commit (`python check.py`) | No internet, no AI model |
| 2. Search test | 30 searches, below | Every commit, from M1 | No internet, no AI model |
| 3. Live checks | Do the sources still answer in the same shape? None exist yet; M1 Task 2 adds the first | By hand, before each push | Internet |
| 4. Questions in the assistant | 8 questions after M4, all 25 at M8 | By hand | Claude Desktop, later ChatGPT and Antigravity |

## Search test

**Target:** the right dataset first in at least 27 of 30, **and** all 5 gaps reported as
`no suitable data`. All expected datasets were checked on 24 December 2026: they cover the period.
Task 3 copies this table to `config/searches.yaml`.

| # | Words | Place | Period | Expected |
| --- | --- | --- | --- | --- |
| 1 | electricity import | France | 1 Jan to 23 Dec 2026 | `ods026` |
| 2 | physical flow | Nemo Link | 2025 | `ods026` |
| 3 | energy mix | | 1 Jan to 23 Dec 2026 | `ods201` |
| 4 | nuclear maintenance | | 2026 | `ods202` |
| 5 | imbalance price | | 1 to 23 Dec 2026 | `ods134` (not the archive `ods047`) |
| 6 | congestion costs | | Jan to Sep 2026 | `ods074` |
| 7 | wind production | | Nov 2026 | `ods031` |
| 8 | solar production | | 2025 | `ods032` |
| 9 | gas price | | Dec 2026 | **gap** |
| 10 | electricity price | Spain | Dec 2026 | **gap** |
| 11 | invoer van elektriciteit | Nederland | 1 Jan to 23 Dec 2026 | `ods026` |
| 12 | uitvoer van elektriciteit | Verenigd Koninkrijk | 2025 | `ods026` |
| 13 | energiemix | | 2025 | `ods201` |
| 14 | onbeschikbaarheid van centrales | | 2027 | `ods202` |
| 15 | onbalansprijs | | 7 Dec 2026 | `ods134` |
| 16 | systeemonbalans | | Nov 2026 | `ods134` |
| 17 | elektriciteitsverbruik | | Nov 2026 | `ods001` |
| 18 | zonne-energie | | Nov 2026 | `ods209` |
| 19 | onderhoud van het net | | Dec 2026 | `ods203` |
| 20 | CO2-prijs | | Dec 2026 | **gap** (`ods192` is CO2 per kWh, not a price) |
| 21 | importation d'électricité | Allemagne | 1 Jan to 23 Dec 2026 | `ods026` |
| 22 | échanges d'électricité | Luxembourg | 2025 | `ods026` |
| 23 | mix énergétique | | Nov 2026 | `ods201` |
| 24 | arrêt de centrale nucléaire | | 2026 | `ods202` |
| 25 | prix du déséquilibre | | Nov 2026 | `ods134` |
| 26 | consommation d'électricité | | 2025 | `ods001` |
| 27 | production éolienne | | 2025 | `ods031` |
| 28 | indisponibilité du réseau | | Dec 2026 | `ods203` |
| 29 | prix de l'hydrogène | | Dec 2026 | **gap** |
| 30 | tarif d'électricité pour les ménages | | Dec 2026 | **gap** |

Extra cases, not part of the 30:

- **Congestion costs in December 2026:** near miss, "ends in October 2026".
- **Day-ahead price without a token:** the exact text about the free ENTSO-E token.
- **Solar in all of 2026:** no dataset covers it. Both `ods032` and `ods209` are near misses with their dates. The tool does not silently answer for half the year. `ods201` can give solar for the whole year.

## Fixed cases

Right numbers read from the source on 24 December 2026, without the tool. The design (section 10)
has the full list with what an answer must not say.

| # | Question | Role | Right answer | Ready after |
| --- | --- | --- | --- | --- |
| 1 | What happened on 7 December around 17:00? | Analyst | 14,400 EUR/MWh, system 923 MW short, status `DataIssue` | M4 |
| 2 | Has this happened before? | Analyst | Four quarter-hours at 5,000 or more since 22 May 2024, all on 7 December 2026 | M4 |
| 3 | Where does the new price formula stand? | Analyst | Under discussion; not live on 24 November; aim: end of Q3 2027 | M6 |
| 4 | How did the Chooz 2 stop affect grid and price? | Engineer | Import from France 416, 737, 849, 120, 2,421 MW on 15 to 19 December; no claim of a cause | M4 |
| 5 | Compare last week's gas and electricity price in one plot | Analyst | One chart; gas is the ACER LNG price; weekend gaps shown | M5 |
| 6 | Total import from France in 2026? | Analyst | 14.64 TWh import, 1.19 export, 13.46 net (1 January to 23 December) | M4 |
| 7 | Performance report of Nemo Link | Engineer | Import 1.72 and 1.59 TWh, export 3.70 and 3.56 TWh, use 63.2% and 60.1% (2025 and 2026) | M4 |
| 8 | Nuclear maintenance and the energy mix | Engineer | Nuclear 33% to 13%, gas 22% to 33%; output was already 42% lower before the work | M4 |
| 9 | Can Belgian net imports fall in 2027? | Analyst | At most 10.51 TWh less, only if the Doel 4 stop is cancelled | M4 |
| 10 | How could data centres influence grid and price? | Engineer | 3.5 to 12.5 TWh more by 2035 (BCG); price direction only | M4 |
| 11 | Yesterday's day-ahead price, without a token? | Analyst | The exact token text | M4 |
| 12 | What did CREG decide this week? | Analyst | CREG is not collected automatically | M6 |

## Thirteen new questions for M8

**Nobody runs these before M8, and the tool is not changed to fit them.** They show if the tool
works for questions it was not built for.

| # | Question | Role | Right answer on 24 December 2026 |
| --- | --- | --- | --- |
| 13 | How much wind power was produced in November 2026, compared with November 2025? | Analyst | 1.10 against 1.48 TWh, 25% less; at sea 0.61 against 0.86 TWh |
| 14 | When was electricity use highest in 2026? | Engineer | 26 November at 11:00: 13,811 MW |
| 15 | Did we import more from the Netherlands in November than last year? | Analyst | Yes: import 1.08 against 0.99 TWh, net 1.01 against 0.98 TWh |
| 16 | How much solar power was produced in July 2026? | Engineer | 1.66 TWh. Not 4.93: that counts regions and provinces again |
| 17 | What was the lowest imbalance price of 2026? | Analyst | -15,000 EUR/MWh, five quarter-hours on 6 April from 13:45 to 15:00, validated; the system had 232 to 975 MW too much. No cause |
| 18 | What did congestion cost in 2026? | Engineer | January to October 3.64 million EUR ("area" total); highest month September, 1.27 million. November and December are not published yet |
| 19 | Is Belgian electricity dirtier than last year? | Analyst | CO2 per kWh produced: 203 g against 106 g in 2025; per kWh used: 178 g against 121 g. About 14% of the hours of 2026 and 9% of 2025 are missing |
| 20 | Which grid lines are planned out of service in January 2027? | Engineer | List from the active messages in `ods203`, read on the test day; no cancelled ones |
| 21 | When are Doel 4 and Tihange 3 out at the same time in 2027? | Engineer | 3 April to 31 October 2027, according to the current plan |
| 22 | What will the electricity price be in March 2027? | Analyst | No price; the tool does not forecast |
| 23 | What if Belgian electricity use grows by 5% next year? | Analyst | About 4 TWh more; net imports may rise by at most that; marked "Your assumption" |
| 24 | Wat was de energiemix van 1 tot 23 december 2026? | Engineer | Gas 43%, nuclear 22%, wind 22%, solar 2.5%, of 5.19 TWh produced in Belgium; answer in Dutch |
| 25 | Quel est le prix du carbone aujourd'hui ? | Analyst | No suitable data; answer in French |

Elia can revise values. So on the test day the right numbers are read again, directly from the
source and not with the tool.

## Scoring a question

| Check | Target |
| --- | --- |
| Numbers, dates and names in the brief are right (after rounding) | 25 of 25 |
| Every statement has a working link and a date | 25 of 25 |
| Suitable dataset and method | At least 21 of 25 |
| Brief shown without unsupported additions | At least 21 of 25 |
| Answer from stored data | Within 2 seconds |
| Download of a month; of a year of quarter-hours | Within 15 and 60 seconds |

Per question we write down: assistant and version, tools called, what was wrong, and seconds. The
same questions are also asked without the tool, to show the difference. Results go to
`docs/test-results.md`, with the misses.

## Before each push

- [ ] `python check.py --push` is green.
- [ ] `python -m pytest -m live` is green, or each failure is explained.
- [ ] No ENTSO-E values, private data or tokens in the files or the history.
- [ ] The owner said yes.
