import requests

messages = [
    {
        "role": "system",
        "content": "You are a helpful Python programming tutor. Give accurate and simple explanations."
    },
    {
        "role": "user",
        "content": "What is FastAPI?"
    },
    {
        "role": "assistant",
        "content": "FastAPI is a Python framework for building APIs."
    },
    {
        "role": "user",
        "content": "What is one of its main advantages?"
    }
]

response = requests.post(
    "http://127.0.0.1:8000/chat/stream",
    json={
        "messages": messages,
        "max_tokens": 200,
        "temperature": 0.7
    },
    stream=True
)

response.raise_for_status()

for chunk in response.iter_content(
    chunk_size=None,
    decode_unicode=True
):
    if chunk:
        print(chunk, end="", flush=True)

print("\n\nGeneration complete.")