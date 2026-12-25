#!/data/data/com.termux/files/usr/bin/bash
# Copy to ~/.termux/boot/start_note9_llm.sh (with Termux:Boot)
# OR to ~/.shortcuts/Start-Peter-LLM.sh (with Termux:Widget for 1-tap launch)

termux-wake-lock
echo "Starting llama-server on Galaxy Note 9..."
ip -4 addr show wlan0 | grep inet

cd ~/llama.cpp || exit 1
exec ./build/bin/llama-server \
  -m ~/models/qwen2.5-1.5b-q4_k_m.gguf \
  -c 2048 \
  -t 4 \
  -tb 4 \
  --host 0.0.0.0 \
  --port 8080
