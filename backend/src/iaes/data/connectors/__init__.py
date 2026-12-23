"""Live source connectors (M6). Each one is an ingestion adapter: it fetches from a public source, turns the
response into rows, and hands them to the normal pipeline (or, for FX, into `fx_rates`) with provenance back to
the exact request. Tests run them against recorded fixtures (`fixtures/`), never the live network."""
