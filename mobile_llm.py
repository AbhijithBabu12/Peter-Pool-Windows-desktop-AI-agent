
from openai import OpenAI

client = OpenAI(
    base_url="http://10.79.224.1:8080/v1",
    api_key="not-needed"
)

print("Generating response...\n")

stream = client.chat.completions.create(
    model="/data/data/com.termux/files/home/models/qwen2.5-1.5b-q4_k_m.gguf",
    messages=[
        {
            "role": "user",
            "content": "Explain how FastAPI works."
        }
    ],
    max_tokens=200,
    stream=True
)

for chunk in stream:
    content = chunk.choices[0].delta.content

    if content:
        print(content, end="", flush=True)

print("\n\nGeneration complete.")
