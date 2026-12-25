#!/usr/bin/env bash
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
    git wget ca-certificates unzip zip patch ant openjdk-17-jdk-headless \
    python3-dev python3-venv python3-pip autoconf automake libtool libltdl-dev \
    pkg-config cmake ninja-build build-essential gettext autopoint \
    libssl-dev zlib1g-dev libncurses-dev libgdbm-dev libnss3-dev \
    libreadline-dev libffi-dev libsqlite3-dev libbz2-dev liblzma-dev
