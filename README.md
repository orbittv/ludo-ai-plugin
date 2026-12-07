# Ludo.ai Game Assets Plugin (`ludo-ai`)

Плагин для **Google Antigravity**, интегрирующий генератор игровых 2D-ассетов [Ludo.ai](https://ludo.ai/) напрямую через `https://api.ludo.ai/api`. Работает по принципу встроенного генератора картинок: сам отправляет задачу, ждет рендер, скачивает готовые `.png` / `.gif` и сохраняет JSON-метаданные сетки кадров или автотайлов в папку вашего проекта.

## Быстрое подключение API-ключа (без перезапуска)

Когда вы оформите подписку (Indie / Pro / Studio) на [app.ludo.ai](https://app.ludo.ai):

1. В личном кабинете Ludo.ai откройте **Profile -> API Keys** и создайте новый ключ.
2. Откройте файл `C:\Users\Dima\.gemini\config\plugins\ludo-ai\ludo_config.json`:
   ```json
   {
     "api_key": "ВСТАВЬТЕ_ВАШ_КЛЮЧ_СЮДА",
     "base_url": "https://api.ludo.ai/api",
     "default_output_dir": "C:/Users/Dima/.gemini/antigravity/scratch/ludo-assets",
     "poll_timeout_sec": 600
   }
   ```
3. Сохраните файл. **Перезапускать Antigravity не нужно** — MCP-сервер перечитывает `ludo_config.json` при каждом вызове.

## Что входит в плагин

### MCP-инструменты (доступны агенту напрямую)
- `ludo_check_account` — проверка настройки ключа, тарифа и остатка кредитов (`credits.available`).
- `ludo_generate_image` — генерация спрайтов, иконок (`icon`, `item-icon`), UI (`ui_asset`), фонов (`fixed_background`, `side_scrolling_background`, `parallax_layer`), портретов, карточек и текстур в 30+ стилях (или по стилю вашей референсной картинки `style_image`).
- `ludo_generate_spritesheet` — генерация анимированных прозрачных PNG-спрайтшитов + `<имя>.meta.json` (количество кадров, строки/столбцы, размер кадра, `loop_score`). Умеет работать как по готовому спрайту (`initial_image`), так и с нуля по тексту (`character_prompt` + `motion_prompt`).
- `ludo_sprite_variation` — поворот спрайта персонажа на 8 углов (`rotate`), смена позы (`pose`) и починка шва анимации (`edit_spritesheet` -> `fix_loop` / `outpaint` / `improve`).
- `ludo_generate_tileset` — создание бесшовных тайлов (`single_tile`) и готовых 16-тайловых (`4x4`) автотайл-атласов (`tileset`) для top-down и изометрии с экспортом `<имя>.tileset.json` для Godot / Unity / Tiled.
- `ludo_remove_background` — удаление фона с любой локальной картинки в прозрачный PNG.
- `ludo_edit_image` — редактирование локальных картинок текстом и маской.
- `ludo_convert_pixel_art` — выравнивание сетки и палитры pixel-art (**бесплатно, 0 кредитов**) или апскейл (`upscale`).

### Кастомный сабагент и навык
- Сабагент **`ludo-generator`** (`agents/ludo-generator.md`) — аналог встроенного `image-generator` для пакетной генерации игровых ассетов в отдельном контексте.
- Навык **`ludo-assets`** (`skills/ludo-assets/SKILL.md`) — инструкции по выбору моделей (`ignis-pixel`, `hydra`, `griffin-hd`, `ignis`) и параметров.

## Примеры запросов в чате Antigravity

- *«Проверь подключение к LudoAI»*
- *«Используй LudoAI для генерации спрайтшита бегущего киберпанк-самурая в стиле 16-Bit Pixel, 16 кадров, и сохрани в `assets/sprites/samurai_run.png`»*
- *«Через LudoAI сгенерируй набор из 4 иконок зелий в стиле Hand-Painted и удали фон»*
- *«Используй LudoAI: сделай top-down тайлсет перехода травы в песчаный берег в папку `assets/tiles/`»*
- *«Удали фон у картинки `assets/raw_boss.png` через LudoAI с обрезкой пустых краев»*
