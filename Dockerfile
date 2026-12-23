FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive
ENV PIP_DEFAULT_TIMEOUT=100

RUN apt-get update && apt-get install -y \
    python3 python3-pip python3-venv \
    openjdk-17-jdk \
    autoconf automake libtool pkg-config \
    cmake ninja-build \
    build-essential \
    libssl-dev zlib1g-dev libncurses5-dev libgdbm-dev \
    libnss3-dev libreadline-dev libffi-dev libsqlite3-dev \
    libbz2-dev liblzma-dev \
    git wget unzip ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Устанавливаем git-версию buildozer (с фиксом для rc-версий)
RUN pip3 install --default-timeout=100 cython
RUN pip3 install --default-timeout=100 git+https://github.com/kivy/buildozer.git

WORKDIR /app
COPY . .

CMD ["bash", "-c", "echo y | buildozer android debug"]
