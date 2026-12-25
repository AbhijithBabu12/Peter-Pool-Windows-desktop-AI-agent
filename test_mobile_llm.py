from mobile_llm_client import MobileLLM

llm = MobileLLM()

for token in llm.stream(
    "Explain how RAG works.",
    max_tokens=200
):
    print(token, end="", flush=True)

print()