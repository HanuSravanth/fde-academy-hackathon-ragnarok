# Packs the assistant and LaneSure's data into one container for Google Cloud Run or any container host.
FROM python:3.12-slim
# Libraries that OpenCV (used by RapidOCR, for a scan that is not in app/cache/media.json) needs on a slim image.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY app/requirements.txt app/requirements.txt
RUN pip install --no-cache-dir -r app/requirements.txt
# The embedding model goes into the image, so a cold start does not download it.
ENV FASTEMBED_CACHE=/srv/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/srv/models')"
COPY . .
# Set your keys and LLM_CHAIN as secrets or environment variables on your host, never in this file.
ENV LLM_CHAIN="https://api.groq.com/openai/v1|openai/gpt-oss-20b|GROQ_API_KEY,https://openrouter.ai/api/v1|google/gemma-4-31b-it:free|OPENROUTER_API_KEY"
CMD ["python", "app/app.py"]
