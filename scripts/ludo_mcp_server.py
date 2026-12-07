#!/usr/bin/env python3
"""
Ludo.ai Local MCP Server & CLI for Google Antigravity.

Connects to https://api.ludo.ai/api (OpenAPI v0.9.10), handles async job long-polling,
local reference image uploads, automatic asset downloading, lossless format conversion
(e.g. WebP -> RGBA PNG via Pillow when .png is requested), and spritesheet/tileset
JSON metadata export.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import io
import json
import os
import re
import ssl
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import certifi  # type: ignore
except ImportError:
    certifi = None

try:
    from PIL import Image  # type: ignore
except ImportError:
    Image = None


SERVER_NAME = "ludo-ai"
SERVER_VERSION = "1.0.0"
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PLUGIN_ROOT / "ludo_config.json"
DEFAULT_BASE_URL = "https://api.ludo.ai/api"
DEFAULT_FALLBACK_DIR = Path.home() / ".gemini" / "antigravity" / "scratch" / "ludo-assets"

PLACEHOLDER_KEYS = {
    "",
    "PASTE_YOUR_LUDO_API_KEY_HERE",
    "YOUR_API_KEY",
    "YOUR_LUDO_API_KEY",
}

IMAGE_TYPES = [
    "generic",
    "screenshot",
    "art",
    "asset",
    "sprite",
    "sprite-vfx",
    "sprite-tiling-horizontal",
    "sprite-tiling-vertical",
    "scatter-pattern",
    "icon",
    "logo",
    "ui_asset",
    "fixed_background",
    "side_scrolling_background",
    "vertical_scrolling_background",
    "parallax_layer",
    "texture",
    "tile",
    "item-icon",
    "portrait",
    "card-art",
    "splash",
    "3d",
]

ART_STYLES = [
    "Any style",
    "Cel-Shaded",
    "Inked Painterly",
    "Illustration",
    "Western Cartoon",
    "Anime",
    "Chibi",
    "Micro Pixel",
    "8-Bit Pixel",
    "16-Bit Pixel",
    "32-Bit Pixel",
    "Free Pixel",
    "Hand-Painted",
    "Digital Painting",
    "Comic Book",
    "Block Print",
    "Sketch",
    "Watercolor",
    "Stylized 3D",
    "Pixar Style",
    "Low Poly",
    "Photorealistic 3D",
    "Voxel Art",
    "Retro 3D",
    "Flat Design",
    "Minimalist",
    "Silhouette",
    "Noir",
    "Neon",
    "Glitch Art",
    "Claymation",
    "Paper Craft",
    "Textile",
]

PERSPECTIVES = [
    "Any perspective",
    "Side-Scroll",
    "Isometric",
    "High Angle",
    "Top-Down",
    "2.5D",
    "First-Person",
    "Third-Person",
    "Over-the-Shoulder",
    "Free Camera",
]

ASPECT_RATIOS = [
    "default",
    "ar_1_1",
    "ar_4_3",
    "ar_16_9",
    "ar_19_9",
    "ar_3_4",
    "ar_9_16",
    "ar_9_19",
]

SPRITE_MODELS = [
    "hydra",
    "ignis-pixel",
    "griffin-hd",
    "ignis",
]

SPRITE_POSES = [
    "Idle (Front)",
    "Idle (Back)",
    "Idle (Left Facing)",
    "Idle (Right Facing)",
    "Walk (Left)",
    "Walk (Right)",
    "Walk (Towards the camera)",
    "Walk (Away from the camera)",
    "Run (Left)",
    "Run (Right)",
    "Run (Towards the camera)",
    "Run (Away from the camera)",
    "Crouching",
    "Crawling",
    "Sitting",
    "Defending / Blocking",
    "Attack Ready",
    "Jump Preparation",
    "Sleeping",
    "Flying",
    "Other",
]


class LudoError(Exception):
    """Controlled error surfaced cleanly to the MCP caller."""


def _ssl_context() -> ssl.SSLContext:
    if certifi is not None:
        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


def load_runtime_config() -> Dict[str, Any]:
    """Reloads ludo_config.json dynamically on every tool invocation (no restart required)."""
    cfg: Dict[str, Any] = {
        "api_key": "",
        "base_url": DEFAULT_BASE_URL,
        "default_output_dir": str(DEFAULT_FALLBACK_DIR),
        "poll_timeout_sec": 600,
        "key_source": "none",
    }

    if CONFIG_PATH.is_file():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if raw.get("base_url"):
                    cfg["base_url"] = str(raw["base_url"]).rstrip("/")
                if raw.get("default_output_dir"):
                    cfg["default_output_dir"] = str(raw["default_output_dir"])
                if raw.get("poll_timeout_sec"):
                    cfg["poll_timeout_sec"] = int(raw["poll_timeout_sec"])
                file_key = str(raw.get("api_key") or "").strip()
                if file_key and file_key not in PLACEHOLDER_KEYS:
                    cfg["api_key"] = _clean_key(file_key)
                    cfg["key_source"] = str(CONFIG_PATH).replace("\\", "/")
        except Exception as exc:
            sys.stderr.write(f"[ludo-ai] Warning reading {CONFIG_PATH}: {exc}\n")

    if not cfg["api_key"]:
        env_key = (os.environ.get("LUDO_API_KEY") or "").strip()
        if env_key and env_key not in PLACEHOLDER_KEYS:
            cfg["api_key"] = _clean_key(env_key)
            cfg["key_source"] = "env:LUDO_API_KEY"

    return cfg


def _clean_key(raw_key: str) -> str:
    key = raw_key.strip()
    for prefix in ("ApiKey ", "apikey ", "Bearer ", "bearer "):
        if key.startswith(prefix):
            key = key[len(prefix):].strip()
    return key


def _missing_key_message() -> str:
    cfg_posix = str(CONFIG_PATH).replace("\\", "/")
    mcp_posix = str(PLUGIN_ROOT / "mcp_config.json").replace("\\", "/")
    return (
        "API-ключ Ludo.ai пока не настроен.\n\n"
        "Как подключить (перезапуск Antigravity НЕ требуется):\n"
        "1. Оформите подписку с доступом к API (Indie / Pro / Studio) на https://app.ludo.ai\n"
        "2. Создайте ключ в меню Profile -> API Keys.\n"
        f"3. Откройте файл конфигурации: {cfg_posix}\n"
        '   и вставьте ключ в поле `"api_key": "ВАШ_КЛЮЧ"`.\n'
        f"   (Альтернативно можно указать `LUDO_API_KEY` в {mcp_posix} или в переменных среды Windows).\n"
        "4. Сразу повторите запрос — плагин подхватит ключ автоматически."
    )


def _slugify(text: str, max_len: int = 36) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", text.strip().lower()).strip("_")
    return (slug[:max_len].rstrip("_")) or "ludo_asset"


def _norm_path(p: Path) -> str:
    return str(p.resolve()).replace("\\", "/")


def _resolve_local_input_path(val: str) -> Optional[Path]:
    s = val.strip()
    if s.startswith(("http://", "https://", "data:")):
        return None
    if s.startswith("file:///"):
        parsed = urllib.parse.unquote(s[8:])
        if os.name == "nt" and parsed.startswith("/"):
            parsed = parsed[1:]
        cand = Path(parsed)
    else:
        cand = Path(os.path.expanduser(s))
    if cand.is_file():
        return cand.resolve()
    raise LudoError(
        f"Локальный файл изображения не найден: '{val}'. "
        "Укажите существующий путь к файлу, URL (https://...) или data URI."
    )


def _detect_mime_from_bytes(data: bytes, fallback_ext: str = "") -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    ext = fallback_ext.lower().lstrip(".")
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
    }.get(ext, "image/png")


def _ext_from_mime(mime: str) -> str:
    return {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }.get(mime, ".png")


def _resolve_target_path(
    output_path: Optional[str],
    default_dir: str,
    default_stem: str,
    default_ext: str = ".png",
    index: Optional[int] = None,
    total: int = 1,
) -> Path:
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix_idx = f"_{index}" if (index is not None and total > 1) else ""

    if not output_path or not output_path.strip():
        base_dir = Path(os.path.expanduser(default_dir))
        return (base_dir / f"{default_stem}_{ts}{suffix_idx}{default_ext}").resolve()

    raw = output_path.strip()
    expanded = Path(os.path.expanduser(raw))

    is_dir_hint = raw.endswith(("/", "\\")) or (expanded.exists() and expanded.is_dir())
    if is_dir_hint:
        return (expanded / f"{default_stem}_{ts}{suffix_idx}{default_ext}").resolve()

    ext = expanded.suffix if expanded.suffix else default_ext
    stem = expanded.stem
    parent = expanded.parent
    if not str(parent) or str(parent) == ".":
        # Avoid dumping into system32 or plugin folder if CWD is non-project
        cwd = Path.cwd().resolve()
        plugin_resolved = PLUGIN_ROOT.resolve()
        sys_root = Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve()
        if cwd == plugin_resolved or sys_root in (cwd, *cwd.parents):
            parent = Path(os.path.expanduser(default_dir))
        else:
            parent = cwd

    return (parent / f"{stem}{suffix_idx}{ext}").resolve()


class LudoClient:
    def __init__(self, cfg: Dict[str, Any]) -> None:
        self.api_key: str = cfg.get("api_key") or ""
        self.base_url: str = (cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.default_output_dir: str = cfg.get("default_output_dir") or str(DEFAULT_FALLBACK_DIR)
        self.poll_timeout_sec: int = int(cfg.get("poll_timeout_sec") or 600)
        self.ssl_ctx = _ssl_context()

    def ensure_key(self) -> None:
        if not self.api_key:
            raise LudoError(_missing_key_message())

    def request_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        query: Optional[Dict[str, Any]] = None,
        timeout: int = 60,
    ) -> Tuple[int, Dict[str, str], Any]:
        self.ensure_key()
        url = f"{self.base_url}{path}"
        if query:
            clean_q = {k: v for k, v in query.items() if v is not None}
            if clean_q:
                url = f"{url}?{urllib.parse.urlencode(clean_q)}"

        body_bytes = None
        headers = {
            "Authorization": f"ApiKey {self.api_key}",
            "Accept": "application/json",
            "User-Agent": f"Antigravity-{SERVER_NAME}/{SERVER_VERSION}",
        }
        if payload is not None:
            clean_payload = {k: v for k, v in payload.items() if v is not None}
            body_bytes = json.dumps(clean_payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        retries = 2
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method.upper())
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=self.ssl_ctx) as resp:
                    status = resp.getcode()
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    raw = resp.read().decode("utf-8", errors="replace")
                    parsed = json.loads(raw) if raw.strip() else {}
                    return status, resp_headers, parsed
            except urllib.error.HTTPError as err:
                err_body = ""
                try:
                    err_body = err.read().decode("utf-8", errors="replace")
                except Exception:
                    pass

                if err.code == 429 and attempt < retries:
                    retry_after = float(err.headers.get("Retry-After") or 3.0)
                    time.sleep(min(max(retry_after, 1.0), 15.0))
                    continue

                detail = err_body
                try:
                    err_json = json.loads(err_body)
                    if isinstance(err_json, dict):
                        detail = (
                            err_json.get("message")
                            or err_json.get("error")
                            or json.dumps(err_json, ensure_ascii=False)
                        )
                except Exception:
                    pass

                if err.code in (401, 403):
                    raise LudoError(
                        f"Ошибка авторизации Ludo.ai (HTTP {err.code}): {detail}\n"
                        "Проверьте правильность API-ключа в ludo_config.json и наличие активного тарифа с API-доступом."
                    ) from err
                if err.code == 402:
                    raise LudoError(
                        f"Недостаточно кредитов на аккаунте Ludo.ai (HTTP 402): {detail}"
                    ) from err
                raise LudoError(
                    f"Ошибка Ludo.ai API ({method.upper()} {path} -> HTTP {err.code}): {detail}"
                ) from err
            except urllib.error.URLError as err:
                raise LudoError(f"Сетевая ошибка при обращении к Ludo.ai ({url}): {err}") from err

        raise LudoError(f"Превышен лимит повторов при запросе {method.upper()} {path}")

    def prepare_image_input(self, value: Optional[str]) -> Optional[str]:
        """Accepts a URL, data URI, or local image file path (uploads via /assets/uploads or base64 fallback)."""
        if value is None or not str(value).strip():
            return None
        local_path = _resolve_local_input_path(value)
        if local_path is None:
            return value.strip()

        data = local_path.read_bytes()
        max_bytes = 15 * 1024 * 1024
        if len(data) > max_bytes:
            raise LudoError(
                f"Файл {local_path.name} весит {len(data) / (1024 * 1024):.1f} МБ (лимит Ludo.ai API — 15 МБ)."
            )
        mime = _detect_mime_from_bytes(data, local_path.suffix)

        # Primary: official free single-PUT upload session (/assets/uploads)
        try:
            _, _, session = self.request_json(
                "POST",
                "/assets/uploads",
                payload={"mime_type": mime, "size": len(data)},
                timeout=30,
            )
            upload_url = session.get("upload_url")
            file_url = session.get("file_url")
            if upload_url and file_url:
                put_req = urllib.request.Request(
                    upload_url,
                    data=data,
                    headers={
                        "Content-Type": mime,
                        "Content-Length": str(len(data)),
                    },
                    method="PUT",
                )
                with urllib.request.urlopen(put_req, timeout=90, context=self.ssl_ctx) as put_resp:
                    if 200 <= put_resp.getcode() < 300:
                        return str(file_url)
        except Exception as exc:
            sys.stderr.write(f"[ludo-ai] Upload session fallback to inline data URI ({exc})\n")

        b64 = base64.b64encode(data).decode("ascii")
        return f"data:{mime};base64,{b64}"

    def submit_and_wait(
        self,
        path: str,
        payload: Dict[str, Any],
        use_async: bool = True,
    ) -> Tuple[Any, Dict[str, Any]]:
        """Submits a generation request and long-polls /assets/jobs/{id}?wait=30 until completion."""
        req_body = dict(payload)
        if use_async:
            req_body["async"] = True

        status, headers, body = self.request_json("POST", path, payload=req_body, timeout=90)

        # Synchronous response (e.g. /assets/image/pixel-art returns 200 directly)
        if status == 200 and not (
            isinstance(body, dict)
            and body.get("status") in ("queued", "running")
            and body.get("id")
        ):
            meta = {"job_id": headers.get("x-ludo-job-id"), "credits_charged": None}
            return body, meta

        job_id = None
        if isinstance(body, dict):
            job_id = body.get("id")
        if not job_id:
            job_id = headers.get("x-ludo-job-id")
        if not job_id:
            return body, {"job_id": None, "credits_charged": None}

        deadline = time.time() + self.poll_timeout_sec
        last_job: Dict[str, Any] = body if isinstance(body, dict) else {"id": job_id}

        while time.time() < deadline:
            t0 = time.time()
            _, _, job = self.request_json(
                "GET",
                f"/assets/jobs/{job_id}",
                query={"wait": 30},
                timeout=45,
            )
            if not isinstance(job, dict):
                raise LudoError(f"Некорректный ответ статуса задачи {job_id}: {job}")
            last_job = job
            st = job.get("status")
            if st == "succeeded":
                return job.get("result"), {
                    "job_id": job.get("id", job_id),
                    "task_type": job.get("task_type"),
                    "credits_charged": job.get("credits_charged"),
                }
            if st in ("failed", "canceled"):
                err_info = job.get("error") or {}
                msg = (
                    err_info.get("message")
                    if isinstance(err_info, dict)
                    else str(err_info)
                ) or f"Задача завершилась со статусом {st}"
                code = err_info.get("code") if isinstance(err_info, dict) else None
                raise LudoError(
                    f"Генерация Ludo.ai не удалась (job={job_id}, status={st}"
                    f"{f', code={code}' if code else ''}): {msg} "
                    "(удержанные кредиты возвращены на баланс)."
                )

            elapsed = time.time() - t0
            poll_ms = int(job.get("poll_after_ms") or 2000)
            wait_sec = max(1.0, min(poll_ms / 1000.0, 10.0))
            if elapsed < wait_sec:
                time.sleep(wait_sec - elapsed)

        raise LudoError(
            f"Превышено время ожидания ({self.poll_timeout_sec} сек) задачи Ludo.ai id={job_id} "
            f"(последний статус: {last_job.get('status')}). Проверить или отменить можно через ludo_job_action."
        )

    def download_asset(self, url: str, target_path: Path) -> Dict[str, Any]:
        """Downloads an asset URL, converts image format via Pillow when extension requests it, and writes to disk."""
        req = urllib.request.Request(
            url,
            headers={"User-Agent": f"Antigravity-{SERVER_NAME}/{SERVER_VERSION}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=120, context=self.ssl_ctx) as resp:
                raw_bytes = resp.read()
        except Exception as exc:
            raise LudoError(f"Не удалось скачать готовый файл по URL {url}: {exc}") from exc

        target_path.parent.mkdir(parents=True, exist_ok=True)
        actual_mime = _detect_mime_from_bytes(raw_bytes, target_path.suffix)
        desired_ext = target_path.suffix.lower()

        width: Optional[int] = None
        height: Optional[int] = None
        final_path = target_path
        out_bytes = raw_bytes

        # Inspect dimensions and convert format losslessly if user requested .png/.webp/.jpg
        if Image is not None and actual_mime.startswith("image/") and desired_ext in (".png", ".webp", ".jpg", ".jpeg"):
            try:
                with Image.open(io.BytesIO(raw_bytes)) as im:
                    width, height = im.size
                    actual_ext = _ext_from_mime(actual_mime)
                    norm_desired = ".jpg" if desired_ext == ".jpeg" else desired_ext
                    if norm_desired != actual_ext and actual_mime != "image/gif":
                        buf = io.BytesIO()
                        if norm_desired == ".png":
                            conv = im.convert("RGBA") if im.mode not in ("RGB", "RGBA", "L", "LA", "P") else im
                            conv.save(buf, format="PNG")
                        elif norm_desired == ".webp":
                            im.save(buf, format="WEBP", lossless=True)
                        elif norm_desired == ".jpg":
                            rgb = im.convert("RGB")
                            rgb.save(buf, format="JPEG", quality=95)
                        out_bytes = buf.getvalue()
            except Exception as exc:
                sys.stderr.write(f"[ludo-ai] Pillow inspection/conversion skipped: {exc}\n")
        elif actual_mime.startswith("image/") and not desired_ext:
            final_path = target_path.with_suffix(_ext_from_mime(actual_mime))

        final_path.write_bytes(out_bytes)
        info: Dict[str, Any] = {
            "path": _norm_path(final_path),
            "bytes": len(out_bytes),
            "source_url": url,
        }
        if width and height:
            info["width"] = width
            info["height"] = height
        return info


# ---------------------------------------------------------------------------
# Tool Implementations
# ---------------------------------------------------------------------------

def tool_check_account(_args: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_runtime_config()
    if not cfg["api_key"]:
        return {
            "configured": False,
            "config_file": _norm_path(CONFIG_PATH),
            "message": _missing_key_message(),
        }

    client = LudoClient(cfg)
    _, _, account = client.request_json("GET", "/assets/account", timeout=30)
    credits = account.get("credits") if isinstance(account, dict) else {}
    plan = account.get("plan") if isinstance(account, dict) else {}
    return {
        "configured": True,
        "key_source": cfg["key_source"],
        "config_file": _norm_path(CONFIG_PATH),
        "plan": plan,
        "credits": credits,
        "billing_url": account.get("billing_url") if isinstance(account, dict) else None,
    }


def tool_generate_image(args: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_runtime_config()
    client = LudoClient(cfg)

    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise LudoError("Параметр 'prompt' обязателен.")

    image_type = args.get("image_type") or "sprite"
    style_image = client.prepare_image_input(args.get("style_image"))
    n = int(args.get("n") or 1)
    save_normals = bool(args.get("save_normals", False))
    remove_bg = bool(args.get("remove_bg", False))

    if style_image:
        endpoint = "/assets/image/style"
        payload: Dict[str, Any] = {
            "style_image": style_image,
            "prompt": prompt,
            "image_type": image_type,
            "aspect_ratio": args.get("aspect_ratio"),
            "n": max(1, min(n, 4)),
            "augment_prompt": args.get("augment_prompt", True),
            "save_normals": save_normals,
        }
    else:
        endpoint = "/assets/image"
        payload = {
            "prompt": prompt,
            "image_type": image_type,
            "art_style": args.get("art_style"),
            "perspective": args.get("perspective"),
            "aspect_ratio": args.get("aspect_ratio"),
            "n": max(1, min(n, 8)),
            "augment_prompt": args.get("augment_prompt", True),
            "save_normals": save_normals,
        }

    result, job_meta = client.submit_and_wait(endpoint, payload)
    items = result if isinstance(result, list) else ([result] if isinstance(result, dict) else [])
    if not items:
        raise LudoError(f"Ludo.ai вернул пустой результат для {endpoint}: {result}")

    saved_files: List[Dict[str, Any]] = []
    extra_credits = 0.0
    stem = _slugify(f"{image_type}_{prompt}")

    for idx, item in enumerate(items, start=1):
        img_url = item.get("url")
        if not img_url:
            continue

        if remove_bg:
            bg_res, bg_meta = client.submit_and_wait(
                "/assets/image/remove-background",
                {
                    "image": img_url,
                    "crop": bool(args.get("crop", False)),
                    "creative_edit": True,
                },
            )
            if isinstance(bg_res, dict) and bg_res.get("url"):
                img_url = bg_res["url"]
            if bg_meta.get("credits_charged"):
                extra_credits += float(bg_meta["credits_charged"])

        target = _resolve_target_path(
            args.get("output_path"),
            client.default_output_dir,
            default_stem=stem,
            default_ext=".png",
            index=idx,
            total=len(items),
        )
        file_info = client.download_asset(img_url, target)
        if item.get("model"):
            file_info["model"] = item["model"]

        normal_url = item.get("normal_map_url")
        if normal_url:
            normal_target = target.with_name(f"{target.stem}_normal.webp")
            normal_info = client.download_asset(normal_url, normal_target)
            file_info["normal_map_path"] = normal_info["path"]

        saved_files.append(file_info)

    base_credits = float(job_meta.get("credits_charged") or 0.0)
    return {
        "status": "succeeded",
        "job_id": job_meta.get("job_id"),
        "credits_charged": base_credits + extra_credits if (job_meta.get("credits_charged") is not None or extra_credits) else None,
        "files": saved_files,
    }


def tool_edit_image(args: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_runtime_config()
    client = LudoClient(cfg)

    source = client.prepare_image_input(args.get("image"))
    if not source:
        raise LudoError("Параметр 'image' (путь к локальному файлу или URL) обязателен.")

    mask = client.prepare_image_input(args.get("mask"))
    ref_img = client.prepare_image_input(args.get("reference_image"))
    mask_mode = args.get("mask_mode")
    prompt = args.get("prompt")

    if not prompt and mask_mode != "erase":
        raise LudoError("Параметр 'prompt' обязателен (кроме режима mask_mode='erase').")

    payload: Dict[str, Any] = {
        "image": source,
        "prompt": prompt,
        "reference_image": ref_img,
        "mask": mask,
        "mask_mode": mask_mode,
        "image_type": args.get("image_type"),
        "n": max(1, min(int(args.get("n") or 1), 4)),
        "save_normals": bool(args.get("save_normals", False)),
    }

    result, job_meta = client.submit_and_wait("/assets/image/edit", payload)
    items = result if isinstance(result, list) else ([result] if isinstance(result, dict) else [])
    saved_files: List[Dict[str, Any]] = []
    stem = _slugify(f"edit_{prompt or 'erase'}")

    for idx, item in enumerate(items, start=1):
        img_url = item.get("url")
        if not img_url:
            continue
        target = _resolve_target_path(
            args.get("output_path"),
            client.default_output_dir,
            default_stem=stem,
            default_ext=".png",
            index=idx,
            total=len(items),
        )
        info = client.download_asset(img_url, target)
        if item.get("normal_map_url"):
            n_info = client.download_asset(item["normal_map_url"], target.with_name(f"{target.stem}_normal.webp"))
            info["normal_map_path"] = n_info["path"]
        saved_files.append(info)

    return {
        "status": "succeeded",
        "job_id": job_meta.get("job_id"),
        "credits_charged": job_meta.get("credits_charged"),
        "files": saved_files,
    }


def tool_remove_background(args: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_runtime_config()
    client = LudoClient(cfg)

    source = client.prepare_image_input(args.get("image"))
    if not source:
        raise LudoError("Параметр 'image' (путь к локальному файлу или URL) обязателен.")

    payload = {
        "image": source,
        "crop": bool(args.get("crop", False)),
        "creative_edit": bool(args.get("creative_edit", True)),
    }
    result, job_meta = client.submit_and_wait("/assets/image/remove-background", payload)
    if not isinstance(result, dict) or not result.get("url"):
        raise LudoError(f"Неожиданный ответ removeBackground: {result}")

    src_stem = Path(str(args.get("image"))).stem if not str(args.get("image")).startswith(("http", "data:")) else "nobg"
    target = _resolve_target_path(
        args.get("output_path"),
        client.default_output_dir,
        default_stem=f"{_slugify(src_stem)}_nobg",
        default_ext=".png",
    )
    info = client.download_asset(result["url"], target)
    return {
        "status": "succeeded",
        "job_id": job_meta.get("job_id"),
        "credits_charged": job_meta.get("credits_charged"),
        "file": info,
    }


def tool_convert_pixel_art(args: Dict[str, Any]) -> Dict[str, Any]:
    """Free (0 credits) pixel-art grid snapping and palette quantization, or image upscaling."""
    cfg = load_runtime_config()
    client = LudoClient(cfg)

    source = client.prepare_image_input(args.get("image"))
    if not source:
        raise LudoError("Параметр 'image' (путь к локальному файлу или URL) обязателен.")

    operation = args.get("operation") or "pixel_art"
    src_stem = Path(str(args.get("image"))).stem if not str(args.get("image")).startswith(("http", "data:")) else "image"

    if operation == "upscale":
        result, job_meta = client.submit_and_wait("/assets/image/upscale", {"image": source})
        if not isinstance(result, dict) or not result.get("url"):
            raise LudoError(f"Неожиданный ответ upscaleImage: {result}")
        target = _resolve_target_path(
            args.get("output_path"),
            client.default_output_dir,
            default_stem=f"{_slugify(src_stem)}_upscaled",
            default_ext=".png",
        )
        info = client.download_asset(result["url"], target)
        return {
            "status": "succeeded",
            "operation": "upscale",
            "job_id": job_meta.get("job_id"),
            "credits_charged": job_meta.get("credits_charged"),
            "file": info,
        }

    payload: Dict[str, Any] = {
        "image": source,
        "pixel_size": args.get("pixel_size"),
        "palette_size": args.get("palette_size"),
    }
    result, _ = client.submit_and_wait("/assets/image/pixel-art", payload, use_async=False)
    if not isinstance(result, dict) or not result.get("url"):
        raise LudoError(f"Неожиданный ответ convertToPixelArt: {result}")

    target = _resolve_target_path(
        args.get("output_path"),
        client.default_output_dir,
        default_stem=f"{_slugify(src_stem)}_pixel",
        default_ext=".png",
    )
    info = client.download_asset(result["url"], target)
    return {
        "status": "succeeded",
        "operation": "pixel_art",
        "credits_charged": 0,
        "pixel_size": result.get("pixel_size"),
        "columns": result.get("columns"),
        "rows": result.get("rows"),
        "file": info,
    }


def tool_generate_spritesheet(args: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_runtime_config()
    client = LudoClient(cfg)

    motion_prompt = str(args.get("motion_prompt") or "").strip()
    if not motion_prompt:
        raise LudoError("Параметр 'motion_prompt' (описание движения/анимации) обязателен.")

    initial_image_arg = args.get("initial_image")
    character_prompt = str(args.get("character_prompt") or "").strip()
    if not initial_image_arg and not character_prompt:
        raise LudoError(
            "Укажите либо 'initial_image' (путь/URL готового спрайта персонажа), "
            "либо 'character_prompt' (текстовое описание персонажа для двухшаговой генерации Text-to-Spritesheet)."
        )

    stem = _slugify(f"sprite_{character_prompt or motion_prompt}")
    sheet_target = _resolve_target_path(
        args.get("output_path"),
        client.default_output_dir,
        default_stem=f"{stem}_sheet",
        default_ext=".png",
    )

    total_credits = 0.0
    credits_known = False
    base_sprite_info: Optional[Dict[str, Any]] = None

    if initial_image_arg:
        initial_image = client.prepare_image_input(str(initial_image_arg))
    else:
        # Step 1: Generate base character sprite first
        img_payload = {
            "image_type": args.get("image_type") or "sprite",
            "prompt": character_prompt,
            "art_style": args.get("art_style"),
            "perspective": args.get("perspective"),
            "n": 1,
            "augment_prompt": True,
        }
        img_res, img_meta = client.submit_and_wait("/assets/image", img_payload)
        img_items = img_res if isinstance(img_res, list) else ([img_res] if isinstance(img_res, dict) else [])
        if not img_items or not img_items[0].get("url"):
            raise LudoError(f"Не удалось сгенерировать базовый спрайт персонажа: {img_res}")
        initial_image = img_items[0]["url"]
        if img_meta.get("credits_charged") is not None:
            total_credits += float(img_meta["credits_charged"])
            credits_known = True

        base_target = sheet_target.with_name(f"{sheet_target.stem}_base.png")
        base_sprite_info = client.download_asset(initial_image, base_target)

    final_image = client.prepare_image_input(args.get("final_image"))
    download_frames = bool(args.get("download_frames", False))
    want_gif = bool(args.get("gif", False))
    save_normals = bool(args.get("save_normals", False))

    anim_payload: Dict[str, Any] = {
        "initial_image": initial_image,
        "final_image": final_image,
        "motion_prompt": motion_prompt,
        "model": args.get("model") or "hydra",
        "duration": args.get("duration"),
        "frames": args.get("frames"),
        "frame_size": args.get("frame_size"),
        "loop": args.get("loop", True),
        "crop": args.get("crop", True),
        "image_type": args.get("image_type") or "sprite",
        "margin_ratio_mode": args.get("margin_ratio_mode"),
        "margin_ratio_horizontal": args.get("margin_ratio_horizontal"),
        "margin_ratio_vertical": args.get("margin_ratio_vertical"),
        "use_pixel_grid": args.get("use_pixel_grid"),
        "snap_colors": args.get("snap_colors"),
        "gif": want_gif,
        "individual_frames": download_frames,
        "save_normals": save_normals,
        "augment_prompt": args.get("augment_prompt", True),
    }

    result, anim_meta = client.submit_and_wait("/assets/sprite/animate", anim_payload)
    if not isinstance(result, dict) or not result.get("spritesheet_url"):
        raise LudoError(f"Неожиданный ответ animateSprite: {result}")

    if anim_meta.get("credits_charged") is not None:
        total_credits += float(anim_meta["credits_charged"])
        credits_known = True

    sheet_info = client.download_asset(result["spritesheet_url"], sheet_target)

    # Save engine-ready JSON metadata next to the spritesheet
    metadata = {
        "spritesheet_file": sheet_target.name,
        "spritesheet_url": result.get("spritesheet_url"),
        "motion_prompt": motion_prompt,
        "model": anim_payload["model"],
        "num_frames": result.get("num_frames"),
        "num_cols": result.get("num_cols"),
        "num_rows": result.get("num_rows"),
        "frame_width": result.get("frame_width"),
        "frame_height": result.get("frame_height"),
        "pixel_block": result.get("pixel_block"),
        "duration": result.get("duration"),
        "loop": result.get("loop"),
        "loop_detected": result.get("loop_detected"),
        "loop_score": result.get("loop_score"),
        "bad_loop": result.get("bad_loop"),
        "out_of_frame": result.get("out_of_frame"),
        "out_of_frame_edges": result.get("out_of_frame_edges"),
    }
    meta_path = sheet_target.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    extras: Dict[str, Any] = {
        "metadata_json_path": _norm_path(meta_path),
    }
    if base_sprite_info:
        extras["base_sprite_path"] = base_sprite_info["path"]

    if want_gif and result.get("gif_url"):
        gif_info = client.download_asset(result["gif_url"], sheet_target.with_suffix(".gif"))
        extras["gif_path"] = gif_info["path"]

    if save_normals and result.get("normal_map_url"):
        norm_info = client.download_asset(
            result["normal_map_url"],
            sheet_target.with_name(f"{sheet_target.stem}_normal.webp"),
        )
        extras["normal_map_path"] = norm_info["path"]

    if download_frames and isinstance(result.get("individual_frame_urls"), list):
        frames_dir = sheet_target.parent / f"{sheet_target.stem}_frames"
        frame_paths: List[str] = []
        for idx, furl in enumerate(result["individual_frame_urls"]):
            finfo = client.download_asset(furl, frames_dir / f"frame_{idx:03d}.png")
            frame_paths.append(finfo["path"])
        extras["individual_frame_paths"] = frame_paths

    warnings: List[str] = []
    if result.get("bad_loop"):
        warnings.append(
            "Ludo отметил bad_loop=true (шов цикла заметен). Можно починить через "
            "ludo_sprite_variation(action='edit_spritesheet', edit_mode='fix_loop', spritesheet_url=...)."
        )
    if result.get("out_of_frame"):
        edges = result.get("out_of_frame_edges") or []
        warnings.append(
            f"Спрайт частично касается краев кадра ({edges}). Можно расширить через "
            "ludo_sprite_variation(action='edit_spritesheet', edit_mode='outpaint', spritesheet_url=...) "
            "или задать больший margin_ratio."
        )

    return {
        "status": "succeeded",
        "job_id": anim_meta.get("job_id"),
        "credits_charged": total_credits if credits_known else None,
        "spritesheet": sheet_info,
        "grid": {
            "num_frames": result.get("num_frames"),
            "num_cols": result.get("num_cols"),
            "num_rows": result.get("num_rows"),
            "frame_width": result.get("frame_width"),
            "frame_height": result.get("frame_height"),
            "pixel_block": result.get("pixel_block"),
            "loop_score": result.get("loop_score"),
        },
        "spritesheet_url_for_edits": result.get("spritesheet_url"),
        **extras,
        "warnings": warnings,
    }


def tool_sprite_variation(args: Dict[str, Any]) -> Dict[str, Any]:
    """Rotate sprite (8 directions), change pose, or edit/fix an existing spritesheet."""
    cfg = load_runtime_config()
    client = LudoClient(cfg)

    action = args.get("action") or "rotate"
    if action == "rotate":
        img = client.prepare_image_input(args.get("image"))
        if not img:
            raise LudoError("Для action='rotate' укажите 'image' (локальный файл или URL спрайта).")
        rot = args.get("camera_rotation")
        if rot is None:
            raise LudoError("Для action='rotate' укажите 'camera_rotation' (0, 45, 90, 135, 180, -135, -90, -45).")
        payload = {
            "image": img,
            "camera_rotation": int(rot),
            "camera_elevation": args.get("camera_elevation"),
            "n": max(1, min(int(args.get("n") or 1), 4)),
            "save_normals": bool(args.get("save_normals", False)),
        }
        result, meta = client.submit_and_wait("/assets/sprite/rotate", payload)
        items = result if isinstance(result, list) else ([result] if isinstance(result, dict) else [])
        saved = []
        for idx, item in enumerate(items, start=1):
            if not item.get("url"):
                continue
            t = _resolve_target_path(
                args.get("output_path"),
                client.default_output_dir,
                default_stem=f"sprite_rot_{rot}",
                default_ext=".png",
                index=idx,
                total=len(items),
            )
            saved.append(client.download_asset(item["url"], t))
        return {
            "status": "succeeded",
            "action": "rotate",
            "job_id": meta.get("job_id"),
            "credits_charged": meta.get("credits_charged"),
            "files": saved,
        }

    if action == "pose":
        img = client.prepare_image_input(args.get("image"))
        pose = args.get("pose")
        if not img or not pose:
            raise LudoError("Для action='pose' обязательны параметры 'image' и 'pose'.")
        payload = {
            "image": img,
            "pose": pose,
            "description": args.get("description"),
            "n": max(1, min(int(args.get("n") or 1), 4)),
            "save_normals": bool(args.get("save_normals", False)),
        }
        result, meta = client.submit_and_wait("/assets/sprite/pose", payload)
        items = result if isinstance(result, list) else ([result] if isinstance(result, dict) else [])
        saved = []
        for idx, item in enumerate(items, start=1):
            if not item.get("url"):
                continue
            t = _resolve_target_path(
                args.get("output_path"),
                client.default_output_dir,
                default_stem=_slugify(f"sprite_pose_{pose}"),
                default_ext=".png",
                index=idx,
                total=len(items),
            )
            finfo = client.download_asset(item["url"], t)
            if item.get("motion_prompt"):
                finfo["suggested_motion_prompt"] = item["motion_prompt"]
            saved.append(finfo)
        return {
            "status": "succeeded",
            "action": "pose",
            "job_id": meta.get("job_id"),
            "credits_charged": meta.get("credits_charged"),
            "files": saved,
        }

    if action == "edit_spritesheet":
        sheet_url = str(args.get("spritesheet_url") or "").strip()
        if not sheet_url:
            raise LudoError(
                "Для action='edit_spritesheet' укажите 'spritesheet_url' (URL спрайтшита Ludo за последние 7 дней, "
                "возвращенный в поле spritesheet_url_for_edits)."
            )
        edit_mode = args.get("edit_mode") or "fix_loop"
        payload = {
            "spritesheet_url": sheet_url,
            "edit_mode": edit_mode,
            "prompt": args.get("prompt"),
            "model": args.get("model") or "hydra",
            "frames": args.get("frames"),
            "frame_size": args.get("frame_size"),
            "loop": args.get("loop", True),
            "gif": bool(args.get("gif", False)),
        }
        result, meta = client.submit_and_wait("/assets/sprite/edit", payload)
        if not isinstance(result, dict) or not result.get("spritesheet_url"):
            raise LudoError(f"Неожиданный ответ editSpritesheet: {result}")
        t = _resolve_target_path(
            args.get("output_path"),
            client.default_output_dir,
            default_stem=f"spritesheet_{edit_mode}",
            default_ext=".png",
        )
        info = client.download_asset(result["spritesheet_url"], t)
        return {
            "status": "succeeded",
            "action": "edit_spritesheet",
            "edit_mode": edit_mode,
            "job_id": meta.get("job_id"),
            "credits_charged": meta.get("credits_charged"),
            "spritesheet": info,
            "spritesheet_url_for_edits": result.get("spritesheet_url"),
            "loop_score": result.get("loop_score"),
            "bad_loop": result.get("bad_loop"),
        }

    raise LudoError(f"Неизвестный action='{action}'. Доступны: 'rotate', 'pose', 'edit_spritesheet'.")


def tool_generate_tileset(args: Dict[str, Any]) -> Dict[str, Any]:
    """Generates a seamless base tile, a full 16-tile 4x4 autotile atlas (+ JSON mapping), or edits an existing tileset."""
    cfg = load_runtime_config()
    client = LudoClient(cfg)

    mode = args.get("mode") or "tileset"
    grid = args.get("grid") or "square"
    ref_img = client.prepare_image_input(args.get("reference_image"))

    if mode == "single_tile":
        prompt = str(args.get("tile_a_prompt") or args.get("prompt") or "").strip()
        if not prompt:
            raise LudoError("Для mode='single_tile' укажите описание тайла в 'tile_a_prompt' (или 'prompt').")
        payload = {
            "grid": grid,
            "prompt": prompt,
            "image_type": args.get("tile_image_type") or "texture",
            "art_style": args.get("art_style"),
            "reference_image": ref_img,
            "n": max(1, min(int(args.get("n") or 1), 4)),
        }
        result, meta = client.submit_and_wait("/assets/tile", payload)
        items = result if isinstance(result, list) else ([result] if isinstance(result, dict) else [])
        saved = []
        for idx, item in enumerate(items, start=1):
            if not item.get("url"):
                continue
            t = _resolve_target_path(
                args.get("output_path"),
                client.default_output_dir,
                default_stem=_slugify(f"tile_{prompt}"),
                default_ext=".png",
                index=idx,
                total=len(items),
            )
            finfo = client.download_asset(item["url"], t)
            finfo["ludo_tile_url"] = item["url"]
            saved.append(finfo)
        return {
            "status": "succeeded",
            "mode": "single_tile",
            "grid": grid,
            "job_id": meta.get("job_id"),
            "credits_charged": meta.get("credits_charged"),
            "tiles": saved,
        }

    if mode == "edit_tileset":
        atlas_url = str(args.get("atlas_url") or "").strip()
        prompt = str(args.get("prompt") or args.get("tile_a_prompt") or "").strip()
        if not atlas_url or not prompt:
            raise LudoError("Для mode='edit_tileset' обязательны 'atlas_url' и 'prompt'.")
        result, meta = client.submit_and_wait(
            "/assets/tileset/edit",
            {
                "atlas_url": atlas_url,
                "prompt": prompt,
                "save_normals": bool(args.get("save_normals", False)),
            },
        )
        return _finalize_tileset_download(client, result, meta, args, stem_label=f"tileset_edit_{prompt}")

    # Default mode == "tileset": 16-tile 4x4 autotile atlas (with automatic base tile generation if prompts are supplied)
    kind = args.get("kind") or "terrain"
    total_credits = 0.0
    credits_known = False

    tile_a = client.prepare_image_input(args.get("tile_a"))
    tile_b = client.prepare_image_input(args.get("tile_b"))
    tile_a_prompt = str(args.get("tile_a_prompt") or args.get("prompt") or "").strip()
    tile_b_prompt = str(args.get("tile_b_prompt") or "").strip()

    atlas_target = _resolve_target_path(
        args.get("output_path"),
        client.default_output_dir,
        default_stem=_slugify(f"tileset_{tile_a_prompt or tile_b_prompt or kind}"),
        default_ext=".png",
    )

    generated_base_tiles: Dict[str, str] = {}

    if not tile_a and tile_a_prompt:
        res_a, meta_a = client.submit_and_wait(
            "/assets/tile",
            {
                "grid": grid,
                "prompt": tile_a_prompt,
                "image_type": "texture",
                "art_style": args.get("art_style"),
                "reference_image": ref_img,
                "n": 1,
            },
        )
        items_a = res_a if isinstance(res_a, list) else ([res_a] if isinstance(res_a, dict) else [])
        if not items_a or not items_a[0].get("url"):
            raise LudoError(f"Не удалось сгенерировать базовый тайл A: {res_a}")
        tile_a = items_a[0]["url"]
        if meta_a.get("credits_charged") is not None:
            total_credits += float(meta_a["credits_charged"])
            credits_known = True
        saved_a = client.download_asset(tile_a, atlas_target.with_name(f"{atlas_target.stem}_tile_a.png"))
        generated_base_tiles["tile_a_path"] = saved_a["path"]

    if not tile_b and tile_b_prompt:
        b_type = (
            args.get("tile_image_type")
            or ("sprite-tiling-horizontal" if kind == "lines" else "texture")
        )
        res_b, meta_b = client.submit_and_wait(
            "/assets/tile",
            {
                "grid": grid,
                "prompt": tile_b_prompt,
                "image_type": b_type,
                "art_style": args.get("art_style"),
                "reference_image": ref_img,
                "n": 1,
            },
        )
        items_b = res_b if isinstance(res_b, list) else ([res_b] if isinstance(res_b, dict) else [])
        if not items_b or not items_b[0].get("url"):
            raise LudoError(f"Не удалось сгенерировать базовый тайл B: {res_b}")
        tile_b = items_b[0]["url"]
        if meta_b.get("credits_charged") is not None:
            total_credits += float(meta_b["credits_charged"])
            credits_known = True
        saved_b = client.download_asset(tile_b, atlas_target.with_name(f"{atlas_target.stem}_tile_b.png"))
        generated_base_tiles["tile_b_path"] = saved_b["path"]

    if kind == "terrain" and not tile_a:
        raise LudoError(
            "Для тайлсета местности (kind='terrain') укажите 'tile_a' (файл/URL) или 'tile_a_prompt' "
            "(описание основной поверхности, например 'green meadow grass')."
        )
    if kind == "lines" and not tile_b:
        raise LudoError(
            "Для линейного тайлсета дорог/рек/стен (kind='lines') укажите 'tile_b' или 'tile_b_prompt' "
            "(описание самой линии, например 'dirt road' или 'wooden fence')."
        )

    ts_payload: Dict[str, Any] = {
        "grid": grid,
        "kind": kind,
        "tile_a": tile_a,
        "tile_b": tile_b,
        "transition": args.get("transition"),
        "shape": args.get("shape"),
        "irregularity": args.get("irregularity"),
        "transition_width": args.get("transition_width"),
        "line_width": args.get("line_width"),
        "save_normals": bool(args.get("save_normals", False)),
        "seed": args.get("seed"),
    }

    result, ts_meta = client.submit_and_wait("/assets/tileset", ts_payload)
    if ts_meta.get("credits_charged") is not None:
        total_credits += float(ts_meta["credits_charged"])
        credits_known = True

    out = _finalize_tileset_download(
        client,
        result,
        ts_meta,
        args,
        explicit_target=atlas_target,
        override_credits=total_credits if credits_known else None,
    )
    out.update(generated_base_tiles)
    return out


def _finalize_tileset_download(
    client: LudoClient,
    result: Any,
    meta: Dict[str, Any],
    args: Dict[str, Any],
    stem_label: str = "tileset",
    explicit_target: Optional[Path] = None,
    override_credits: Optional[float] = None,
) -> Dict[str, Any]:
    if not isinstance(result, dict) or not result.get("atlas_url"):
        raise LudoError(f"Неожиданный ответ Tileset API: {result}")

    atlas_target = explicit_target or _resolve_target_path(
        args.get("output_path"),
        client.default_output_dir,
        default_stem=_slugify(stem_label),
        default_ext=".png",
    )

    atlas_info = client.download_asset(result["atlas_url"], atlas_target)

    ts_json_path = atlas_target.with_suffix(".tileset.json")
    ts_metadata = {
        "atlas_file": atlas_target.name,
        "atlas_url": result.get("atlas_url"),
        "grid": result.get("grid"),
        "kind": result.get("kind"),
        "tile_width": result.get("tile_width"),
        "tile_height": result.get("tile_height"),
        "transparent": result.get("transparent"),
        "tiles": result.get("tiles"),
    }
    ts_json_path.write_text(json.dumps(ts_metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    resp: Dict[str, Any] = {
        "status": "succeeded",
        "mode": args.get("mode") or "tileset",
        "job_id": meta.get("job_id"),
        "credits_charged": override_credits if override_credits is not None else meta.get("credits_charged"),
        "atlas": atlas_info,
        "tileset_metadata_json": _norm_path(ts_json_path),
        "atlas_url_for_edits": result.get("atlas_url"),
        "tile_width": result.get("tile_width"),
        "tile_height": result.get("tile_height"),
        "grid": result.get("grid"),
        "kind": result.get("kind"),
    }

    if result.get("preview_url"):
        prev_info = client.download_asset(
            result["preview_url"],
            atlas_target.with_name(f"{atlas_target.stem}_preview.png"),
        )
        resp["preview_path"] = prev_info["path"]

    if result.get("normal_map_url"):
        norm_info = client.download_asset(
            result["normal_map_url"],
            atlas_target.with_name(f"{atlas_target.stem}_normal.webp"),
        )
        resp["normal_map_path"] = norm_info["path"]

    return resp


# ---------------------------------------------------------------------------
# MCP Tool Definitions (JSON Schema)
# ---------------------------------------------------------------------------

TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "name": "ludo_check_account",
        "description": (
            "Check Ludo.ai API key configuration, subscription plan, and available API credit balance. "
            "Call this to verify setup or check remaining credits before large batch generations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "ludo_generate_image",
        "description": (
            "Generate 2D game art, character sprites, icons, UI assets, backgrounds, parallax layers, "
            "portraits, card art, logos, or textures via Ludo.ai API and download ready-to-use files to disk. "
            "Supports style-matching from a reference image via style_image."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Detailed text description of the game image/asset to generate.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Local file path (e.g. 'C:/project/assets/sword.png') or folder to save the generated image(s).",
                },
                "image_type": {
                    "type": "string",
                    "enum": IMAGE_TYPES,
                    "default": "sprite",
                    "description": "Asset category (e.g. 'sprite', 'icon', 'item-icon', 'ui_asset', 'fixed_background', 'side_scrolling_background', 'parallax_layer', 'texture', 'portrait', 'card-art').",
                },
                "art_style": {
                    "type": "string",
                    "enum": ART_STYLES,
                    "description": "Visual art style (e.g. '16-Bit Pixel', '8-Bit Pixel', '32-Bit Pixel', 'Cel-Shaded', 'Hand-Painted', 'Stylized 3D', 'Anime', 'Flat Design'). Ignored when style_image is set.",
                },
                "perspective": {
                    "type": "string",
                    "enum": PERSPECTIVES,
                    "description": "Camera angle ('Side-Scroll', 'Top-Down', 'Isometric', 'High Angle', '2.5D', etc.).",
                },
                "aspect_ratio": {
                    "type": "string",
                    "enum": ASPECT_RATIOS,
                    "description": "Output aspect ratio ('default', 'ar_1_1', 'ar_16_9', 'ar_9_16', 'ar_4_3', 'ar_3_4').",
                },
                "style_image": {
                    "type": "string",
                    "description": "Optional local file path or URL of a reference image whose visual style should be matched.",
                },
                "n": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                    "maximum": 8,
                    "description": "Number of variations to generate (1-8; 1-4 when style_image is used).",
                },
                "remove_bg": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, runs an additional background-removal pass on each generated image.",
                },
                "crop": {
                    "type": "boolean",
                    "default": False,
                    "description": "When remove_bg is true, whether to crop transparent margins tightly to the subject.",
                },
                "save_normals": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also generate and save an OpenGL normal map (.webp) for 2.5D lighting.",
                },
            },
            "required": ["prompt", "output_path"],
        },
    },
    {
        "name": "ludo_edit_image",
        "description": (
            "Modify an existing local image or URL using text instructions via Ludo.ai (e.g. recolor, add details, "
            "inpaint a masked region, or match a reference_image) and save the result locally."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "image": {
                    "type": "string",
                    "description": "Local file path or URL of the source image to edit.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Description of changes to apply (required unless mask_mode is 'erase').",
                },
                "output_path": {
                    "type": "string",
                    "description": "Local file path or directory to save the edited image(s).",
                },
                "reference_image": {
                    "type": "string",
                    "description": "Optional local path or URL of a style/content reference image.",
                },
                "mask": {
                    "type": "string",
                    "description": "Optional local path or URL of a same-size PNG mask (white = edit, black = keep).",
                },
                "mask_mode": {
                    "type": "string",
                    "enum": ["replace", "erase"],
                    "description": "'replace' (default) redraws white mask region from prompt; 'erase' removes it.",
                },
                "image_type": {
                    "type": "string",
                    "enum": IMAGE_TYPES,
                    "description": "Asset type hint when editing an uploaded local image (e.g. 'sprite', 'icon').",
                },
                "n": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                    "maximum": 4,
                },
                "save_normals": {
                    "type": "boolean",
                    "default": False,
                },
            },
            "required": ["image", "output_path"],
        },
    },
    {
        "name": "ludo_remove_background",
        "description": (
            "Isolate a subject on a clean transparent background from any local image file or URL via Ludo.ai "
            "and save the resulting transparent PNG to disk."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "image": {
                    "type": "string",
                    "description": "Local file path or URL of the image to remove the background from.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Local file path (e.g. 'C:/project/assets/hero_clean.png') to save the transparent PNG.",
                },
                "crop": {
                    "type": "boolean",
                    "default": False,
                    "description": "Trim transparent borders tightly around the subject.",
                },
                "creative_edit": {
                    "type": "boolean",
                    "default": True,
                    "description": "Higher-quality edge isolation (set false if strict pixel-identical interior is required).",
                },
            },
            "required": ["image", "output_path"],
        },
    },
    {
        "name": "ludo_convert_pixel_art",
        "description": (
            "Snap any image or AI-generated art onto a clean true pixel-art grid with optional palette quantization "
            "(FREE — costs 0 credits!), OR upscale an image ('operation': 'upscale')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "image": {
                    "type": "string",
                    "description": "Local file path or URL of the image to process.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Local file path to save the processed PNG.",
                },
                "operation": {
                    "type": "string",
                    "enum": ["pixel_art", "upscale"],
                    "default": "pixel_art",
                    "description": "'pixel_art' (free, 0 credits) snaps pixels & palette; 'upscale' upscales resolution (consumes credits).",
                },
                "pixel_size": {
                    "type": "number",
                    "description": "Size of one pixel-art block in input pixels (>= 2). Omit to auto-detect existing pixel grid.",
                },
                "palette_size": {
                    "type": "integer",
                    "minimum": 2,
                    "maximum": 256,
                    "description": "Optional max number of colors (2-256) for pixel_art quantization.",
                },
            },
            "required": ["image", "output_path"],
        },
    },
    {
        "name": "ludo_generate_spritesheet",
        "description": (
            "Generate an engine-ready animated transparent PNG spritesheet (+ .meta.json frame grid metadata and optional GIF/frames) "
            "via Ludo.ai. Supports BOTH Image-to-Spritesheet (pass 'initial_image') AND single-call Text-to-Spritesheet "
            "(pass 'character_prompt' without 'initial_image' to generate the base character sprite first, then animate it)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "motion_prompt": {
                    "type": "string",
                    "description": "Clear description of the animation action (e.g. 'running cycle', 'idle breathing', 'overhead sword slash').",
                },
                "output_path": {
                    "type": "string",
                    "description": "Local path for the output spritesheet PNG (e.g. 'C:/project/assets/knight_run.png'). Also writes <stem>.meta.json.",
                },
                "initial_image": {
                    "type": "string",
                    "description": "Local file path or URL of an existing static character sprite to animate.",
                },
                "character_prompt": {
                    "type": "string",
                    "description": "Text description of the character to create first when 'initial_image' is not provided (Text-to-Spritesheet).",
                },
                "final_image": {
                    "type": "string",
                    "description": "Optional local path or URL of an ending keyframe image to interpolate towards.",
                },
                "model": {
                    "type": "string",
                    "enum": SPRITE_MODELS,
                    "default": "hydra",
                    "description": "'hydra' (best motion/prompt adherence), 'ignis-pixel' (best for low-res pixel art), 'griffin-hd' (high-res), 'ignis' (economical).",
                },
                "art_style": {
                    "type": "string",
                    "enum": ART_STYLES,
                    "description": "Art style when generating a base character from 'character_prompt' (e.g. '16-Bit Pixel', 'Cel-Shaded').",
                },
                "perspective": {
                    "type": "string",
                    "enum": PERSPECTIVES,
                    "description": "Camera perspective when generating a base character from 'character_prompt' (e.g. 'Side-Scroll', 'Top-Down', 'Isometric').",
                },
                "frames": {
                    "type": "integer",
                    "enum": [4, 9, 16, 25, 36, 49, 64],
                    "default": 16,
                    "description": "Max frames in the spritesheet (allow ~1s duration per 16 frames).",
                },
                "frame_size": {
                    "type": "integer",
                    "enum": [0, 32, 64, 96, 128, 192, 256, 384, -1, -9],
                    "default": 0,
                    "description": "Target sprite draw size in pixels (0 = max resolution; -1 = true pixel-art logical size).",
                },
                "duration": {
                    "type": "number",
                    "default": 3,
                    "description": "Animation clip duration in seconds (hydra: 3-5; ignis/ignis-pixel: 1-5; griffin-hd: 5).",
                },
                "loop": {
                    "type": "boolean",
                    "default": True,
                    "description": "True for seamless looping animations (walk/idle/run), false for one-shot (attack/death).",
                },
                "crop": {
                    "type": "boolean",
                    "default": True,
                    "description": "Crop frame padding tightly. Set false if you need identical frame boxes across separate animations.",
                },
                "gif": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also download an animated preview .gif next to the spritesheet.",
                },
                "download_frames": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also extract and download individual frame PNGs into <stem>_frames/.",
                },
                "use_pixel_grid": {
                    "type": "boolean",
                    "description": "Pack frames aligned to detected pixel-art grid (defaults to true on Ludo).",
                },
                "snap_colors": {
                    "type": "string",
                    "enum": ["strict", "adaptive", "off"],
                    "description": "Pixel-art color palette snapping ('adaptive' or 'strict').",
                },
                "margin_ratio_mode": {
                    "type": "string",
                    "enum": ["auto", "manual", "none"],
                },
                "margin_ratio_horizontal": {
                    "type": "number",
                    "description": "Horizontal margin ratio (0.0-1.0) when wide motions like sword slashes need extra room.",
                },
                "margin_ratio_vertical": {
                    "type": "number",
                    "description": "Vertical margin ratio (0.0-1.0) for tall motions like jumps.",
                },
                "save_normals": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also generate and save a matching normal-map spritesheet (.webp).",
                },
            },
            "required": ["motion_prompt", "output_path"],
        },
    },
    {
        "name": "ludo_sprite_variation",
        "description": (
            "Rotate an existing character sprite to any of 8 compass angles ('rotate'), re-pose a character sprite ('pose'), "
            "or repair/refine an existing Ludo spritesheet ('edit_spritesheet' with 'fix_loop', 'outpaint', 'improve', or 'prompt')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["rotate", "pose", "edit_spritesheet"],
                    "description": "Operation to run.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Local file path to save the output PNG.",
                },
                "image": {
                    "type": "string",
                    "description": "Source sprite image (local file path or URL) for 'rotate' or 'pose'.",
                },
                "camera_rotation": {
                    "type": "integer",
                    "enum": [0, 45, 90, 135, 180, -135, -90, -45],
                    "description": "For 'rotate': 0=front, 45=front-right, 90=right, 135=back-right, 180=back, -135=back-left, -90=left, -45=front-left.",
                },
                "camera_elevation": {
                    "type": "integer",
                    "enum": [0, 30, 60],
                    "description": "Optional elevation tilt in degrees for 'rotate' (0=eye-level, 30=elevated, 60=high-angle).",
                },
                "pose": {
                    "type": "string",
                    "enum": SPRITE_POSES,
                    "description": "Target pose name for 'pose' (use 'Other' + 'description' for custom poses).",
                },
                "description": {
                    "type": "string",
                    "description": "Extra pose details when action='pose'.",
                },
                "spritesheet_url": {
                    "type": "string",
                    "description": "For 'edit_spritesheet': Ludo spritesheet URL from a recent generation (spritesheet_url_for_edits).",
                },
                "edit_mode": {
                    "type": "string",
                    "enum": ["fix_loop", "outpaint", "improve", "prompt"],
                    "description": "For 'edit_spritesheet': 'fix_loop' repairs loop seam, 'outpaint' fixes clipped edges, 'improve' refines detail, 'prompt' applies text edit.",
                },
                "prompt": {
                    "type": "string",
                    "description": "Short edit instruction (<50 words) when edit_mode is 'prompt' or 'outpaint'.",
                },
                "n": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                    "maximum": 4,
                },
            },
            "required": ["action", "output_path"],
        },
    },
    {
        "name": "ludo_generate_tileset",
        "description": (
            "Generate a complete 16-tile (4x4) autotile atlas (+ .tileset.json corner/side rules for Godot/Unity/Tiled) "
            "or a single seamless repeating base tile for top-down ('square') or isometric ('diamond', 'diamond-true') maps."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["tileset", "single_tile", "edit_tileset"],
                    "default": "tileset",
                    "description": "'tileset' builds a 16-tile 4x4 autotile atlas; 'single_tile' builds one seamless tile; 'edit_tileset' edits an existing atlas_url.",
                },
                "output_path": {
                    "type": "string",
                    "description": "Local file path to save the output PNG (e.g. 'C:/project/assets/grass_sand_tileset.png').",
                },
                "grid": {
                    "type": "string",
                    "enum": ["square", "diamond", "diamond-true"],
                    "default": "square",
                    "description": "'square' (top-down), 'diamond' (2:1 isometric), or 'diamond-true' (true isometric).",
                },
                "kind": {
                    "type": "string",
                    "enum": ["terrain", "lines"],
                    "default": "terrain",
                    "description": "'terrain' blends surface A into surface B (or transparency if B is omitted); 'lines' builds roads/rivers/walls/fences (tile_b) over ground (tile_a).",
                },
                "tile_a_prompt": {
                    "type": "string",
                    "description": "Text prompt to auto-generate seamless Terrain A (e.g. 'lush green grass'), or the tile description in 'single_tile' mode.",
                },
                "tile_b_prompt": {
                    "type": "string",
                    "description": "Optional text prompt to auto-generate seamless Terrain B (e.g. 'golden beach sand') or the road/wall line when kind='lines'.",
                },
                "tile_a": {
                    "type": "string",
                    "description": "Existing local file path or URL for seamless Tile A (if already generated).",
                },
                "tile_b": {
                    "type": "string",
                    "description": "Existing local file path or URL for seamless Tile B (if already generated).",
                },
                "art_style": {
                    "type": "string",
                    "enum": ART_STYLES,
                    "description": "Visual art style when auto-generating base tiles from prompts (e.g. '16-Bit Pixel', 'Hand-Painted').",
                },
                "reference_image": {
                    "type": "string",
                    "description": "Optional local file or URL whose palette/style base tiles should match.",
                },
                "transition": {
                    "type": "string",
                    "description": "Optional boundary description between terrains (e.g. 'white sea foam', 'low stone curb', 'ragged grass tufts').",
                },
                "shape": {
                    "type": "string",
                    "enum": ["natural", "smooth", "jagged", "rounded", "sharp"],
                    "description": "Boundary outline shape.",
                },
                "tile_image_type": {
                    "type": "string",
                    "enum": ["texture", "sprite-tiling-horizontal", "sprite-tiling-vertical", "scatter-pattern"],
                    "description": "Tile subtype for 'single_tile' or kind='lines' ('texture' for ground, 'sprite-tiling-horizontal' for roads/fences).",
                },
                "atlas_url": {
                    "type": "string",
                    "description": "Existing Ludo tileset atlas_url (required only when mode='edit_tileset').",
                },
                "prompt": {
                    "type": "string",
                    "description": "Edit instruction for mode='edit_tileset' (e.g. 'cover the ground in snow').",
                },
                "save_normals": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also download a normal map of the 4x4 atlas (free, no extra credits).",
                },
                "seed": {
                    "type": "integer",
                    "description": "Optional deterministic seed for tileset assembly.",
                },
            },
            "required": ["output_path"],
        },
    },
]

TOOL_DISPATCH = {
    "ludo_check_account": tool_check_account,
    "ludo_generate_image": tool_generate_image,
    "ludo_edit_image": tool_edit_image,
    "ludo_remove_background": tool_remove_background,
    "ludo_convert_pixel_art": tool_convert_pixel_art,
    "ludo_generate_spritesheet": tool_generate_spritesheet,
    "ludo_sprite_variation": tool_sprite_variation,
    "ludo_generate_tileset": tool_generate_tileset,
}


# ---------------------------------------------------------------------------
# MCP JSON-RPC 2.0 Stdio Transport
# ---------------------------------------------------------------------------

def execute_tool(name: str, arguments: Dict[str, Any]) -> Tuple[bool, str]:
    handler = TOOL_DISPATCH.get(name)
    if handler is None:
        return True, f"Неизвестный инструмент: {name}"
    try:
        res = handler(arguments or {})
        return False, json.dumps(res, indent=2, ensure_ascii=False)
    except LudoError as exc:
        return True, str(exc)
    except Exception as exc:
        tb = traceback.format_exc()
        sys.stderr.write(f"[ludo-ai] Unexpected error in {name}:\n{tb}\n")
        return True, f"Внутренняя ошибка инструмента {name}: {exc}"


def handle_rpc_message(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    # Notifications have no id and expect no response
    if msg_id is None:
        return None

    if method == "initialize":
        client_proto = params.get("protocolVersion") or "2024-11-05"
        supported = ("2024-11-05", "2025-03-26", "2025-06-18")
        negotiated = client_proto if client_proto in supported else "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                },
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {"tools": TOOLS_SCHEMA},
        }

    if method == "tools/call":
        t_name = params.get("name") or ""
        t_args = params.get("arguments") or {}
        is_err, text = execute_tool(t_name, t_args)
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "isError": is_err,
            },
        }

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": []}}

    if method == "resources/templates/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"resourceTemplates": []}}

    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": []}}

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {
            "code": -32601,
            "message": f"Method not found: {method}",
        },
    }


def run_stdio_server() -> None:
    """Supports standard MCP newline-delimited JSON-RPC 2.0 (plus Content-Length header auto-detection)."""
    stdin_buf = sys.stdin.buffer
    stdout_buf = sys.stdout.buffer
    use_content_length = False

    while True:
        first_line = stdin_buf.readline()
        if not first_line:
            break

        stripped = first_line.strip()
        if not stripped:
            continue

        if stripped.lower().startswith(b"content-length:"):
            use_content_length = True
            length = int(stripped.split(b":", 1)[1].strip())
            # Consume remaining headers up to blank line
            while True:
                hline = stdin_buf.readline()
                if not hline or hline in (b"\r\n", b"\n"):
                    break
            raw_body = stdin_buf.read(length)
        else:
            raw_body = stripped

        try:
            msg = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            sys.stderr.write(f"[ludo-ai] Failed to parse JSON-RPC input: {exc}\n")
            continue

        responses: List[Dict[str, Any]] = []
        if isinstance(msg, list):
            for item in msg:
                if isinstance(item, dict):
                    r = handle_rpc_message(item)
                    if r is not None:
                        responses.append(r)
            out_obj: Any = responses if responses else None
        elif isinstance(msg, dict):
            out_obj = handle_rpc_message(msg)
        else:
            out_obj = None

        if out_obj is not None:
            encoded = json.dumps(out_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if use_content_length:
                header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
                stdout_buf.write(header + encoded)
            else:
                stdout_buf.write(encoded + b"\n")
            stdout_buf.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description="Ludo.ai MCP Server & CLI for Antigravity")
    parser.add_argument("--cli", metavar="TOOL_NAME", help="Execute a tool directly in CLI mode (e.g. ludo_check_account)")
    parser.add_argument("--args-json", default="{}", help="JSON object string with tool arguments for --cli")
    parser.add_argument("--args-file", help="Path to a JSON file containing tool arguments for --cli")
    parser.add_argument("--list-tools", action="store_true", help="Print available tools as JSON and exit")
    args = parser.parse_args()

    if args.list_tools:
        sys.stdout.buffer.write(
            (json.dumps([t["name"] for t in TOOLS_SCHEMA], indent=2) + "\n").encode("utf-8")
        )
        return 0

    if args.cli:
        if args.args_file:
            tool_args = json.loads(Path(args.args_file).read_text(encoding="utf-8"))
        else:
            tool_args = json.loads(args.args_json)
        is_err, out_text = execute_tool(args.cli, tool_args)
        sys.stdout.buffer.write((out_text + "\n").encode("utf-8"))
        return 1 if is_err else 0

    run_stdio_server()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
