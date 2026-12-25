import os
from openai import OpenAI


class MobileLLM:

    def __init__(self):
        self.base_url = os.getenv(
            "MOBILE_LLM_URL",
            "http://10.79.224.1:8080/v1"
        )

        self.model = os.getenv(
            "MOBILE_LLM_MODEL",
            "/data/data/com.termux/files/home/models/qwen2.5-1.5b-q4_k_m.gguf"
        )

        self.client = OpenAI(
            base_url=self.base_url,
            api_key="not-needed",
            timeout=180.0,
            max_retries=1
        )

    def stream(
        self,
        messages,
        max_tokens=300,
        temperature=0.7
    ):

        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            stream=True
        )

        def generate():
            try:
                for chunk in response:
                    content = chunk.choices[0].delta.content

                    if content:
                        yield content
            finally:
                response.close()

        return generate()