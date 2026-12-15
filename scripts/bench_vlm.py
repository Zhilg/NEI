"""Measure a real OpenAI-compatible VL endpoint without host-side dependencies.

Reports TTFT, per-request decode TPS, aggregate output TPS, latency and pages/s.
Completion token counts come from streaming usage when supported; otherwise the
number of content deltas is explicitly marked as an estimate.

Example:
    python scripts/bench_vlm.py --endpoint http://vllm-vl:8000/v1 \
        --model Qwen3.5-4B-AWQ --pages page1.png page2.png \
        --images-per-request 2 --concurrency 4 --repeat 3
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx  # noqa: E402

from idp.prompts import markdown_system_prompt  # noqa: E402

DEFAULT_MARKDOWN_PROMPT = "Reconstruct as Markdown."


def encode_image(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _payload(model: str, images: list[str], max_tokens: int) -> dict:
    content: list[dict] = [{"type": "text", "text": DEFAULT_MARKDOWN_PROMPT}]
    for image in images:
        content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}})
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": markdown_system_prompt()},
            {"role": "user", "content": content},
        ],
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
        "include_reasoning": False,
        "extra_body": {"chat_template_kwargs": {"enable_thinking": False}, "top_k": 20},
    }


def _run_stream(client: httpx.Client, url: str, payload: dict) -> dict:
    started = time.perf_counter()
    first_token: float | None = None
    chunks = 0
    usage: dict = {}
    with client.stream("POST", url, json=payload) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                event = json.loads(data)
            except json.JSONDecodeError:
                continue
            if event.get("usage"):
                usage = event["usage"]
            choices = event.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            if delta.get("content"):
                chunks += 1
                if first_token is None:
                    first_token = time.perf_counter()
    finished = time.perf_counter()
    content_started = first_token or finished
    decode_seconds = max(finished - content_started, 1e-6)
    total_seconds = max(finished - started, 1e-6)
    tokens = int(usage.get("completion_tokens") or chunks)
    return {
        "ttft_sec": round(content_started - started, 4),
        "total_sec": round(total_seconds, 4),
        "decode_sec": round(decode_seconds, 4),
        "tokens": tokens,
        "tokens_estimated": not bool(usage.get("completion_tokens")),
        "tokens_per_sec": round(tokens / decode_seconds, 2),
        "end_to_end_tokens_per_sec": round(tokens / total_seconds, 2),
    }


def benchmark(
    endpoint: str,
    model: str,
    pages: list[Path],
    *,
    images_per_request: int = 2,
    max_tokens: int = 2048,
    repeat: int = 1,
    concurrency: int = 1,
    timeout: float = 600.0,
) -> dict:
    """Run repeated batches, optionally in parallel, and aggregate wall-clock speed."""
    if not pages:
        raise ValueError("at least one page is required")
    if min(images_per_request, repeat, concurrency, max_tokens) < 1:
        raise ValueError("images_per_request, repeat, concurrency and max_tokens must be >= 1")
    endpoint = endpoint.rstrip("/")
    url = f"{endpoint}/chat/completions"
    encoded = [encode_image(page) for page in pages]
    batches = [encoded[i:i + images_per_request] for i in range(0, len(encoded), images_per_request)]
    work = [(batch, len(batch)) for _ in range(repeat) for batch in batches]

    wall_started = time.perf_counter()
    with httpx.Client(timeout=timeout) as client:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(_run_stream, client, url, _payload(model, batch, max_tokens)) for batch, _ in work]
            runs = [future.result() for future in futures]
    wall_seconds = max(time.perf_counter() - wall_started, 1e-6)

    ttft = [run["ttft_sec"] for run in runs]
    total = [run["total_sec"] for run in runs]
    processed_pages = sum(page_count for _, page_count in work)
    total_tokens = sum(run["tokens"] for run in runs)
    return {
        "model": model,
        "endpoint": endpoint,
        "pages": len(pages),
        "processed_pages": processed_pages,
        "images_per_request": images_per_request,
        "concurrency": concurrency,
        "requests": len(runs),
        "repeat": repeat,
        "max_tokens": max_tokens,
        "wall_sec": round(wall_seconds, 4),
        "ttft_sec": {
            "mean": round(statistics.fmean(ttft), 4),
            "max": round(max(ttft), 4),
        },
        "total_sec": {
            "mean": round(statistics.fmean(total), 4),
            "max": round(max(total), 4),
        },
        "tokens_per_sec": {
            "mean_per_request_decode": round(statistics.fmean(run["tokens_per_sec"] for run in runs), 2),
            "aggregate_output": round(total_tokens / wall_seconds, 2),
            "estimated": any(run["tokens_estimated"] for run in runs),
        },
        "pages_per_second": round(processed_pages / wall_seconds, 4),
        "runs": runs,
    }


def _print_report(report: dict) -> None:
    speed = report["tokens_per_sec"]
    print(f"model                : {report['model']}")
    print(f"endpoint             : {report['endpoint']}")
    print(f"pages                : {report['processed_pages']} ({report['pages']} x {report['repeat']} passes)")
    print(f"images per request   : {report['images_per_request']}")
    print(f"concurrency          : {report['concurrency']}")
    print(f"requests             : {report['requests']}")
    print(f"wall time            : {report['wall_sec']}s")
    print(f"time to first token  : mean {report['ttft_sec']['mean']}s, max {report['ttft_sec']['max']}s")
    print(f"request latency      : mean {report['total_sec']['mean']}s, max {report['total_sec']['max']}s")
    print(f"decode speed         : mean {speed['mean_per_request_decode']} tok/s")
    print(f"aggregate output     : {speed['aggregate_output']} tok/s")
    print(f"token counts         : {'ESTIMATED' if speed['estimated'] else 'server usage'}")
    print(f"throughput           : {report['pages_per_second']} pages/s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark a VL endpoint's throughput")
    parser.add_argument("--endpoint", required=True, help="OpenAI-compatible /v1 endpoint")
    parser.add_argument("--model", required=True, help="served model name")
    parser.add_argument("--pages", nargs="*", default=[], help="page images (default: generated test pages)")
    parser.add_argument("--images-per-request", type=int, default=2)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--report", default="", help="append the JSON report to this file")
    parser.add_argument("--timeout", type=float, default=600.0)
    args = parser.parse_args()

    pages = [Path(page) for page in args.pages]
    temporary = None
    if not pages:
        from tests import fixtures
        temporary = tempfile.TemporaryDirectory()
        pages = []
        for index in range(3):
            path = Path(temporary.name) / f"bench_page_{index}.png"
            fixtures.make_png(path, width=1240, height=1754)
            pages.append(path)
    try:
        report = benchmark(
            args.endpoint,
            args.model,
            pages,
            images_per_request=args.images_per_request,
            max_tokens=args.max_tokens,
            repeat=args.repeat,
            concurrency=args.concurrency,
            timeout=args.timeout,
        )
        _print_report(report)
        if args.report:
            report_path = Path(args.report)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            with open(report_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(report, ensure_ascii=False) + "\n")
            print(f"report appended -> {report_path}")
    finally:
        if temporary is not None:
            temporary.cleanup()


if __name__ == "__main__":
    main()
