# MemoPPT v5.2 Plugin & Host Contract (Hermes vs Coding Agents)

MemoPPT v5.2 separates its **stateless deterministic slide engine** from **host memory & asset search**.

- **Hermes (e.g., Amy)**: owns long-term memory, customer isolation, and knowledge-base / MCP image retrieval. MemoPPT exposes four frozen JSON contracts and a `--no-local-store` / `MEMOPPT_HOST=hermes` mode that never reads or writes local SQLite.
- **Generic Coding Agents (Claude Code, Codex, Cursor, OpenCode, Antigravity)**: use the exact same four JSON contracts via MemoPPT's built-in local adapter (`layouts.sqlite` + `asset_find` + `pdf_figure`).

---

## 1. Four Frozen Stateless Contracts

| Schema | Direction | Producer / Consumer |
|---|---|---|
| `memoppt.edit-events/1` | Output | `memoppt feedback --generated a.pptx --final b.pptx --emit-only` (zero source text, A/B/C/D confidence, `is_repair` separated) |
| `memoppt.prefs/1` | Input | Passed via `--prefs prefs.json` to `prepare`, `slot-brief`, `recipe`, `apply-archetype` (whitelist-clamped; hard gates always win) |
| `memoppt.media-requests/2` | Output | `memoppt resolve --project <dir> --requests-only` (multi-slot per page keyed by `slot_id`, aspect/min_px/policy/suggested_fit) |
| `memoppt.assets/2` | Input | Supplied via `memoppt resolve --project <dir> --assets assets.json --no-local-store` and verified by `memoppt media-verify` |

Supporting sidecar:
- `memoppt.edit-map/1` (`<stem>.edit_map.json`): emitted beside `generated.pptx` so OOXML diff attributes edits back to `archetype_id` + `block_id` + `role` + `has_fit_warning`. Keep it alongside `generated.pptx` for post-delivery diffing.

---

## 2. Three Thin Hooks for Hermes

Hermes does not need a MemoPPT SDK; implement three host-side hooks calling MemoPPT CLI:

```python
# Hook 1: Before drafting — supply frozen customer/genre preference snapshot
prefs = hermes_memory.get_preferences(scope_id=client_scope, genre=genre)  # -> memoppt.prefs/1
# Pass to MemoPPT:
#   MEMOPPT_HOST=hermes memoppt prepare --project proj --genre executive_report --prefs prefs.json --no-local-store
#   MEMOPPT_HOST=hermes memoppt slot-brief --blueprint bp.json --prefs prefs.json --no-local-store

# Hook 2: Media slot retrieval — search KB / drive / local assets and fill memoppt.assets/2
#   MEMOPPT_HOST=hermes memoppt resolve --project proj --requests-only
#   assets_v2 = hermes_kb.find_assets(media_requests_2)
#   MEMOPPT_HOST=hermes memoppt media-verify --manifest assets_v2.json --requests proj/media_requests.json
#   MEMOPPT_HOST=hermes memoppt resolve --project proj --payload payload.json --assets assets_v2.json --no-local-store
#   MEMOPPT_HOST=hermes memoppt build --project proj --html-dir proj/html --payload proj/payload.resolved.json -o out.pptx --no-local-store

# Hook 3: After human edits — extract zero-text structured edit events into Hermes memory
#   MEMOPPT_HOST=hermes memoppt feedback --generated out.pptx --final boss.pptx --edit-map out.edit_map.json --emit-only
#   hermes_memory.consume_edit_events(edit_events_1)
# Optional deterministic aggregation (pure function, no SQLite):
#   MEMOPPT_HOST=hermes memoppt insights --events all_events.jsonl --scope client:acme --no-local-store
```

---

## 3. Anti-Conflict & Privacy Rules

1. **No Silent Merge**: `--prefs` always overrides local SQLite; `--no-local-store` (or `MEMOPPT_HOST=hermes`) forbids all local SQLite reads/writes across `prepare`, `resolve`, `build`, `feedback`, `insights`, and `slot-brief`.
2. **Hard Gates > Preferences**: `fact_lock`, `deck_lint`, `topology_lint`, and `media-verify` can never be bypassed by preferences.
3. **Repair Isolation**: edits on blocks flagged with `has_fit_warning=true` are emitted with `is_repair=true` and excluded from aesthetic preference rules.
4. **Zero Source Text**: `edit-events/1` and `prefs/1` contain only enums, numeric ratios/budgets, confidence grades, and anonymous IDs.
5. **Client Isolation (Local Adapter)**: `library_db.query_assets_db(..., scope="client:a")` only returns assets tagged with `client:a` or `brand_shared`.
