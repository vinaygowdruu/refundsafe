"""Start the model on this computer's processor: python -m model_server MODEL.gguf"""

import os
import sys

import uvicorn
from llama_cpp import Llama

from model_server.app import SCHEMA, create_model_app

if __name__ == "__main__":
    model = Llama(
        model_path=sys.argv[1],
        n_ctx=2048,
        n_threads=min(4, os.cpu_count() or 4),
        n_gpu_layers=0,
        verbose=False,
    )

    def complete(messages: list[dict], again: bool) -> str:
        reply = model.create_chat_completion(
            messages=messages,
            response_format={"type": "json_object", "schema": SCHEMA},
            temperature=0.7 if again else 0,  # at 0 it would repeat the same answer
            max_tokens=120,
        )
        return reply["choices"][0]["message"]["content"] or ""

    uvicorn.run(create_model_app(complete), host="127.0.0.1", port=8162, log_level="warning")
