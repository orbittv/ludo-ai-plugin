---
name: ludo-assets
description: >-
  Generate 2D game art, icons, UI assets, backgrounds, animated PNG spritesheets,
  8-direction sprite rotations, 16-tile autotile sets, and remove backgrounds via Ludo.ai API.
  Activate whenever the user asks to generate images, sprites, spritesheets, or tilesets with
  Ludo / LudoAI / Ludo.ai, or when built-in image-generator quota is exhausted.
---

# Ludo.ai Game Assets Workflow (`ludo-assets`)

This plugin connects Antigravity to `https://api.ludo.ai/api` and downloads ready-to-use files (`.png`, `.gif`, `.webp`, `.meta.json`, `.tileset.json`) directly into the user's project directory—working just like the built-in image generator.

## Available MCP Tools

1. **`ludo_check_account`** — Verify API key configuration, active plan, and `credits.available`.
2. **`ludo_generate_image`** — Generate static 2D assets:
   - Pick the right `image_type`:
     - Characters / monsters / objects: `'sprite'` (or `'sprite-vfx'` for effects)
     - Icons & UI: `'icon'`, `'item-icon'`, `'ui_asset'`, `'logo'`
     - Backgrounds: `'fixed_background'`, `'side_scrolling_background'`, `'vertical_scrolling_background'`, `'parallax_layer'`
     - Illustrations & cards: `'portrait'`, `'card-art'`, `'splash'`, `'art'`
   - Match visual style of an existing project asset by passing its local file path in `style_image`.
   - Set `remove_bg: true` if you generated a non-transparent type and want automatic background isolation.
3. **`ludo_generate_spritesheet`** — Generate animated transparent PNG spritesheets + `<stem>.meta.json`:
   - **Image-to-Spritesheet:** Pass an existing local sprite file or URL in `initial_image` + `motion_prompt`.
   - **Text-to-Spritesheet (single call):** Omit `initial_image` and pass `character_prompt` + `motion_prompt` (+ optional `art_style`, `perspective`). The tool automatically generates `<stem>_base.png` first and animates it into `<stem>.png`!
   - **Model selection:**
     - `'ignis-pixel'` — best for low-res pixel art (`8-Bit Pixel`, `16-Bit Pixel`, `Micro Pixel`); supports durations `1`–`5`s.
     - `'hydra'` (default) — best motion tracking and prompt adherence for general 2D styles; durations `3`–`5`s.
     - `'griffin-hd'` — highest-fidelity 768p animations; fixed `5`s duration.
     - `'ignis'` — most economical for simple shapes/motions; durations `1`–`5`s.
   - Rule of thumb for `frames`: allow ~1 second of `duration` per 16 frames (e.g. `frames: 16, duration: 2` on `ignis-pixel`, or `frames: 36, duration: 3` on `hydra`).
   - Check `warnings` in the response: if `bad_loop` is flagged, offer or run `ludo_sprite_variation(action='edit_spritesheet', edit_mode='fix_loop', spritesheet_url=...)`.
4. **`ludo_sprite_variation`** — Follow-up sprite tools:
   - `action: 'rotate'` — Rotate a character sprite to `camera_rotation` (`0, 45, 90, 135, 180, -135, -90, -45`) for 4-dir / 8-dir character sheets.
   - `action: 'pose'` — Put an existing sprite into a new pose (`Attack Ready`, `Jump Preparation`, `Other` + `description`).
   - `action: 'edit_spritesheet'` — Repair loop seams (`fix_loop`), expand clipped borders (`outpaint`), refine detail (`improve`), or apply a text edit (`prompt`).
5. **`ludo_generate_tileset`** — Seamless tiles & 16-tile (4x4) autotile sets:
   - `mode: 'tileset'` (default) — Pass `tile_a_prompt` (e.g. `'lush green grass'`) and optional `tile_b_prompt` (e.g. `'golden sand'`) or existing tile files (`tile_a`, `tile_b`), plus `grid` (`'square'` for top-down, `'diamond'` for 2:1 isometric). Automatically creates base tiles, builds the 4x4 autotile atlas PNG, and writes `<stem>.tileset.json` with corner/side rules for Godot, Unity, or Tiled.
   - `mode: 'single_tile'` — Generate one seamless repeating tile.
   - `mode: 'edit_tileset'` — Restyle an entire tileset (`atlas_url` + `prompt`, e.g. `'cover in snow'`).
6. **`ludo_remove_background`** — Isolate subject on transparent PNG from any local image or URL (`crop: true` to trim empty margins).
7. **`ludo_edit_image`** — Modify an existing local image via text prompt (with optional `mask` and `reference_image`).
8. **`ludo_convert_pixel_art`** — `operation: 'pixel_art'` snaps any image or messy AI pixel art onto a crisp pixel grid with optional `palette_size` (**FREE — 0 credits!**). `operation: 'upscale'` upscales resolution.

## Output Path & Presentation Guidelines

- Always pass an explicit `output_path` inside the user's active project/workspace (e.g. `<workspace>/assets/sprites/hero_run.png`). If no workspace is open, save under `C:/Users/Dima/.gemini/antigravity/scratch/ludo-assets/`.
- Visually inspect important generated sprites/sheets with `read_file` when verifying layout or transparency.
- Always link saved files using clickable `file:///` markdown links in your response.
- If a tool reports that the API key is not configured yet, point the user to [ludo_config.json](file:///C:/Users/Dima/.gemini/config/plugins/ludo-ai/ludo_config.json) — pasting `"api_key"` there takes effect immediately without restarting Antigravity.

## Direct CLI Fallback (for Subagents or Batch Scripts)

You (or the `ludo-generator` subagent) can also invoke any tool directly via CLI:
```powershell
python "C:\Users\Dima\.gemini\config\plugins\ludo-ai\scripts\ludo_mcp_server.py" --cli ludo_check_account
python "C:\Users\Dima\.gemini\config\plugins\ludo-ai\scripts\ludo_mcp_server.py" --cli ludo_generate_spritesheet --args-file "path/to/args.json"
```
