# Photo2Slide

Convert photos of presentation slides into editable PPTX files.

## Project Structure

```text
photo2slide/
  adapters/
    mineru_api_adapter.py   # MinerU precise API adapter
  cli/
    mineru_extract.py        # CLI entry point for MinerU extraction
  utils/
    file_hash.py             # SHA-256 hashing utilities
    http_retry.py            # HTTP retry logic
    safe_extract.py          # Zip-slip safe extraction

tests/
  test_mineru_api_adapter_offline.py  # Offline unit tests
```

## Installation

```bash
pip install -r requirements.txt
```

## MinerU API Configuration

1. Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

2. Edit `.env` and fill in your real token:

```bash
MINERU_TOKEN=your_real_mineru_token
```

3. Run MinerU extraction:

```bash
python -m photo2slide.cli.mineru_extract \
  --input Raw_photos/12.jpeg \
  --output-root outputs/mineru \
  --run-id 12 \
  --model-version vlm \
  --language en \
  --is-ocr true \
  --enable-table true \
  --enable-formula true \
  --verbose
```

4. Expected outputs:

```text
outputs/mineru/12/manifest.json
outputs/mineru/12/raw/full.zip
outputs/mineru/12/extracted/
outputs/mineru/12/debug/
```

## Token Priority

The adapter resolves the API token in this order:

1. `MINERU_TOKEN` environment variable
2. `MINERU_API_KEY` environment variable
3. `.env` file in the project root (via `python-dotenv`)

System environment variables always take precedence over `.env`.

## Running Tests

```bash
# All offline tests (no real API calls)
pytest tests/test_mineru_api_adapter_offline.py -v
```

## CLI Options

| Option | Default | Description |
|--------|---------|-------------|
| `--input` | *(required)* | Path to local image or PDF file |
| `--output-root` | `outputs/mineru` | Root output directory |
| `--run-id` | auto-generated | Run identifier |
| `--model-version` | `vlm` | MinerU model (`vlm` or `pipeline`) |
| `--language` | `auto` | Document language (`auto`, `ch`, `en`) |
| `--is-ocr` | `true` | Enable OCR |
| `--enable-table` | `true` | Enable table recognition |
| `--enable-formula` | `true` | Enable formula recognition |
| `--timeout-sec` | `600` | Polling timeout in seconds |
| `--poll-interval-sec` | `3` | Polling interval in seconds |
| `--skip-existing` | *(flag)* | Skip API call if manifest exists with `ok=true` |
| `--verbose` | *(flag)* | Print detailed progress |
