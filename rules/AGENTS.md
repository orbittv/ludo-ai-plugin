# Ludo.ai Asset Generation Routing

- When the user explicitly asks to generate or edit images, icons, backgrounds, sprites, animated spritesheets, or tilesets using **Ludo**, **LudoAI**, or **Ludo.ai** (or asks for an alternative because built-in image generation quota is exhausted):
  1. Read the `ludo-assets` skill (`C:/Users/Dima/.gemini/config/plugins/ludo-ai/skills/ludo-assets/SKILL.md`) for model and parameter guidelines.
  2. Use the `ludo-ai` MCP tools (`ludo_generate_image`, `ludo_generate_spritesheet`, `ludo_generate_tileset`, `ludo_remove_background`, `ludo_edit_image`, `ludo_convert_pixel_art`, `ludo_sprite_variation`, `ludo_check_account`) — or delegate multi-asset batches to the `ludo-generator` subagent — instead of calling the built-in `image-generator`.
  3. Always save assets directly to the requested project folder (or `C:/Users/Dima/.gemini/antigravity/scratch/ludo-assets/` when no workspace is open) and return clickable `file:///` links.
- Do **not** replace the built-in `image-generator` on regular prompts that do not mention LudoAI unless built-in image quota fails or the user asks you to use LudoAI.
