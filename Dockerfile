FROM ubuntu:22.04

ENV PIP_DEFAULT_TIMEOUT=120 \
    JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 \
    PATH="/opt/build/bin:${PATH}" \
    VIRTUAL_ENV=/opt/build

WORKDIR /app
COPY scripts/install-deps.sh scripts/setup-sdk.sh scripts/
COPY requirements-build.txt .
RUN bash scripts/install-deps.sh && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv "$VIRTUAL_ENV" \
    && python -m pip install pip==24.3.1 -r requirements-build.txt \
    && bash scripts/setup-sdk.sh
COPY . .
CMD ["bash", "-ec", "bash scripts/build-apk.sh && bash scripts/verify-apk.sh bin/*.apk"]
