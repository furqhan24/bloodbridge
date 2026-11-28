import os
import time
import requests
from dotenv import load_dotenv

load_dotenv()
key = os.getenv("GEMINI_API_KEY")

MODELS = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

for model in MODELS:
    print(f"Trying {model} ...", flush=True)
    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            params={"key": key},
            json={"contents": [{"parts": [{"text": "Say hello in one short sentence."}]}]},
            timeout=15,
        )
        print(f"  -> {r.status_code}", flush=True)
    except requests.exceptions.Timeout:
        print("  -> timed out after 15 seconds", flush=True)
    except Exception as e:
        print(f"  -> error: {e}", flush=True)
    time.sleep(1)