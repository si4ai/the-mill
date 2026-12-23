# Concept tagger measurement (cards 976, 1339)

- labels: 100 rows, 11 functions; held-out slice 31 rows (30 percent of groups by name hash), train 69 rows
- labels: 20 toy rows (verbatim lines from docs/skills/office-*/TOY.md) and 80 written rows; builder hand labels, not yet reviewed by the scout desk. The phrase lists were curated from the same skill docs as the toy rows, so the toy rows favor the phrase method.
- seed 20261222; bootstrap 1000 row resamples; threshold grid tuned on train out-of-fold only
- embedding model BAAI/bge-small-en-v1.5, revision aa8f8b060edb00e03bfdd08813a2949946c8ba55, quantized onnx, 67.2 MB on disk, one CPU thread

## Held-out slice (all methods, same rows)

| method | precision | recall | f1 | f1 95 percent interval | f1 minus phrase, 95 percent interval |
|---|---|---|---|---|---|
| phrase | 0.852 | 0.676 | 0.754 | 0.632 to 0.857 | baseline |
| phrase_digest | 0.852 | 0.676 | 0.754 | 0.632 to 0.857 | +0.000 to +0.000 |
| tfidf_lr | 0.387 | 0.353 | 0.369 | 0.209 to 0.540 | -0.562 to -0.200 |
| embed_lr | 0.613 | 0.559 | 0.585 | 0.418 to 0.750 | -0.352 to +0.017 |
| embed_knn | 0.421 | 0.471 | 0.444 | 0.290 to 0.603 | -0.504 to -0.112 |

## Five-fold grouped cross validation (every row held out once)

| method | precision | recall | f1 | f1 95 percent interval | f1 minus phrase, 95 percent interval |
|---|---|---|---|---|---|
| phrase | 0.790 | 0.593 | 0.677 | 0.593 to 0.753 | baseline |
| phrase_digest | 0.790 | 0.593 | 0.677 | 0.593 to 0.753 | +0.000 to +0.000 |
| tfidf_lr | 0.596 | 0.602 | 0.599 | 0.512 to 0.685 | -0.181 to +0.031 |
| embed_lr | 0.731 | 0.704 | 0.717 | 0.642 to 0.789 | -0.053 to +0.139 |
| embed_knn | 0.482 | 0.491 | 0.486 | 0.398 to 0.573 | -0.301 to -0.085 |

## Per function, all rows (cross validation for trained methods)

| function | labels | phrase p / r | phrase_digest p / r | tfidf_lr p / r | embed_lr p / r | embed_knn p / r |
|---|---|---|---|---|---|---|
| engineering | 10 | 0.80 / 0.40 | 0.80 / 0.40 | 0.56 / 0.50 | 0.70 / 0.70 | 0.45 / 0.50 |
| finance | 10 | 1.00 / 0.80 | 1.00 / 0.80 | 0.45 / 0.50 | 0.56 / 0.90 | 0.38 / 0.50 |
| legal | 11 | 0.86 / 0.55 | 0.86 / 0.55 | 0.38 / 0.55 | 0.80 / 0.73 | 0.62 / 0.45 |
| marketing | 10 | 1.00 / 0.70 | 1.00 / 0.70 | 0.62 / 0.50 | 0.90 / 0.90 | 0.55 / 0.60 |
| mill-meta | 12 | 0.88 / 0.58 | 0.88 / 0.58 | 0.75 / 1.00 | 0.80 / 1.00 | 0.82 / 0.75 |
| ops | 9 | 0.78 / 0.78 | 0.78 / 0.78 | 0.78 / 0.78 | 0.70 / 0.78 | 0.30 / 0.33 |
| people | 9 | 0.88 / 0.78 | 0.88 / 0.78 | 0.80 / 0.44 | 0.75 / 0.67 | 0.42 / 0.56 |
| qa | 9 | 0.75 / 0.33 | 0.75 / 0.33 | 0.55 / 0.67 | 0.67 / 0.22 | 0.33 / 0.22 |
| research | 9 | 0.67 / 0.44 | 0.67 / 0.44 | 0.73 / 0.89 | 1.00 / 0.78 | 0.67 / 0.67 |
| sales | 9 | 0.54 / 0.78 | 0.54 / 0.78 | 0.25 / 0.11 | 0.40 / 0.22 | 0.22 / 0.22 |
| support | 10 | 0.67 / 0.40 | 0.67 / 0.40 | 0.67 / 0.60 | 0.70 / 0.70 | 0.50 / 0.50 |

## Cost on one CPU thread

| method | ms per text | artifact |
|---|---|---|
| phrase | 0.230 | package data, under 0.1 MB |
| tfidf_lr | 1.507 | vocabulary and weights fit on the labels, under 0.1 MB |
| embed_lr and embed_knn | 20.1 (batch of 100) | 67.2 MB model plus a small head |

## Chosen thresholds (tuned on train out-of-fold)

- tfidf_lr: 0.2
- embed_lr: 0.25
