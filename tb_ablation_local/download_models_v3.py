import os
import time
from huggingface_hub import hf_hub_download

MODELS_DIR = os.path.expanduser("~/.cache/local_llm_eval/models")
SPECS = [
    ("bartowski/gemma-2-9b-it-GGUF", "gemma-2-9b-it-Q4_K_M.gguf"),
    ("unsloth/gemma-4-E4B-it-GGUF", "gemma-4-E4B-it-Q4_K_M.gguf"),
    ("bartowski/DeepSeek-R1-Distill-Llama-8B-GGUF", "DeepSeek-R1-Distill-Llama-8B-Q4_K_M.gguf"),
]

os.makedirs(MODELS_DIR, exist_ok=True)
for repo, fname in SPECS:
    t0 = time.time()
    print(f"Downloading {repo} / {fname} ...", flush=True)
    path = hf_hub_download(repo_id=repo, filename=fname, local_dir=MODELS_DIR)
    sz = os.path.getsize(path) / (1024 ** 3)
    print(f"  -> {path} ({sz:.2f} GB) in {time.time() - t0:.1f}s", flush=True)
