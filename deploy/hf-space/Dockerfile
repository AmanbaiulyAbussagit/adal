# Adal on a private Zcash regtest chain, for a free Hugging Face Space (Docker SDK, port 7860).
# Real zebrad and zecd inside the container; visitors' "Pay" buttons send real regtest transactions.
FROM python:3.12-slim
RUN apt-get update -q && apt-get install -y -q --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY . .
RUN scripts/get-zecd.sh && scripts/get-zebrad.sh && chmod -R a+rX /app
# Spaces run the container as uid 1000; everything that changes lives in /tmp.
RUN useradd --uid 1000 --create-home user
USER user
ENV HOME=/home/user ADAL_HOST=0.0.0.0 ADAL_PORT=7860 ADAL_RATES=off PYTHONUNBUFFERED=1
# Rate limits per visitor behind Hugging Face's proxy: use the X-Forwarded-For entry it appends.
# One hop is an unverified assumption (see deploy/README.md). Never FORWARDED_ALLOW_IPS="*".
ENV ADAL_PROXY_HOPS=1
EXPOSE 7860
CMD ["deploy/hf-space/start.sh"]
