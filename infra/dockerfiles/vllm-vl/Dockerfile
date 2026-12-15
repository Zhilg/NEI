FROM vllm/vllm-openai:qwen4

# Keep the image's tested vLLM/PyTorch/Transformers dependency set intact.
# Unbounded upgrades can replace CUDA/NCCL packages and break model serving.
COPY infra/dockerfiles/vllm-vl/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]

# Kept as CMD so the image is runnable standalone; compose `command` overrides
# these at runtime and the entrypoint conditionally omits --quantization.
CMD ["--model", "/models/qwen4_fp8", "--served-model-name", "Qwen4-35B-A3B-FP8", "--host", "0.0.0.0", "--port", "8000", "--dtype", "auto", "--gpu-memory-utilization", "0.9", "--max-model-len", "16384", "--kv-cache-dtype", "fp8", "--max-num-seqs", "8", "--max-num-batched-tokens", "4096", "--limit-mm-per-prompt", "{\"image\": 3}", "--default-chat-template-kwargs", "{\"enable_thinking\": false}", "--enable-prefix-caching", "--async-scheduling", "--attention-backend", "auto", "--engram-config", "{\"cpu_offload\":true,\"dp_shared_memory\":false}", "--trust-remote-code"]
