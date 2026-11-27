"""
Uploads compiled OpenAlbedo Sovereign World Map artifacts (.pmtiles, .db.gz)
directly to a public Hugging Face Dataset repository ($0 free unlimited hosting).

Required environment variables (set in GitHub Actions Secrets or local shell):
    HF_TOKEN         Hugging Face Write Access Token
    HF_DATASET_REPO  Target dataset repo, e.g. 'your-username/openalbedo-world-map'
"""

import argparse
import os
from pathlib import Path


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
    if not local_path.exists():
        raise FileNotFoundError(f"Artifact not found: {local_path}")

    from huggingface_hub import HfApi

    api = HfApi(token=token)
    api.create_repo(repo_id=repo_id, repo_type="dataset", exist_ok=True)

    dest = args.path_in_repo.strip() or local_path.name
    print(f"Uploading {local_path} ({local_path.stat().st_size / (1024 * 1024):.2f} MB) -> huggingface.co/datasets/{repo_id}/{dest} ...")
    api.upload_file(
        path_or_fileobj=str(local_path),
        path_in_repo=dest,
        repo_id=repo_id,
        repo_type="dataset",
        commit_message=f"OpenAlbedo automated cloud map update: {dest}",
    )
    print(f"[DONE] Live public URL: https://huggingface.co/datasets/{repo_id}/resolve/main/{dest}")


if __name__ == "__main__":
    main()
