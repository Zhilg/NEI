"""Download the VL model used by the vllm-vl services.

Default: Qwen4-35B-A3B FP8 for A100/H100 or two offline GPUs
(``transfer/models/qwen4_fp8``). RTX 5070 12 GB is insufficient.

Run through Docker so no Python packages are installed on the host:

    docker run --rm -v C:\\NEI:/workspace local/idp-app:latest \
        python scripts/download_vl_model.py

Model path inside container: /models/<model-dir>
Local project path:        transfer/models/<model-dir>/
HF cache:                  transfer/models/<model-dir>/hf-cache/
"""

import os
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_XET", "true")

DEFAULT_REPO_ID = "Qwen/Qwen4-35B-A3B-FP8"

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
MODELS_ROOT = PROJECT_ROOT / "transfer" / "models"


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=DEFAULT_REPO_ID, help=f"HuggingFace repo (default: {DEFAULT_REPO_ID})")
    parser.add_argument("--model-dir", default="qwen4_fp8", help="subfolder of transfer/models (default: qwen4_fp8)")
    args = parser.parse_args()

    if Path(args.model_dir).name != args.model_dir or args.model_dir in {".", ".."}:
        parser.error("--model-dir must be a single directory name")

    model_dir = MODELS_ROOT / args.model_dir
    hf_cache = model_dir / "hf-cache"
    model_dir.mkdir(parents=True, exist_ok=True)
    hf_cache.mkdir(parents=True, exist_ok=True)

    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise SystemExit(
            "huggingface_hub is missing. Rebuild local/idp-app:latest; "
            "host pip installation is intentionally disabled."
        ) from exc

    print(f"[dl] Repo:   {args.repo}")
    print(f"[dl] Target: {model_dir}")
    print(f"[dl] Cache:  {hf_cache}")

    snapshot_download(
        repo_id=args.repo,
        cache_dir=str(hf_cache),
        local_dir=str(model_dir),
    )

    # huggingface_hub may return an existing/incomplete local_dir after HTTP
    # errors. Never report that fallback as a successful model installation.
    required = [model_dir / "config.json"]
    weights = list(model_dir.glob("*.safetensors"))
    missing = [path.name for path in required if not path.is_file()]
    # Qwen4 uses tiktoken.model; earlier Qwen releases use tokenizer.json.
    if not any((model_dir / name).is_file() for name in ("tokenizer.json", "tiktoken.model")):
        missing.append("tokenizer.json or tiktoken.model")
    if missing or not weights:
        details = missing + ([] if weights else ["*.safetensors"])
        raise SystemExit(
            "Model download is incomplete; missing: " + ", ".join(details)
            + ". Resolve the network/rate-limit error and rerun."
        )
    print(f"[dl] Done. {len(weights)} weight file(s) at {model_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
