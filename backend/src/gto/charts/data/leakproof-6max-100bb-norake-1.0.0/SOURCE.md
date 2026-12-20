# Provenance

Preflop ranges: Leakproof 6max-100bb-norake 1.0.0
(https://github.com/a-hanamoto/leakproof-preflop-ranges), CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Full license text: `LICENSE` in this folder.

- Upstream file: `data/6max-100bb-norake/1.0.0/nodes.json` at commit
  `b642f4fa35c78119333b07deb1016c87f4caa026`, copied unchanged.
- Changes: none to the file. The loader in `gto/charts/__init__.py` normalizes each strategy to
  sum exactly to 1 (upstream rounding leaves sums like 1.000001).
- Game: 6-max NLHE, 100bb, SB 0.5 / BB 1, no ante, no rake. Frequencies rounded to 1/6 steps for
  pairs and 25% for other hands. Upstream describes the data as a computed approximation with
  no warranty.
