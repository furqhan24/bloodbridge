import os
import requests
from dotenv import load_dotenv

load_dotenv()
key = os.getenv("GEMINI_API_KEY")

if not key:
    print("No key found. Check your .env file.")
else:
    r = requests.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        params={"key": key},
    )
    print("Status:", r.status_code)
    if r.status_code == 200:
        for m in r.json().get("models", []):
            if "generateContent" in m.get("supportedGenerationMethods", []):
                print(m["name"])
    else:
        print(r.text[:300])