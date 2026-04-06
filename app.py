import importlib
import json
import logging
import os
import threading
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_file
from PIL import Image, ImageOps, UnidentifiedImageError

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)

# rembg stores its model files under U2NET_HOME. Keep that cache inside the
# project so local runs do not depend on editor/sandbox-specific locations.
os.environ.setdefault("U2NET_HOME", str(INSTANCE_DIR / ".u2net"))

import cloudinary
import cloudinary.uploader
import cloudinary.utils
import requests

load_dotenv(BASE_DIR / ".env")

app = Flask(__name__, instance_path=str(INSTANCE_DIR))
app.logger.setLevel(logging.INFO)

DEFAULT_WIDTH = 390
DEFAULT_HEIGHT = 480
DEFAULT_BORDER = 2
DEFAULT_SPACING = 10
DEFAULT_COPIES = 6
MAX_COPIES = 54
PAGE_MARGIN = 10
HORIZONTAL_GAP = 10
A4_BASE_SIZE = (2480, 3508)
FEEDBACK_LOG = Path(app.instance_path) / "feedback.jsonl"

app.config["MAX_CONTENT_LENGTH"] = int(
    os.getenv("MAX_CONTENT_LENGTH", str(20 * 1024 * 1024))
)

if hasattr(Image, "Resampling"):
    RESAMPLE_FILTER = Image.Resampling.LANCZOS
else:
    RESAMPLE_FILTER = Image.LANCZOS


def env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


BACKGROUND_REMOVAL_ENABLED = env_flag("ENABLE_BACKGROUND_REMOVAL", True)
STRICT_BACKGROUND_REMOVAL = env_flag("STRICT_BACKGROUND_REMOVAL", False)
ALLOW_CLOUDINARY_ENHANCEMENT = env_flag("ENABLE_CLOUDINARY_ENHANCEMENT", True)
REMBG_MODEL_NAME = os.getenv("REMBG_MODEL_NAME", "u2net_human_seg").strip() or "u2net_human_seg"
REMBG_ALPHA_MATTING = env_flag("REMBG_ALPHA_MATTING", True)
REMBG_POST_PROCESS_MASK = env_flag("REMBG_POST_PROCESS_MASK", True)
REMBG_ALPHA_MATTING_FOREGROUND_THRESHOLD = int(
    os.getenv("REMBG_ALPHA_MATTING_FOREGROUND_THRESHOLD", "240")
)
REMBG_ALPHA_MATTING_BACKGROUND_THRESHOLD = int(
    os.getenv("REMBG_ALPHA_MATTING_BACKGROUND_THRESHOLD", "10")
)
REMBG_ALPHA_MATTING_ERODE_SIZE = int(
    os.getenv("REMBG_ALPHA_MATTING_ERODE_SIZE", "10")
)
PDF_RENDER_DPI = int(os.getenv("PDF_RENDER_DPI", "600"))
PDF_BASE_DPI = 300
PDF_RENDER_SCALE = max(1.0, PDF_RENDER_DPI / PDF_BASE_DPI)
A4_SIZE = (
    round(A4_BASE_SIZE[0] * PDF_RENDER_SCALE),
    round(A4_BASE_SIZE[1] * PDF_RENDER_SCALE),
)

CLOUDINARY_SETTINGS = {
    "cloud_name": os.getenv("CLOUDINARY_CLOUD_NAME"),
    "api_key": os.getenv("CLOUDINARY_API_KEY"),
    "api_secret": os.getenv("CLOUDINARY_API_SECRET"),
}
CLOUDINARY_CONFIGURED = all(CLOUDINARY_SETTINGS.values())

if CLOUDINARY_CONFIGURED:
    cloudinary.config(**CLOUDINARY_SETTINGS)
else:
    app.logger.info(
        "Cloudinary enhancement disabled because credentials are not configured."
    )

_rembg_session = None
_rembg_session_error = None
_rembg_remove = None
_rembg_new_session = None
_rembg_lock = threading.RLock()


def parse_int(
    raw_value: str | None,
    *,
    field_name: str,
    default: int,
    minimum: int,
    maximum: int | None = None,
) -> int:
    value = default if raw_value in (None, "") else int(raw_value)
    if value < minimum:
        raise ValueError(f"{field_name} must be at least {minimum}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field_name} must be at most {maximum}.")
    return value


def flatten_on_white(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.split()[-1])
        return background
    return image.convert("RGB")


def scaled_px(value: int) -> int:
    return max(1, round(value * PDF_RENDER_SCALE))


def load_rembg():
    global _rembg_new_session, _rembg_remove, _rembg_session_error

    if _rembg_new_session is not None and _rembg_remove is not None:
        return _rembg_new_session, _rembg_remove
    if _rembg_session_error is not None:
        raise RuntimeError(_rembg_session_error)

    with _rembg_lock:
        if _rembg_new_session is not None and _rembg_remove is not None:
            return _rembg_new_session, _rembg_remove
        if _rembg_session_error is not None:
            raise RuntimeError(_rembg_session_error)

        try:
            rembg = importlib.import_module("rembg")
            _rembg_new_session = rembg.new_session
            _rembg_remove = rembg.remove
            return _rembg_new_session, _rembg_remove
        except BaseException as exc:
            _rembg_session_error = str(exc) or exc.__class__.__name__
            app.logger.warning(
                "Background removal backend unavailable; the app will use the "
                "original image until rembg[cpu] or rembg[gpu] is installed: %s",
                _rembg_session_error,
            )
            raise RuntimeError(_rembg_session_error) from exc


def get_rembg_session():
    global _rembg_session, _rembg_session_error

    if _rembg_session is not None:
        return _rembg_session
    if _rembg_session_error is not None:
        raise RuntimeError(_rembg_session_error)

    with _rembg_lock:
        if _rembg_session is not None:
            return _rembg_session
        if _rembg_session_error is not None:
            raise RuntimeError(_rembg_session_error)

        try:
            new_session, _ = load_rembg()
            _rembg_session = new_session(REMBG_MODEL_NAME)
            return _rembg_session
        except Exception as exc:
            _rembg_session_error = str(exc)
            raise


def enhance_with_cloudinary(image: Image.Image) -> Image.Image:
    if not (ALLOW_CLOUDINARY_ENHANCEMENT and CLOUDINARY_CONFIGURED):
        return image

    public_id = None
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)

    try:
        upload_result = cloudinary.uploader.upload(buffer, resource_type="image")
        public_id = upload_result.get("public_id")
        if not public_id:
            raise ValueError("Cloudinary did not return a public_id.")

        enhanced_url = cloudinary.utils.cloudinary_url(
            public_id,
            transformation=[
                {"effect": "gen_restore"},
                {"quality": "auto"},
                {"fetch_format": "auto"},
            ],
            secure=True,
        )[0]

        response = requests.get(enhanced_url, timeout=30)
        response.raise_for_status()
        return flatten_on_white(Image.open(BytesIO(response.content)))
    except Exception as exc:
        app.logger.warning(
            "Cloudinary enhancement failed; using the local image instead: %s", exc
        )
        return image
    finally:
        if public_id:
            try:
                cloudinary.uploader.destroy(public_id, invalidate=True)
            except Exception:
                app.logger.debug("Failed to delete Cloudinary asset %s", public_id)


def process_single_image(input_image_bytes: bytes) -> Image.Image:
    base_image = Image.open(BytesIO(input_image_bytes))
    base_image = ImageOps.exif_transpose(base_image)
    base_image.load()
    processed_image = flatten_on_white(base_image)

    if BACKGROUND_REMOVAL_ENABLED:
        try:
            _, remove = load_rembg()
            session = get_rembg_session()
            output_data = remove(
                input_image_bytes,
                session=session,
                alpha_matting=REMBG_ALPHA_MATTING,
                alpha_matting_foreground_threshold=REMBG_ALPHA_MATTING_FOREGROUND_THRESHOLD,
                alpha_matting_background_threshold=REMBG_ALPHA_MATTING_BACKGROUND_THRESHOLD,
                alpha_matting_erode_size=REMBG_ALPHA_MATTING_ERODE_SIZE,
                post_process_mask=REMBG_POST_PROCESS_MASK,
            )
            processed_image = flatten_on_white(Image.open(BytesIO(output_data)))
        except Exception as exc:
            app.logger.warning(
                "Background removal unavailable; using the original image: %s", exc
            )
            if STRICT_BACKGROUND_REMOVAL:
                raise ValueError(
                    "Background removal failed. Download the rembg model or disable "
                    "strict mode."
                ) from exc

    return enhance_with_cloudinary(processed_image)


def collect_uploaded_images():
    uploads = []

    for key in sorted(request.files.keys()):
        if not key.startswith("image_"):
            continue
        index = key.split("_", 1)[1]
        copies = parse_int(
            request.form.get(f"copies_{index}"),
            field_name=f"copies_{index}",
            default=DEFAULT_COPIES,
            minimum=1,
            maximum=MAX_COPIES,
        )
        uploads.append((request.files[key], copies))

    if not uploads and "image" in request.files:
        copies = parse_int(
            request.form.get("copies"),
            field_name="copies",
            default=DEFAULT_COPIES,
            minimum=1,
            maximum=MAX_COPIES,
        )
        uploads.append((request.files["image"], copies))

    return uploads


def build_pdf_sheet(passport_images, paste_width: int, paste_height: int, spacing: int):
    page_margin = scaled_px(PAGE_MARGIN)
    max_width = A4_SIZE[0] - (page_margin * 2)
    max_height = A4_SIZE[1] - (page_margin * 2)
    if paste_width > max_width or paste_height > max_height:
        raise ValueError("Photo size is too large to fit on an A4 page.")

    pages = []
    current_page = Image.new("RGB", A4_SIZE, "white")
    x = page_margin
    y = page_margin
    horizontal_gap = scaled_px(HORIZONTAL_GAP)

    def new_page():
        nonlocal current_page, x, y
        pages.append(current_page)
        current_page = Image.new("RGB", A4_SIZE, "white")
        x = page_margin
        y = page_margin

    for passport_image, copies in passport_images:
        for _ in range(copies):
            if x + paste_width > A4_SIZE[0] - page_margin:
                x = page_margin
                y += paste_height + spacing

            if y + paste_height > A4_SIZE[1] - page_margin:
                new_page()

            current_page.paste(passport_image, (x, y))
            x += paste_width + horizontal_gap

    pages.append(current_page)

    output = BytesIO()
    if len(pages) == 1:
        pages[0].save(output, format="PDF", dpi=(PDF_RENDER_DPI, PDF_RENDER_DPI))
    else:
        pages[0].save(
            output,
            format="PDF",
            dpi=(PDF_RENDER_DPI, PDF_RENDER_DPI),
            save_all=True,
            append_images=pages[1:],
        )
    output.seek(0)
    return output


@app.errorhandler(413)
def file_too_large(_error):
    return (
        jsonify(
            error="file_too_large",
            message="Uploaded files are too large. Reduce the image size and try again.",
        ),
        413,
    )


@app.get("/")
def index():
    return render_template(
        "index.html",
        api_base_url=os.getenv("API_BASE_URL", "").strip(),
    )


@app.get("/health")
def health():
    return jsonify(
        status="ok",
        background_removal_enabled=BACKGROUND_REMOVAL_ENABLED,
        background_removal_backend_ready=(
            _rembg_session is not None and _rembg_session_error is None
        ),
        background_removal_model=REMBG_MODEL_NAME,
        cloudinary_enhancement_enabled=(
            ALLOW_CLOUDINARY_ENHANCEMENT and CLOUDINARY_CONFIGURED
        ),
        pdf_render_dpi=PDF_RENDER_DPI,
    )


@app.post("/feedback")
def feedback():
    payload = request.get_json(silent=True) or {}
    contact = str(payload.get("contact", "")).strip()
    message = str(payload.get("message", "")).strip()

    if not contact or not message:
        return (
            jsonify(
                error="validation_error",
                message="Contact and message are required.",
            ),
            400,
        )

    if len(contact) > 200 or len(message) > 5000:
        return (
            jsonify(
                error="validation_error",
                message="Feedback is too long. Shorten it and try again.",
            ),
            400,
        )

    entry = {
        "timestamp": datetime.now(UTC).isoformat(),
        "contact": contact,
        "message": message,
        "user_agent": request.headers.get("User-Agent", ""),
        "remote_addr": request.headers.get("X-Forwarded-For", request.remote_addr),
    }

    FEEDBACK_LOG.parent.mkdir(parents=True, exist_ok=True)
    with FEEDBACK_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=True) + "\n")

    return jsonify(status="saved")


@app.post("/process")
def process():
    try:
        passport_width = parse_int(
            request.form.get("width"),
            field_name="width",
            default=DEFAULT_WIDTH,
            minimum=100,
            maximum=1200,
        )
        passport_height = parse_int(
            request.form.get("height"),
            field_name="height",
            default=DEFAULT_HEIGHT,
            minimum=100,
            maximum=1600,
        )
        border = parse_int(
            request.form.get("border"),
            field_name="border",
            default=DEFAULT_BORDER,
            minimum=0,
            maximum=50,
        )
        spacing = parse_int(
            request.form.get("spacing"),
            field_name="spacing",
            default=DEFAULT_SPACING,
            minimum=0,
            maximum=200,
        )
    except ValueError as exc:
        return jsonify(error="validation_error", message=str(exc)), 400

    uploads = collect_uploaded_images()
    if not uploads:
        return jsonify(error="missing_image", message="Upload at least one image."), 400

    passport_images = []

    for file_storage, copies in uploads:
        try:
            image_bytes = file_storage.read()
            if not image_bytes:
                raise ValueError("One of the uploaded files is empty.")

            processed_image = process_single_image(image_bytes)
            processed_image = processed_image.resize(
                (scaled_px(passport_width), scaled_px(passport_height)),
                RESAMPLE_FILTER,
            )

            if border:
                processed_image = ImageOps.expand(
                    processed_image,
                    border=scaled_px(border),
                    fill="black",
                )

            passport_images.append((processed_image, copies))
        except UnidentifiedImageError:
            return (
                jsonify(
                    error="invalid_image",
                    message=f"{file_storage.filename or 'Uploaded file'} is not a valid image.",
                ),
                400,
            )
        except ValueError as exc:
            return jsonify(error="processing_error", message=str(exc)), 400
        except Exception as exc:
            app.logger.exception(
                "Unexpected error while processing %s", file_storage.filename
            )
            return (
                jsonify(
                    error="processing_error",
                    message=f"Failed to process {file_storage.filename or 'the image'}: {exc}",
                ),
                500,
            )

    paste_width = scaled_px(passport_width + (2 * border))
    paste_height = scaled_px(passport_height + (2 * border))
    scaled_spacing = scaled_px(spacing)

    try:
        pdf_output = build_pdf_sheet(
            passport_images,
            paste_width=paste_width,
            paste_height=paste_height,
            spacing=scaled_spacing,
        )
    except ValueError as exc:
        return jsonify(error="layout_error", message=str(exc)), 400

    return send_file(
        pdf_output,
        mimetype="application/pdf",
        as_attachment=True,
        download_name="passport-sheet.pdf",
    )


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=env_flag("FLASK_DEBUG", True),
    )
