# Foundry

Extract, Normalize, Enrich and Publish for Furnish's product ingestion: turns the
vendor pages Furnace stores in bronze into validated products for Concierge.
See [CLAUDE.md](CLAUDE.md) for commands and layout, and the root repo's
`docs/design/ingestion-pipeline.md` for the design.

```bash
make build && make test
make extract VENDOR=costco && make report VENDOR=costco
```
