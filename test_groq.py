import os
from groq import Groq

client = Groq(api_key=os.getenv("GROQ_API_KEY", ""))

try:
    response = client.chat.completions.create(
        model="llama-3.1-8b-instant",
        messages=[{"role": "user", "content": "hello"}],
        temperature=0.3,
    )
    print("SUCCESS", response.choices[0].message.content)
except Exception as e:
    print("ERROR", str(e))
