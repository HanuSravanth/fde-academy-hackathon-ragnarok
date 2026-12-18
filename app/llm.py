"""A chain of free models. Each is tried in turn when the one before fails or is rate-limited; repeated prompts come from a cache."""
import json
import os
import re
import time

from openai import OpenAI

MODELS = [m.strip().split("|") for m in os.environ.get("LLM_CHAIN", "").split(",") if m.count("|") == 2]  # base_url|model|KEY_ENV_NAME
_cache, _resting = {}, {}
LAST_ERRORS = []


def usable():
    return [(u, m, os.environ.get(k, "") or "none") for u, m, k in MODELS if k == "NONE" or os.environ.get(k)]


def ask_json(system, user, budget=35):
    """The first model's answer that parses as a JSON object, or None. Never raises: callers have a fallback without a model."""
    if (system, user) in _cache:
        return _cache[(system, user)]
    LAST_ERRORS.clear()
    end = time.time() + budget
    for url, model, key in usable():
        left = end - time.time()
        if left < 3 or _resting.get(model, 0) > time.time():
            continue
        try:
            out = OpenAI(base_url=url, api_key=key, timeout=min(left, 25), max_retries=0).chat.completions.create(
                model=model, temperature=0, max_tokens=1500,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
            text = re.sub(r"<think>.*?</think>", "", out.choices[0].message.content or "", flags=re.S)
            obj = json.loads(text[text.index("{"):text.rindex("}") + 1])
            if isinstance(obj, dict):
                _cache[(system, user)] = obj
                return obj
            LAST_ERRORS.append(f"{model}: not an object")
        except Exception as e:
            LAST_ERRORS.append(f"{model}: {type(e).__name__}")
            if "RateLimit" in type(e).__name__ or "Connection" in type(e).__name__:
                _resting[model] = time.time() + 60
    return None
