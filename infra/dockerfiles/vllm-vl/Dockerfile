FROM vllm/vllm-openai:v0.34.0

# Keep the image's tested vLLM/PyTorch/Transformers dependency set intact.
# Unbounded upgrades can replace CUDA/NCCL packages and break model serving.
COPY infra/dockerfiles/vllm-vl/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]

# Kept as CMD so the image is runnable standalone; compose `command` overrides
# these at runtime and the entrypoint conditionally omits --quantization.
CMD ["--model", "/models/new_vl", "--served-model-name", "Qwen3.5-4B-AWQ", "--host", "0.0.0.0", "--port", "8000", "--quantization", "compressed-tensors", "--dtype", "half", "--gpu-memory-utilization", "0.9", "--max-model-len", "16384", "--kv-cache-dtype", "fp8", "--max-num-seqs", "8", "--max-num-batched-tokens", "4096", "--limit-mm-per-prompt", "{\"image\": 3}", "--default-chat-template-kwargs", "{\"enable_thinking\": false}", "--enable-prefix-caching", "--async-scheduling", "--attention-backend", "auto", "--trust-remote-code"]
