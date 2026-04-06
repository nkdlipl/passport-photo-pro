# Passport Photo Pro

Passport Photo Pro is a Flask app that turns one or more uploaded photos into a print-ready A4 PDF sheet of passport-size images.

## What It Does

- Upload one or more photos
- Optionally crop each photo in the browser
- Set a copy count for each photo
- Remove backgrounds locally with `rembg`
- Optionally enhance the result with Cloudinary
- Build a higher-density A4 PDF, defaulting to 600 DPI output
- Store feedback submissions locally through the Flask backend

## Project Layout

```text
passport-photo-pro/
├── app.py
├── requirements.txt
├── netlify.toml
├── scripts/
│   └── build_netlify.py
├── tests/
│   └── test_app.py
├── .github/
│   └── workflows/
│       └── ci-cd.yml
├── .env.example
├── templates/
│   └── index.html
└── README.md
```

## Runtime Notes

- Background removal is local. On first successful `rembg` use, the model is cached under `instance/.u2net/`.
- The default background-removal model is `u2net_human_seg`, with alpha matting and mask post-processing enabled for cleaner portrait edges.
- If the model cannot be downloaded or loaded, the app falls back to the original image unless `STRICT_BACKGROUND_REMOVAL=true`.
- Cloudinary is optional. If its credentials are missing, the app still runs and skips enhancement.
- Feedback is stored locally in `instance/feedback.jsonl`.
- The PDF renderer defaults to `PDF_RENDER_DPI=600` while preserving the same physical print size.

## Setup

### 1. Create a virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

This installs `rembg[cpu]`, which includes the ONNX runtime needed for local background removal.

### 3. Create your environment file

```bash
cp .env.example .env
```

Optional Cloudinary settings:

```env
ENABLE_CLOUDINARY_ENHANCEMENT=true
CLOUDINARY_CLOUD_NAME=your_cloud_name
CLOUDINARY_API_KEY=your_api_key
CLOUDINARY_API_SECRET=your_api_secret
```

## Run

Either command works:

```bash
python app.py
```

```bash
flask --app app run --debug
```

The app will be available at `http://127.0.0.1:5000`.

## GitHub and Netlify Deployment

This repository now includes GitHub Actions for CI and Netlify deployment. The Flask backend still needs a Python host; Netlify can only serve the static front-end shell.

To deploy the front end with Netlify:

1. Create a Netlify site from this repository.
2. Set the build command to `python scripts/build_netlify.py` and the publish directory to `dist`.
3. Set `API_BASE_URL` to the public URL of your deployed Flask backend.

For GitHub Actions deployment, add these repository secrets:

1. `NETLIFY_AUTH_TOKEN`
2. `NETLIFY_SITE_ID`
3. `API_BASE_URL` if you want the action to build the front end against a specific backend URL

The workflow runs unit tests on every push and pull request, then deploys to Netlify automatically from `main`.

## Security

See `SECURITY.md` for a practical checklist before making the repository public.

## Health Check

```bash
curl http://127.0.0.1:5000/health
```

Example response:

```json
{
  "background_removal_enabled": true,
  "cloudinary_enhancement_enabled": false,
  "status": "ok"
}
```

## Troubleshooting

- `ModuleNotFoundError`: activate the same virtual environment where you installed `requirements.txt`.
- `No onnxruntime backend found`: run `pip install -r requirements.txt` again in the active virtual environment, or install `pip install "rembg[cpu]==2.0.73"` directly.
- Background removal falls back to the original image: the `rembg` model was not available locally and could not be downloaded.
- Cloudinary enhancement is skipped: credentials are missing or Cloudinary returned an error.
- Uploads fail with a size error: lower the input size or raise `MAX_CONTENT_LENGTH` in `.env`.
