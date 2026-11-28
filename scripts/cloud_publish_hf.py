"""
Uploads compiled OpenAlbedo Sovereign World Map artifacts (.pmtiles, .db.gz)
directly to a Hugging Face Dataset repository ($0 free hosting) with artifact
validation and exponential-backoff retries for concurrent CI matrix uploads.

Required environment variables:
    HF_TOKEN         Hugging Face Write Access Token
    HF_DATASET_REPO  Target dataset repo, e.g. 'JIBITESH/openalbedo-world-map'
"""

import argparse
import os
from pathlib import Path
import time


def _validate_artifact(local_path: Path) -> None:
    if not local_path.exists() or not local_path.is_file():
        raise FileNotFoundError(f"Artifact not found or not a file: {local_path}")
    size = local_path.stat().st_size
    if size <= 0:
        raise ValueError(f"Artifact is empty (0 bytes): {local_path}")
    with open(local_path, "rb") as f:
        magic = f.read(7)
    if local_path.suffix == ".pmtiles" and not magic.startswith(b"PMTiles"):
        raise ValueError(f"Invalid PMTiles header in {local_path} (got {magic!r})")
    if local_path.suffix == ".gz" and not magic.startswith(b"\x1f\x8b"):
        raise ValueError(f"Invalid gzip header in {local_path} (got {magic[:2]!r})")


def main():
    parser = argparse.ArgumentParser(description="Upload OpenAlbedo map files to Hugging Face Dataset ($0 hosting)")
    parser.add_argument("--file", required=True, help="Local file path inside runner/server to upload")
    parser.add_argument("--path-in-repo", default="", help="Destination filename inside HF dataset repo")
    args = parser.parse_args()

    token = os.environ.get("HF_TOKEN", "").strip()
    repo_id = os.environ.get("HF_DATASET_REPO", "").strip()
    if not token or not repo_id:
        raise RuntimeError("Missing HF_TOKEN or HF_DATASET_REPO environment variables.")

    local_path = Path(args.file)
    _validate_artifact(local_path)

    from huggingface_hub import HfApi

    api = HfApi(token=token)
    dest = args.path_in_repo.strip() or local_path.name
    size_mb = local_path.stat().st_size / (1024 * 1024)

    max_attempts = 6
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            api.create_repo(repo_id=repo_id, repo_type="dataset", exist_ok=True)
            print(f"[{attempt}/{max_attempts}] Uploading {local_path} ({size_mb:.2f} MB) -> huggingface.co/datasets/{repo_id}/{dest} ...")
            api.upload_file(
                path_or_fileobj=str(local_path),
                path_in_repo=dest,
                repo_id=repo_id,
                repo_type="dataset",
                commit_message=f"OpenAlbedo automated cloud map update: {dest}",
            )
            print(f"[DONE] Live public URL: https://huggingface.co/datasets/{repo_id}/resolve/main/{dest}")
            return
        except Exception as exc:
            last_exc = exc
            if attempt == max_attempts:
                break
            wait_s = min(60, 2 ** attempt)
            print(f"[WARN] HF upload attempt {attempt} failed ({exc}); retrying in {wait_s}s...")
            time.sleep(wait_s)

    raise RuntimeError(f"HF upload failed after {max_attempts} attempts: {last_exc}")


if __name__ == "__main__":
    main()
