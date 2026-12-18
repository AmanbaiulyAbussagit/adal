# Offline demo on a simulated chain (no node, no ZEC):
#   docker build -t adal . && docker run --rm -p 8000:8000 adal
# For mainnet, run `adal serve` next to zecd instead (see deploy/README.md).
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ADAL_RATES=off
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY adal ./adal
COPY pyproject.toml README.md LICENSE ./
RUN useradd --system --uid 10001 adal
USER adal
EXPOSE 8000
CMD ["python", "-m", "adal", "demo", "--host", "0.0.0.0", "--port", "8000"]
