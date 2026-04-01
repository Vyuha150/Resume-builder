# RenderCV FastAPI Server

This API lets you submit YAML CV content, save it by resume name, render it with RenderCV, and download generated files.

## Endpoints

- `GET /health`
  - Health check.

- `POST /resumes`
  - Creates and renders a resume.
  - Body:
    ```json
    {
      "name": "john_doe",
      "yaml_content": "cv:\n  name: John Doe\n...",
      "overwrite": false
    }
    ```
  - Saves YAML to `resumes_data/<name>/<name>.yaml`
  - Renders outputs to `resumes_data/<name>/rendered/`
  - Returns download URLs.

- `GET /resumes/{name}`
  - Returns stored paths and download URLs for an existing resume.

- `GET /resumes/{name}/download/{artifact}`
  - Download one artifact.
  - `artifact` can be: `yaml`, `pdf`, `typ`, `md`, `html`.

- `GET /resumes/{name}/download/png/{page}`
  - Download a generated PNG page (1-based).

## Run

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Ensure RenderCV is installed:
   ```bash
   pip install "rendercv[full]"
   ```
3. Start server:
   ```bash
   uvicorn app:app --reload --host 0.0.0.0 --port 8000
   ```

## Notes

- Resume name is sanitized to letters, numbers, `_`, and `-`.
- If a resume already exists, `POST /resumes` returns `409` unless `overwrite` is true.
