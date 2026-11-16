# Infinite na nuvem. GPU: rode com --gpus all (NVIDIA Container Toolkit).
# Sem GPU o NLU responde; treino e diffusers ficam lentos ou desligados.
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    INFINITE_SERVER_MODE=cloud

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml requirements.txt README.md ./
COPY src ./src
COPY config ./config
COPY web ./web

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -e ".[server,docs,generation,pc,archives]" \
        --extra-index-url https://download.pytorch.org/whl/cu130

EXPOSE 8765

CMD ["infinite", "--serve", "--no-tls", "--host", "0.0.0.0", "--port", "8765"]
