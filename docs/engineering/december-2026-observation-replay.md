# December 2026 observation and ranking replay

This procedure uses artifacts held in local evidence storage. Git includes code and identities.
The sealed caches, SEC filings, Yahoo responses and generated company dossiers remain outside Git.

## Frozen identities

| Artifact | Identity |
| --- | --- |
| November 27, 2026 snapshot | `diamond-snapshot:c33ff785483b05ac86fd5bb1b5b0f9c5f38d8b863409cea42aa36b1bc58962b8` |
| November Opportunities JSON SHA-256 | `52a8a82cecc61f7800575c2adf725f6de6a5c188597e596c42ce29225119ace9` |
| December 17, 2026 snapshot | `diamond-snapshot:a0d6b0907c822adc8def1509ac74763e4c086741f791b19ed4dc32e51bdef0ab` |
| December dataset | `db55c689d27611cdca7aacfd3b9b0a6d396c0faa9568b598817e78c72c23a54b` |
| December Opportunities JSON SHA-256 | `03518e56986fd5f9b88df4c903ad7f02d7c108925eb895dd8375b312c42e6ded` |
| December CandidateSet | `e78e9acc4bc3e746ee817c0c6a858f6d4d672dfbb0e72f023ecdcbd95c86d5f7` |
| Seven-issuer evidence supplement | `e512ed57b1658740ee90a38c2d855dbc066e1b37fbdea6fcd9b8b6dc3ed586a9` |
| 92-security evidence supplement | `5dc8d0200b22cbd6e0937dd49cb17297e7f0c177283ddb9bb41d381da6f46366` |
| Experiment results JSON SHA-256 | `d535a82c7c6b9a861ffa6001a220c5553ae8ae5f9610a517429ef5c0150ade69` |
| Experiment ranking CSV SHA-256 | `1bf2dd4e5324a49411e688107c8b7310f62892bdb619e762d8680f16f6b26ac3` |

## Offline reproduction

Set these paths to the preserved bundles. The November and December directories contain
`snapshot/manifest.json`, `snapshot/cache/` and their original Opportunities outputs.
Each supplement contains `supplement.json` and `evidence/`. Use a fresh output directory.

```bash
NOV=/path/to/november/report
DEC=/path/to/december/report
S7=/path/to/seven-issuer-supplement
S92=/path/to/priority-92-supplement
RUN="$PWD/output/december-observation-replay"

mkdir -p "$RUN/replay-nov" "$RUN/replay-dec"
ln -s "$(realpath "$NOV/snapshot")" "$RUN/replay-nov/snapshot"
ln -s "$(realpath "$DEC/snapshot")" "$RUN/replay-dec/snapshot"

uv run --locked qhapaq opportunities --as-of 2026-11-27 --universe sp500 \
  --cache-root "$RUN/unused" --output "$RUN/replay-nov" --top 10
uv run --locked qhapaq opportunities --as-of 2026-12-17 --universe sp500 \
  --cache-root "$RUN/unused" --output "$RUN/replay-dec" --top 5

for ext in json md; do
  cmp "$NOV/opportunities.$ext" "$RUN/replay-nov/opportunities.$ext" || exit 1
  cmp "$DEC/opportunities.$ext" "$RUN/replay-dec/opportunities.$ext" || exit 1
done

uv run --locked python -m tools.build_observation_pilot --report "$DEC/opportunities.json" \
  --supplement "$S92" --universe-file "$S92/evidence/cohort.json" --output "$RUN/priority92"
uv run --locked python -m tools.build_observation_pilot --report "$DEC/opportunities.json" \
  --supplement "$S7" --output "$RUN/control-seven"
uv run --locked python -m tools.replay_observation_experiment "$RUN" "$DEC/opportunities.json"
sha256sum "$RUN/resultados.json" "$RUN/ranking.csv"
```

The snapshot links point to the original seals. The Opportunities command reads and validates them
and writes its reports alongside the links. Both supplements bind to the original December
Opportunities JSON SHA-256 and verify their raw evidence inventories before generating dossiers.
The 92-security cohort comes from the sealed supplement.

The archived experiment tool is an offline reproduction harness. Use the regenerated dossiers
from the two preceding commands as inputs. It reconstructs the official rank order from the sealed
cache and verifies it against the manifest. It deduplicates the experimental sample by issuer and
uses eleven debt-independent percentiles with equal weights of 1/11. It preserves operating-company
eligibility, fundamental and price recency, the 130-calendar-day share-denominator screen, and the
existing peer and period rules. The JSON includes per-factor contributions, exclusions, sector
coverage and the 25 leave-one-issuer-out cases. It neither generates an official CandidateSet nor
runs valuation.

The 25 complete cases used one global peer group. Twenty were previously blocked issuers and five
were originally admitted, including one without official rank. Absence of comparable recent share
counts was the dominant constraint. The four common ranks and their Spearman of 0.80 characterize
this cutoff. An experiment selected for evidence availability cannot establish broad sector
representativeness, out-of-sample performance or STRICT_V1 point-in-time eligibility.
