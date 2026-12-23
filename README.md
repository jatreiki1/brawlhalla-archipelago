# Brawlhalla Archipelago Client

Standalone desktop GUI client and overlay for the **Brawlhalla** Archipelago (`brawlhalla.apworld`, `v0.4.3`) integration.

## What's Included
- `brawlhalla_app.py` — Standalone dark-mode desktop GUI (no terminal required after packaging).
- `brawlhalla_overlay.py` — Optional compact always-on-top Tkinter overlay.
- `brawlhalla_client.py` — Async WebSocket companion client and local state persistence.
- `brawlhalla.apworld` — Archipelago world package for room/seed generation.

## Setup for Players
1. Extract the release zip into its own folder (do not run `BrawlhallaAP.exe` directly from inside Windows Explorer's zip preview).
2. If you are hosting or patching a room, place `brawlhalla.apworld` in your Archipelago `custom_worlds` directory.
3. Launch `BrawlhallaAP.exe`.
4. Enter your **Room / Server**, **Slot**, and optional **Password**, then click **Connect**.
5. Select an unlocked Legend and click **Send Victory Check** (or double-click a Legend row).

## Notes & Caveats
- **Windows SmartScreen:** Unsigned builds may show a SmartScreen warning on first launch (**More info → Run anyway**).
- **Replay Auto-Watch:** Watches `~/BrawlhallaReplays` (or a custom folder) for new `.replay` files. Replay files do not reliably encode match outcomes, so keep **Auto-Send** off unless you want to verify or undo accidental checks.
- **Per-slot saves:** Leaving **Save File** blank falls back to a slot-scoped filename (`brawlhalla_save_<slot>.json`) to avoid cross-room mixups.