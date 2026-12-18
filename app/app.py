"""LaneSure claims desk assistant: POST /ask as hackathon/API.md describes, and a page at / to type or speak a question.

Run from the repository folder:  python app/app.py
"""
import os
import time

from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel

import config  # first: it loads app/.env before the model chain is read
import llm
from engine import Engine

app = FastAPI(title="LaneSure claims desk assistant")
engine = Engine()


class User(BaseModel):
    id: str
    role: str


class Ask(BaseModel):
    question: str
    user: User
    conversation_id: str | None = None


@app.post("/ask")
def ask(req: Ask):
    t0 = time.time()
    try:
        out = engine.ask(req.question, req.user, req.conversation_id)
    except Exception as e:  # never show a stack trace, and never let a failure look like an answer
        print(f"error: {type(e).__name__}: {e}")
        out = {"answer": "Something went wrong while I looked that up. Please try again.", "value": None, "sources": [], "refused": False}
    print(f"{req.user.role} {time.time() - t0:.2f}s refused={out['refused']} sources={len(out['sources'])}")  # no question text: it can hold personal data
    return out


@app.get("/")
def page():
    return FileResponse(os.path.join(config.HERE, "static", "index.html"))


@app.get("/health")
def health():
    return {"chunks": len(engine.chunks), "embeddings": engine.search.model is not None, "models": [m for _, m, _ in llm.usable()]}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
