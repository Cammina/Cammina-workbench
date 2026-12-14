# Safeguards for test profiles

Added 14 December 2026. The full rules are TP-1 to TP-11 in the vault's product
specification (`_docs/cammina-product-specification.md`, "Safeguards for test profiles"),
with decision D12. That file is the master copy. If the two differ, the specification wins
and this file is brought back in step.

The profile engine is not built yet. These rules are written down now so they are built in
from the start. This server is where people confirm evidence and where saves are checked, so
part of the work lands here.

## What this server has to do

| Rule | What the server does | Status |
|---|---|---|
| TP-3 Only confirmed evidence feeds profiles | Record who confirmed or corrected each evidence item and when, on every save that changes its status. The engine reads only items a person has confirmed | Not built |
| TP-4 Synthetic output never becomes evidence | Refuse a save that writes engine or AI output (runs, findings, generated wording) into an evidence folder, a marker list or co-occurrence data. Claude calls through this server are recorded already, which gives the trail | Not built |
| TP-7 What the company did is never a profile part | Refuse a profile that carries a system behaviour or journey context code as something the customer brings | Not built |
| TP-9 A person approves each profile set | Record the approval of each profile set version: who, when, and what they checked (sources mix, gaps, leads, labels). Only a signed-in person can approve | Not built |
| TP-10 AI wording stays within the marker library | Flag any AI-written profile wording that uses markers outside the reviewed marker library, for a person to check | Not built |

## What belongs to the profile engine

TP-1 (only combinations seen in evidence), TP-2 (every part links to its evidence),
TP-5 (sources mix and warning), TP-6 (anecdotal-only parts held back as leads),
TP-8 (gaps in the coverage report) and TP-11 (comparison with tests by real people) are
built in the engine. The server needs to store what they produce, under the same rules as
any other save.

## Each rule needs a test

When a rule is built, add a test under `tests/` that shows the server refusing the thing the
rule forbids, in the same way as `test_save.py` does for the existing save checks.
