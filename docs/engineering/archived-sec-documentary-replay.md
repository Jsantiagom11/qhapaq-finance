# SEC documentary replay for the archived MVP

The 2026-11-27 economic MVP uses the component-first debt policy from
`b86c726ebd33729ef4df3ee060c6514893a970f0`. At each period end it tries
long-term current and noncurrent debt plus commercial paper, then the two
long-term components alone. Both alternatives require a complete filing context.

Commit `f8440f7dee3d022b94eed0f1dc7303087514236f` restricted selection to the
latest filing context for the endpoint and added the verified carrying-amount
alternative. For UBER, the historical policy finds FY1 debt of 10,521,000,000
USD in filing `0001543151-26-000015`. The new policy uses the later comparative
context for that endpoint, where the authorized representations cannot establish
coverage. At the newer period end the verified carrying-amount alternative
admits LATEST debt of 15,664,000,000 USD from filing `0001543151-26-000041`.
The documentary replay reproduces the archived matrix from the parent
`255bf574e2b42a37cc6bbfa081bed160dd9c6b08` and raises
`CANONICAL_REPLAY_MISMATCH` from `f8440f7` on the same inputs.

Both policies wrote issuer cache entries labeled `sec-canonicalizer-v3`.
The locator selects the historical policy only for the registered snapshot
identity, after validating the seal and the report's snapshot and dataset
identities. The seal binds the snapshot's file manifest and digests. The issuer
snapshot must still equal the result of replay against sealed SEC facts. New
acquisitions and unregistered seals use the current policy.

| Archived artifact | Identity |
| --- | --- |
| Snapshot | `diamond-snapshot:c33ff785483b05ac86fd5bb1b5b0f9c5f38d8b863409cea42aa36b1bc58962b8` |
| Dataset | `48c33bc848559dd17547c20811da1951ca22121bc3cbf414b25e8f42ee737327` |
| Opportunities JSON SHA-256 | `52a8a82cecc61f7800575c2adf725f6de6a5c188597e596c42ce29225119ace9` |
| Documentary matrix SHA-256 | `ffd540f0d560fcd6831875ea63ab7a1123448b9dad391f84020d9071b5635c41` |

Use the original sealed snapshot and Opportunities JSON as inputs and write a
separate file for comparison with the archived matrix.

```sh
uv run --locked python tools/build_sec_locator_audit.py \
  --snapshot-root "$SNAPSHOT" --opportunities "$OPPORTUNITIES" --output "$REPLAY"
cmp "$REPLAY" "$ARCHIVED_MATRIX"
```

The archived matrix has 354 observations, with 353 exact filing matches and
one observation classified as missing SEC filing evidence.
