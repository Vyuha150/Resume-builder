from __future__ import annotations

import re
import subprocess
from pathlib import Path
import shutil
import sys
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "resumes_data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="RenderCV API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreateResumeRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    yaml_content: str = Field(min_length=1)
    overwrite: bool = False


def sanitize_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip())
    cleaned = cleaned.strip("_")
    if not cleaned:
        raise HTTPException(status_code=400, detail="Name must contain at least one valid character.")
    return cleaned


def resolve_paths(name: str) -> dict[str, Path]:
    safe_name = sanitize_name(name)
    resume_dir = DATA_DIR / safe_name
    input_file = resume_dir / f"{safe_name}.yaml"
    output_dir = resume_dir / "rendered"
    return {
        "safe_name": Path(safe_name),
        "resume_dir": resume_dir,
        "input_file": input_file,
        "output_dir": output_dir,
    }


def run_rendercv(input_file: Path, output_dir: Path) -> None:
    commands: list[list[str]] = []

    rendercv_bin = shutil.which("rendercv")
    if rendercv_bin:
        commands.append([rendercv_bin, "render", str(input_file), "-o", str(output_dir), "-q"])

    # Fallback for environments where the console-script isn't on PATH.
    commands.append([sys.executable, "-m", "rendercv", "render", str(input_file), "-o", str(output_dir), "-q"])

    errors: list[str] = []
    for command in commands:
        try:
            result = subprocess.run(
                command,
                cwd=str(BASE_DIR),
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError as exc:
            errors.append(f"Command not found: {' '.join(command)} ({exc})")
            continue
        except OSError as exc:
            errors.append(f"OS error while running {' '.join(command)}: {exc}")
            continue

        if result.returncode == 0:
            return

        stderr = (result.stderr or "").strip()
        stdout = (result.stdout or "").strip()
        message = stderr or stdout or "RenderCV failed with no output."
        errors.append(f"{' '.join(command)} -> {message}")

    detail = " | ".join(errors) if errors else "RenderCV execution failed."
    raise HTTPException(status_code=500, detail=detail[:2000])


def _pick_latest(files: list[Path]) -> Path | None:
    if not files:
        return None
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[0]


def find_artifact_file(output_dir: Path, safe_name: str, extension: str) -> Path | None:
    direct = output_dir / f"{safe_name}.{extension}"
    if direct.exists():
        return direct

    cv_named = output_dir / f"{safe_name}_CV.{extension}"
    if cv_named.exists():
        return cv_named

    matches = list(output_dir.glob(f"{safe_name}*.{extension}"))
    picked = _pick_latest(matches)
    if picked is not None:
        return picked

    # Fallback to the newest file with this extension in case cv.name differs from identifier.
    any_ext_matches = list(output_dir.glob(f"*.{extension}"))
    return _pick_latest(any_ext_matches)


def find_png_files(output_dir: Path, safe_name: str) -> list[Path]:
    files = sorted(output_dir.glob(f"{safe_name}*.png"))
    if files:
        return files
    return sorted(output_dir.glob("*.png"))


def clear_render_output(output_dir: Path) -> None:
    if not output_dir.exists():
        return

    for child in output_dir.iterdir():
        if child.is_file() or child.is_symlink():
            child.unlink(missing_ok=True)
        elif child.is_dir():
            shutil.rmtree(child, ignore_errors=True)


def collect_artifacts(safe_name: str, input_file: Path, output_dir: Path) -> dict[str, Any]:
    artifacts: dict[str, Any] = {
        "yaml": input_file if input_file.exists() else None,
        "pdf": find_artifact_file(output_dir, safe_name, "pdf"),
        "typ": find_artifact_file(output_dir, safe_name, "typ"),
        "md": find_artifact_file(output_dir, safe_name, "md"),
        "html": find_artifact_file(output_dir, safe_name, "html"),
        "png": find_png_files(output_dir, safe_name),
    }

    return artifacts


def build_download_urls(request: Request, safe_name: str, artifacts: dict[str, Any]) -> dict[str, Any]:
    urls: dict[str, Any] = {}

    if artifacts.get("yaml") is not None:
        urls["yaml"] = str(request.url_for("download_artifact", name=safe_name, artifact="yaml"))

    for artifact in ["pdf", "typ", "md", "html"]:
        if artifacts.get(artifact) is not None:
            urls[artifact] = str(request.url_for("download_artifact", name=safe_name, artifact=artifact))

    png_files = artifacts.get("png", [])
    if png_files:
        urls["png"] = [
            str(request.url_for("download_png", name=safe_name, page=index + 1))
            for index in range(len(png_files))
        ]

    return urls


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/")
def index() -> FileResponse:
    index_file = BASE_DIR / "templates" / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="index.html not found in templates folder.")
    return FileResponse(index_file)


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status_code=204)


@app.post("/resumes")
def create_resume(payload: CreateResumeRequest, request: Request) -> dict[str, Any]:
    safe_name = sanitize_name(payload.name)
    paths = resolve_paths(safe_name)
    resume_dir = paths["resume_dir"]
    input_file = paths["input_file"]
    output_dir = paths["output_dir"]

    if resume_dir.exists() and not payload.overwrite:
        raise HTTPException(
            status_code=409,
            detail="Resume already exists. Set overwrite=true to replace it.",
        )

    resume_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    clear_render_output(output_dir)
    input_file.write_text(payload.yaml_content, encoding="utf-8")

    run_rendercv(input_file=input_file, output_dir=output_dir)

    artifacts = collect_artifacts(safe_name=safe_name, input_file=input_file, output_dir=output_dir)
    urls = build_download_urls(request=request, safe_name=safe_name, artifacts=artifacts)

    return {
        "message": "Resume created and rendered.",
        "name": safe_name,
        "storage": {
            "yaml_path": str(input_file),
            "output_folder": str(output_dir),
        },
        "downloads": urls,
    }


@app.get("/resumes/{name}")
def get_resume(name: str, request: Request) -> dict[str, Any]:
    safe_name = sanitize_name(name)
    paths = resolve_paths(safe_name)
    input_file = paths["input_file"]
    output_dir = paths["output_dir"]

    if not input_file.exists():
        raise HTTPException(status_code=404, detail="Resume not found.")

    artifacts = collect_artifacts(safe_name=safe_name, input_file=input_file, output_dir=output_dir)
    urls = build_download_urls(request=request, safe_name=safe_name, artifacts=artifacts)

    return {
        "name": safe_name,
        "storage": {
            "yaml_path": str(input_file),
            "output_folder": str(output_dir),
        },
        "downloads": urls,
    }


@app.get("/resumes/{name}/download/{artifact}", name="download_artifact")
def download_artifact(name: str, artifact: str) -> FileResponse:
    safe_name = sanitize_name(name)
    paths = resolve_paths(safe_name)
    input_file = paths["input_file"]
    output_dir = paths["output_dir"]

    if artifact == "yaml":
        file_path = input_file
    elif artifact in {"pdf", "typ", "md", "html"}:
        file_path = find_artifact_file(output_dir, safe_name, artifact)
    else:
        raise HTTPException(status_code=400, detail="Invalid artifact type.")

    if file_path is None or not file_path.exists():
        raise HTTPException(status_code=404, detail="Requested file does not exist.")

    media_types = {
        "yaml": "application/x-yaml",
        "pdf": "application/pdf",
        "typ": "text/plain",
        "md": "text/markdown",
        "html": "text/html",
    }

    return FileResponse(
        path=file_path,
        media_type=media_types[artifact],
        filename=file_path.name,
    )


@app.get("/resumes/{name}/download/png/{page}", name="download_png")
def download_png(name: str, page: int) -> FileResponse:
    safe_name = sanitize_name(name)
    paths = resolve_paths(safe_name)
    output_dir = paths["output_dir"]

    if page < 1:
        raise HTTPException(status_code=400, detail="Page index must be >= 1.")

    png_files = find_png_files(output_dir, safe_name)
    if page > len(png_files):
        raise HTTPException(status_code=404, detail="PNG page not found.")

    file_path = png_files[page - 1]

    return FileResponse(path=file_path, media_type="image/png", filename=file_path.name)
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8100)